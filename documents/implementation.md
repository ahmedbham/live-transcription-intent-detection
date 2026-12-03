# Functionality and implementation

This guide describes current behavior and points to the code that implements it.
See [architecture and diagrams](architecture.md) for the service and data flows,
and the [README](../README.md) for runnable setup and security prerequisites.

## Synthetic recordings and content

[`fixtures.py`](../transcription_demo/fixtures.py) defines three categories with ten
fictional question/topic and guidance pairs each. `scenarios()` gives each an ID,
content and a varied pre-question delay. `generate()` validates IDs and delays,
refuses an existing manifest, and invokes
[`synthesize.ps1`](../transcription_demo/synthesize.ps1). The script uses two
installed Windows speech voices to produce mono 24 kHz PCM clips. The generator
assembles them into a stereo WAV: customer on the left, representative on the
right. It writes one WAV per scenario and a manifest.

[`setup_assets.py`](../transcription_demo/setup_assets.py) uploads audio and
per-item content JSON before uploading the manifest to Blob. For Search it embeds
all content through the configured Foundry deployment, creates an HNSW vector index
when absent, checks an existing index for basic compatibility, then uploads
documents. Existing Blob names and Search document IDs are overwritten. Local
fixture generation does not require Blob; the default publisher attempts both Blob
and Search unless `--only` is provided.

## Application and streaming API

[`app.py`](../transcription_demo/app.py) loads required settings at startup, creates
a cached `DefaultAzureCredential`, a shared HTTP client and service clients, then
warms Decision, embedding and Search. Warmup failures are warnings, not startup
failures. The source defaults to Blob; `DATA_SOURCE=local` is an explicit
development fallback. Settings still require a storage endpoint in local mode.

| Route | Behavior |
|---|---|
| `GET /` | Serves the browser page. |
| `GET /recordings` | Reads the manifest and returns IDs, categories and topics. |
| `GET /audio/{id}` | Returns the selected WAV after checking the ID against the manifest and validating its characters. |
| `GET /sources/{id}` | Returns the cited content from Blob, or the Search document in local mode, after checking the manifest and category. |
| `POST /run/{id}` | Accepts an optional JSON `{"model":"Decision-1.1"}` or `{"model":"gpt-6-luna"}`, reads the WAV, and streams newline-delimited JSON events: `ready`, `transcribing`, `transcript`, `match`, `warning`, `error` and `finished`. |
| `WS /live?model={model}` | Accepts the same two allowlisted model IDs as an optional query value plus same-origin `live-pcm-v2` speaker controls and tagged microphone frames; streams events and enforces a single active live session and 120-second capture deadline. |

The browser UI in [`static/index.html`](../transcription_demo/static/index.html) and
[`static/client.js`](../transcription_demo/static/client.js) begins playback from the
user's click and starts a separate analysis request. It displays the intent,
retrieved content, a source link and elapsed browser time through the first useful
result. A single shared selector applies to the next prerecorded or live run and is
disabled while any analysis using it is active. Playback and processing are
independent; pausing or seeking does not affect
the server. The streaming response cancels its processing task if the client disconnects.

[`static/live.js`](../transcription_demo/static/live.js) requests one browser
microphone, applies a low-pass filter, and connects it through a muted
audio graph to [`static/capture-worklet.js`](../transcription_demo/static/capture-worklet.js).
The client downloads the module using a same-origin authenticated fetch, rejects
redirects, HTTP errors and non-JavaScript responses, then loads it through a
temporary Blob URL. This avoids a separate worklet network request through the
private proxy and authentication boundary. The Blob URL is revoked after loading;
it contains only the module code, never microphone audio. Download failures and
module initialization failures are reported separately.
The worklet resamples to 24 kHz mono PCM16 and emits 20 ms frames. It
remains idle until the server reports `ready` and the client sends the
initial speaker selection, so startup silence is not buffered or transmitted.
The versioned
WebSocket carries a one-byte speaker tag followed by 960 audio bytes. Before
audio, the client sends `{"type":"speaker","speaker":"customer"}` or
`"representative"`; changing speakers sends the same control after the worklet
flushes the prior speaker's audio. The server commits active speech or clears
buffered silence at the boundary. The client also sends `{"type":"stop"}`.
The user must pause for the switch confirmation; overlapping speech is not
separated. The server validates origin, selected speaker,
protocol, frame size and rate. The worklet limits unacknowledged frames and
capture duration; the client aborts if its outgoing buffer grows too large.
Errors are visible rather than silently dropping audio.

The client computes a local RMS input meter from the transmitted PCM. A signal
below -60 dBFS for more than three seconds produces a silent/very-quiet hint; this
is not a speech classifier and does not change VAD thresholds. The server
acknowledges each 50 accepted frames with `audio_received`, and the runtime emits
`transcribing` after a speech segment is committed. Together with completed
transcript counts, these distinguish capture, transport, VAD and transcription
progress without persisting audio. Five seconds without captured frames, a stopped
audio context, or a worklet `processorerror` ends capture with an explicit error
rather than displaying an indefinite listening state.

