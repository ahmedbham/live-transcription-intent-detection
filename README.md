# Synthetic live transcription and intent detection

This demonstration streams a prerecorded stereo WAV at real-time speed, or captures
one live microphone with manual speaker selection. For recordings, the left
channel is the customer and the right channel is the representative. Each channel
uses a separate Foundry transcription session. Customer utterances trigger Decision
classification and category-filtered Azure AI Search vector retrieval. Decision then
assesses whether the selected content addresses the specific question. In Blob mode,
the selected content is fetched from Blob after Search identifies the candidate. Detection
continues after an unclear intent, low-scoring or irrelevant result, or recoverable
service error, and stops after one useful result or the end of the recording.

Intent categories cover address updates, marriage-related name updates, and
acupuncture benefits by meaning rather than exact phrases. Plan and brand names
are not required. Unrelated or ambiguous requests are not forced into a category.
Guidance still requires a relevant source; recognizing a category does not
guarantee a result or establish plan-specific eligibility.

**Synthetic data only.** The generated content is fictional and must not be used for
real benefit, policy, or coverage decisions. The app has no built-in authentication.
Run it on localhost unless it is behind a private, authenticated hosting boundary as
described below; never expose it publicly.

## Documentation

- [Architecture and Azure service diagrams](documents/architecture.md) and
  [editable Excalidraw overview](documents/system-overview.excalidraw)
- [Repository structure](documents/repository-structure.md)
- [Functionality and implementation](documents/implementation.md)
- [Access the private Azure demo](documents/azure-access.md)
- [Opt-in fictional SOP section retrieval experiment](documents/sop-experiment.md)

## Prerequisites

- Python 3.11+, PowerShell 7, and Windows with at least two installed
  `System.Speech` voices (for fixture generation).
- Azure CLI signed in to the intended tenant; the user or managed identity needs
  access to Foundry model inference, Search index management and data, and Blob data.
- Existing Foundry transcription, Decision, GPT intent, and embedding deployments; Azure AI
  Search; and a private Blob container reachable from the running environment.
- Install dependencies: `python -m pip install -e .`

In PowerShell, configure these nonsecret settings for the intended environment:

```powershell
$env:FOUNDRY_ENDPOINT = 'https://<foundry-resource>.cognitiveservices.azure.com'
$env:SEARCH_ENDPOINT = 'https://<search-service>.search.windows.net'
$env:STORAGE_ENDPOINT = 'https://<storage-account>.blob.core.windows.net'
$env:EMBEDDING_DEPLOYMENT = '<embedding-deployment>'
# Optional; defaults shown:
$env:DECISION_DEPLOYMENT = 'Decision-1.1'
$env:GPT_INTENT_DEPLOYMENT = 'gpt-6-luna'
$env:TRANSCRIPTION_DEPLOYMENT = 'gpt-live-transcribe'
$env:SEARCH_INDEX = 'ltid-synthetic-demo'
$env:STORAGE_CONTAINER = 'synthetic-demo'
$env:MINIMUM_VECTOR_SCORE = '0.75'
```

The 0.75 vector-score cutoff, 0.8 intent probability cutoff, and 0.95 relevance
probability cutoff are provisional, not validated safety thresholds. The embedding
deployment used to index and query must be the same. A positive score does not prove
that content is useful.

## Generate, publish, and run

```powershell
python -m transcription_demo.fixtures --output generated
python -m transcription_demo.setup_assets --directory generated
python -m uvicorn transcription_demo.app:app --host 127.0.0.1 --port 8000 --workers 1 --ws-max-size 4096 --ws-max-queue 16
```

Open `http://127.0.0.1:8000`. The generator creates 30 distinct fictional content
items and 30 stereo recordings, ten per category, with varied pre-question delays.
It refuses to overwrite an existing manifest. The publisher creates a dedicated
Search index if absent, indexes the content, and uploads recordings, content, and
manifest to Blob. It overwrites assets with the same IDs in the configured container
and index; use dedicated resources. If re-running only one portion, pass
`--only search` or `--only blob`.

Choose **Decision-1.1** (the default) or **gpt-6-luna** as the intent model, then
select a recording and choose **Play and analyze** to hear it while viewing the
transcript, detected intent and retrieved fictional guidance. The source link opens
the corresponding Blob content record (or Search document in local mode). The
guidance summary is the short source content itself, not a newly generated summary.
The elapsed timer measures browser time from starting the run until the result arrives,
including recording playback and service setup; it is not the server's
endpoint-to-result latency. Playback and server processing are independent, so
pausing or seeking the audio does not control analysis.

