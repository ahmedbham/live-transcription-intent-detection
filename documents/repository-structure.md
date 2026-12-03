# Repository structure

## Application

All implementation modules live in [`transcription_demo/`](../transcription_demo/).
The main runtime entry point is `transcription_demo.app:app`; fixture generation,
publishing, and evaluation are separate Python module commands.

| Path | Responsibility |
|---|---|
| [`app.py`](../transcription_demo/app.py) | FastAPI lifespan, credentials and clients, local/Blob asset loading, HTTP/NDJSON and live WebSocket endpoints. |
| [`static/index.html`](../transcription_demo/static/index.html), [`static/model.js`](../transcription_demo/static/model.js), [`static/client.js`](../transcription_demo/static/client.js) | Shared intent-model selection, browser recording selector, audio playback, event reader, timer, transcript and cited result display. |
| [`static/live.js`](../transcription_demo/static/live.js), [`static/capture-worklet.js`](../transcription_demo/static/capture-worklet.js) | Single-microphone capture, manual speaker changes, PCM framing, live transport and result display. |
| [`runtime.py`](../transcription_demo/runtime.py) | Real-time-paced recordings and tagged live audio, transcription sessions, speaker boundaries and queued customer evaluation. |
| [`audio.py`](../transcription_demo/audio.py) | WAV format validation, stereo-to-mono frames and WebRTC VAD with silence/time-cap endpointing. |
| [`transcription.py`](../transcription_demo/transcription.py) | Foundry realtime transcription WebSocket setup, audio append/commit/clear and transcription events. |
| [`conversation.py`](../transcription_demo/conversation.py) | Bounded speaker turns, evaluation locking, optional concurrent embedding prefetch, relevance gating and one-match state. |
| [`decision.py`](../transcription_demo/decision.py) | Decision and GPT intent/relevance adapters, structured-response validation, model allowlisting and probability thresholds. |
| [`retrieval.py`](../transcription_demo/retrieval.py) | Customer-focused query construction, embeddings, category-filtered vector search, score validation and optional Blob content resolution. |
| [`config.py`](../transcription_demo/config.py) | Required endpoint/deployment settings and configurable defaults. |
| [`credentials.py`](../transcription_demo/credentials.py) | Thread-safe per-scope token caching around an Azure credential. |
| [`warmup.py`](../transcription_demo/warmup.py) | Startup Decision, embedding and Search warmup calls; failures are logged. |
| [`fixtures.py`](../transcription_demo/fixtures.py), [`synthesize.ps1`](../transcription_demo/synthesize.ps1) | Fictional scenarios and Windows speech synthesis; stereo recordings and the manifest are written locally. |
| [`setup_assets.py`](../transcription_demo/setup_assets.py) | Publish fixtures to Blob and create or populate a dedicated vector index in Search. |
| [`evaluate.py`](../transcription_demo/evaluate.py) | Replay local synthetic recordings with either supported intent model and report accuracy and server-side latency estimates. |
| [`deployment_guard.py`](../transcription_demo/deployment_guard.py) | Check selected existing App Service security and runtime properties before the optional `azd` deployment. |

## Infrastructure, tests and documentation

| Path | Responsibility |
|---|---|
| [`requirements.md`](../requirements.md) | Project goals and functional/technical requirements, including continuation until useful content is found. |
| [`pyproject.toml`](../pyproject.toml) | Package metadata, Python dependencies and packaged static assets. |
| [`.webappignore`](../.webappignore) | `azd` App Service package exclusions. |
| [`azure.yaml`](../azure.yaml), [`infra/`](../infra/) | Optional `azd` Bicep provisioning for existing Foundry/Search plus dedicated storage and embedding deployment. |
| [`deployment/azure.yaml`](../deployment/azure.yaml) | Separate optional `azd` code package and pre-deployment guard for an existing private App Service. |
| [`tests/`](../tests/) | Unit tests for audio, streaming, state, retrieval, fixtures, application routes, credentials, evaluation, deployment guard and warmup. |
| [`.github/skills/`](../.github/skills/), [`.specify/`](../.specify/) | Initialized GitHub Spec Kit Copilot skills and supporting scripts/templates. |
| [`documents/`](.) | Architecture diagrams, code map and implementation documentation. |
| `generated/` | Ignored, reproducible local synthetic WAVs and manifest; not checked-in source. |

Use the [architecture diagrams](architecture.md) for service relationships and the
[implementation guide](implementation.md) for control flow and failure behavior.