On stop, capture ends and the server drains accepted audio and pending work for
up to 10 seconds. The browser normally stops at 119 seconds to allow final
frames to reach the server before its 120-second deadline. If the server deadline
arrives first, the UI warns that captured audio may be incomplete. On drain timeout
it reports an error. The result timer measures browser
elapsed time from starting live capture to the first result; a separate number
shows server endpoint-to-result time. Live transcript and result remain in browser
memory until the next live session or page close. No live audio or transcript is
persisted by the app; Azure services process the data under their own policies.

## Audio and transcription

[`audio.py`](../transcription_demo/audio.py) accepts uncompressed stereo, 16-bit,
24 kHz WAV input and separates it into 100 ms mono frames. Each speaker has an
independent WebRTC VAD detector. For VAD only, 24 kHz samples are repeated to
48 kHz; original samples are sent to Foundry. A segment commits after 500 ms of
silence or a 4-second active-speech cap. Remaining active audio is committed at
end of recording. These parameters need validation on representative speech.

[`runtime.py`](../transcription_demo/runtime.py) paces recording frames at playback
speed and accepts tagged live frames through the same pipeline. It
opens two [`TranscriptionSession`](../transcription_demo/transcription.py)
WebSockets, one per speaker. Sessions use the configured realtime transcription
deployment, PCM16 mono audio and manual commits. The receiver associates commit
acknowledgments and completed transcripts by item ID. The runtime emits transcript
events for both speakers; completed customer transcripts enqueue evaluation.
Very short committed segments are padded with silence to the service's minimum
100 ms buffer size.
Transcription receiving continues while evaluation runs. Evaluation is serialized
per recording, and the runtime waits for pending transcription and evaluation
before emitting `finished`.

## Intent, retrieval and useful-content gate

[`Conversation`](../transcription_demo/conversation.py) stores speaker-labelled
turns with a 60-second and 12,000-character limit. Customer speech triggers
evaluation; representative turns provide context. An asynchronous lock serializes
evaluations and protects the one-match state. When evaluation starts it uses the
current bounded transcript, which may include turns received while an earlier
evaluation was running.

1. The selected evaluator classifies the transcript from the same choice among
   `address_change`, `marriage_name_change`, `acupuncture_benefit` and `none`.
   Categories describe the underlying request, not required keywords or plan/brand
   names. Paraphrases and context across turns are supported: for example, "can
   you help with name change after marriage" belongs to `marriage_name_change`
   without mentioning Concierge. The marriage and acupuncture topics still need
   supporting context; a generic name change or treatment question is not enough.
   Unrelated, negated, or genuinely ambiguous requests remain `none`.
   `Decision-1.1` uses the Decision `systemone` endpoint. `gpt-6-luna` uses the
   Foundry OpenAI `/openai/v1/chat/completions` endpoint with strict structured
   JSON output. A non-`none` choice requires confidence at least **0.8**.
2. In parallel, [`VectorRetriever.embed`](../transcription_demo/retrieval.py)
   creates an embedding. The query favors customer text; a short final customer
   reply uses the full transcript for context. Prefetch may incur cost even if no
   intent is accepted.
3. An accepted intent and vector drive a Search query with a category prefilter and
   `top=1`. The returned score must meet `MINIMUM_VECTOR_SCORE`, default **0.75**.
   In Blob mode, the selected ID resolves to `content/{id}.json`, whose ID,
   category, title and content are checked before use. Local mode uses the content
   returned by Search.
4. The selected evaluator assesses whether that content addresses the specific
   request; its relevance confidence must be at least **0.95**. A successful
   match clears the rolling turns and suppresses further evaluation for the recording.

The thresholds are provisional, not validated safety guarantees. GPT confidence
is a model-produced structured value and is not the same native probability
calibration provided by Decision-1.1. No intent, a
low-scoring/missing candidate, or a failed relevance check leaves detection active
for later customer turns. Intent/retrieval exceptions are emitted as warnings and
do not finalize the match. Transcription failures terminate the run with an error
event. A useful result is returned at most once; finding an intent alone does not
stop detection.

## Credentials, deployment and observability

[`CachedCredential`](../transcription_demo/credentials.py) caches tokens by scope
and options, refreshing when within five minutes of expiry. Model calls use
HTTPS or secure WebSockets; Search and Blob use Azure SDK clients. Permission and
network access are still required independently for each service. The application
does not implement end-user authentication.

[`infra/resources.bicep`](../infra/resources.bicep) creates the private storage
configuration and embedding deployment, but does not configure the private route.
[`deployment_guard.py`](../transcription_demo/deployment_guard.py) checks selected
App Service properties before the separate `azd` deploy path; it is not a complete
security or connectivity audit.

The application logs the selected model, Decision/relevance acceptance values, retrieval, and
acceptance scores, without logging transcript text. These stage logs are not a
complete distributed trace. [`evaluate.py`](../transcription_demo/evaluate.py)
replays the local corpus with configurable concurrency and reports match accuracy,
endpoint-to-result, and an estimated question-end-to-server-result for successful
matches. It does not measure browser rendering or the Blob content path. See the
[README](../README.md#verification-and-limitations) for observed results and
their limitations.