### Live audio input

On HTTPS or localhost in a supported browser, select **Enable and list audio
inputs**, grant microphone permission, and choose one microphone and the first
speaker. Select **Start live**. Before each turn, select **Customer** or **CSR**,
pause, and wait until the status says the speaker is ready before speaking. The
app attributes all audio to the selected speaker; it cannot separate overlapping
speech or identify speakers automatically. It does not play or monitor the input
or automatically capture a telephone call or system audio. Device labels and
permission behavior depend on the browser and operating system.

Watch **Microphone input level** while speaking. A silent/very-quiet warning means
the captured signal is below -60 dBFS, not that no intent was detected. Check the
headset mute/boom, input volume and selected microphone, or compare with a built-in
microphone. The progress line separates frames sent, frames acknowledged by the
server, speech segments committed for transcription, and completed transcript
turns. A moving meter is evidence of sound, not proof that speech was recognized.
Stalled capture, a stopped audio engine and processor errors are reported explicitly.

The demo accepts one live session at a time for up to two minutes. After **Stop
live** or the time limit, it stops capturing and waits up to 10 seconds for
captured speech and pending results. A timeout is shown as an error rather than
a successful no-match result. The browser normally stops capture at 119 seconds
to send final frames before the server's 120-second deadline. If the deadline
arrives first, the app warns that some captured audio may not have been processed.
Transcription continues after the first useful
result; the browser timer stops when that result arrives. The transcript and
result remain in browser memory until a new live session or page close.

The application does not save live audio or transcripts. Azure transcription and
AI services still process them, however, and their data-handling and retention
policies apply. Use synthetic, non-sensitive audio only. Live input is not a
production call ingestion, privacy or speaker-isolation solution.

Blob is the default source. For local development only, explicitly set
`$env:DATA_SOURCE = 'local'` to use the generated files instead; Search and Foundry
remain remote. Local mode does **not** satisfy the Blob-storage requirement.

## Optional Azure Developer CLI infrastructure

The `azd` configuration can provision a private storage account and container and
create or update the embedding deployment in an existing Foundry resource. It uses
an existing resource group and Search service. Use a new, dedicated storage account
name: applying the template to an existing account can change its settings. The
embedding deployment is configured as GlobalStandard with capacity 10; preview
changes before applying them, especially if the deployment already exists.

```powershell
azd env new <environment-name>
azd env set AZURE_SUBSCRIPTION_ID <subscription-id>
azd env set AZURE_LOCATION westus3
azd env set AZURE_RESOURCE_GROUP <existing-resource-group>
azd env set AZURE_STORAGE_ACCOUNT_NAME <new-unique-storage-account>
azd env set STORAGE_CONTAINER <container-name>
azd env set FOUNDRY_ACCOUNT_NAME <existing-foundry-resource>
azd env set SEARCH_SERVICE_NAME <existing-search-service>
azd env set EMBEDDING_DEPLOYMENT ltid-embedding-small
azd provision --preview
# After reviewing the preview:
azd provision
```

Set `STORAGE_CONTAINER` to `synthetic-demo` to retain the application's default,
or use the same custom container name in the app settings. The deployment outputs
the endpoint settings listed above. Set them in the shell
before generating or publishing assets. Provisioning does not create private
network connectivity, grant roles, upload assets, create the Search index, or deploy
the application code. Arrange an authorized private endpoint and network path before
using Blob. This configuration does not deploy a public service.

### Optional deployment to an existing private App Service

The separate `deployment\azure.yaml` packages the application for an existing,
dedicated Linux App Service. The package has been deployed to a private App Service
through its private SCM endpoint. Before deploying:

- Configure private endpoints and DNS for both the app and its deployment endpoint,
  disable the app's public network access, and require HTTPS. The deployment machine
  must be able to reach the private deployment endpoint.
- Enable App Service Authentication with an identity provider, require authentication
  for every application path, and use no external authentication configuration file.
  Configure appropriate authorization for the intended users.
- Configure Linux Python 3.11 or later and this exact startup command:
  `python -m uvicorn transcription_demo.app:app --host 0.0.0.0 --port 8000 --workers 1 --ws-max-size 4096 --ws-max-queue 16`.
- Enable App Service WebSockets and keep the App Service plan at exactly one
  instance, with no autoscaling. The live-session admission limit is in-process,
  not distributed; scaling out after deployment defeats the global limit.
- Set `SCM_DO_BUILD_DURING_DEPLOYMENT=true`, `DATA_SOURCE=blob`, and the endpoint
  settings above as App Service settings. Give its managed identity Foundry inference,
  Search index data read, and Blob data read access. Configure outbound private network
  access and DNS for the Blob account.

Then, from the repository root:

```powershell
azd env new <deployment-environment> -C deployment
azd env set AZURE_SUBSCRIPTION_ID <subscription-id> -C deployment
azd env set AZURE_APP_SERVICE_RESOURCE_GROUP <existing-app-resource-group> -C deployment
azd env set AZURE_APP_SERVICE_NAME <existing-app-name> -C deployment
azd package demo -C deployment
azd deploy demo -C deployment
```

The deployment hook refuses targets without private ingress, HTTPS, the documented
runtime and startup command, WebSockets, one plan instance, and mandatory App Service Authentication. It does not
create or verify network routes, role assignments, identity-provider authorization,
autoscale rules, subsequent scaling, application settings, or Blob connectivity. The package excludes local generated
data, environment files, repository metadata, and tests.

## Verification and limitations

Run `python -m unittest discover -s tests -v` and `node --test tests\*.cjs`. To replay the generated corpus against
the configured live services, run:

```powershell
python -m transcription_demo.evaluate --directory generated --concurrency 3 --model Decision-1.1
```

Pass `--model gpt-6-luna` to evaluate the same corpus with GPT. The GPT path uses
strict structured JSON output for both classification and relevance; its
confidence values are model-produced estimates, unlike the probability values
returned by Decision-1.1. The same 0.8 intent and 0.95 relevance thresholds apply
to both implementations, and are still provisional demo thresholds.

The evaluation reports endpoint-to-result and an estimate of question-end-to-result
for successful matches only. It reads audio locally and uses content returned by
Search, not the Blob content path. The latter estimate uses the last audible customer-channel
sample in each generated single-question recording and server-side event timing.
Neither includes browser playback synchronization or screen rendering, and neither
establishes complete key-phrase-to-screen latency. A warmed run from the private VM
returned the expected category and topic for all 30 generated calls, with a
988 ms endpoint-to-result p95 and an estimated 1,610 ms question-end-to-result p95.
An earlier local run measured 2.739 and 3.343 seconds respectively.
Earlier runs included a 29/30 result; this variation is not evidence of dependable
accuracy. The corpus is not an independent test set.
The setup was exercised with the
specified Foundry and Search services and an embedding deployment named
`ltid-embedding-small`; the dedicated `ltid-synthetic-demo` index contains the 30
synthetic items. All 30 recordings and content records were uploaded to the private
Blob account and verified against the original fixtures. An authenticated private
App Service smoke test retrieved the manifest and audio and successfully matched one
recording. The full 30-call evaluation ran on the VM using local audio, not on the
hosted app or the Blob playback path.

The private App Service and its hosting plan, private endpoint, DNS zone, app
registration, and associated Azure resources persist and may incur costs. The
App Service authentication credential must be rotated before it expires; an
interactive user sign-in has not yet been verified.

The endpoint detector uses WebRTC VAD with a 500 ms silence trigger and a 4-second
cap. Shorter endpointing can split hesitant speech; VAD behavior and thresholds still
need validation on representative recordings.
Transcript context is bounded to 60 seconds and 12,000 characters. Embeddings are
prefetched concurrently with intent classification to reduce latency; this can incur
embedding cost for utterances that have no matching intent. Application logs contain
stage durations and acceptance scores, not transcripts. Each retrieved candidate
also incurs a selected-model relevance check. The UI displays endpoint-to-result time, not
key-phrase-to-render latency. Live examples have exceeded the 2.5-second target, so
further latency and accuracy work is necessary. A text-query check on the 30 generated
items returned the matching topic at rank one, but this is not an independent
evaluation set and does not measure false positives or establish production quality.

At startup the app makes one synthetic Decision-1.1 request, one embedding request, and
one Search query to warm shared connections. These requests may incur charges.
Selecting GPT does not issue a second startup warmup. Warmup failures are logged
and do not prevent later attempts.

GitHub Spec Kit is initialized with the Copilot integration and PowerShell scripts.
Use `/speckit-specify`, `/speckit-plan`, and related skills in a new Copilot session.
