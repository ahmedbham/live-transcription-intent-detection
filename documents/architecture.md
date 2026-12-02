# Architecture and Azure services

This is a **synthetic-data demonstration**, not a production healthcare system. The
application is a Python/FastAPI process that calls model and data services directly;
it does not use a Foundry Agent, Foundry Agent Service, or Microsoft Agent Framework.
The diagrams describe the code as implemented, not a proposed agent architecture.

An [editable Excalidraw overview](system-overview.excalidraw) complements the
diagrams below. Open it in [Excalidraw](https://aka.ms/excalidraw). The
[repository map](repository-structure.md) and [implementation guide](implementation.md)
explain the modules and behavior in detail.

## Runtime and service boundaries

```mermaid
flowchart LR
    Browser["Browser UI<br/>recording playback or one microphone<br/>manual speaker selection, transcript, result"]
    App["FastAPI application<br/>local process or optional private App Service"]
    Files["Generated local files<br/>explicit local mode"]
    Blob[("Azure Blob Storage<br/>manifest, audio, content<br/>default source")]
    RT["Foundry gpt-live-transcribe<br/>two realtime WebSocket sessions"]
    Decision["Foundry Decision-1.1<br/>intent and usefulness"]
    Embed["Foundry embedding deployment"]
    Search[("Azure AI Search<br/>category-filtered vector index")]
    Identity["Microsoft Entra ID<br/>DefaultAzureCredential"]

    Browser <-->|"HTTP/NDJSON or tagged PCM WebSocket"| App
    App -.->|"DATA_SOURCE=local"| Files
    App -->|"DATA_SOURCE=blob: read"| Blob
    App <-->|"PCM input; transcription events"| RT
    App <-->|"classify; assess usefulness"| Decision
    App <-->|"query embedding"| Embed
    App <-->|"vector query and candidate"| Search
    App -.->|"tokens for service APIs"| Identity
```

In the existing demo environment, the Foundry resource is `westus3bham-resource`,
Search is `livetranscribebham`, and the dedicated index is `ltid-synthetic-demo`.
`ltid-embedding-small` is the embedding deployment. The dedicated Blob account
`ltiddddbc5d78ee044` has public network access disabled and has been validated
from the private network. Azure resources and previously assigned roles persist and
may incur costs.

The browser fetches audio separately from the request that starts processing; the
server also reads the recording for processing. Playback begins from the user's
click while the separate analysis request starts. Playback and processing are
independent and are not guaranteed to be synchronized.

## Live input flow

```mermaid
flowchart LR
    M["One microphone"] --> CW["Browser capture + resampling"]
    S["Manual Customer / CSR selection"] --> CW
    CW -->|"20 ms tagged PCM + speaker changes"| WS["Same-origin WebSocket<br/>one session, two-minute limit"]
    WS --> V["Independent VAD + transcription sessions"]
    V --> T["Speaker-labelled transcript"]
    T --> Q["Customer intent and retrieval"]
    Q --> O["At most one cited useful result"]
```

The capture graph has muted output, so the app does not monitor the input.
At each manual switch, buffered old-speaker audio is sent before the switch;
the server finalizes the previous turn or clears its silence. Users must pause
until the switch is ready; overlapping speech cannot be separated.
Manual stop and the server deadline stop accepting audio, then drain pending work
for up to 10 seconds. Audio and transcripts are not saved by the app; the Azure
services receive and process them under their own policies. The microphone does
not automatically capture telephone/system audio.

## One recording: transcription to result

```mermaid
sequenceDiagram
    autonumber
    participant UI as Browser
    participant API as FastAPI / runtime
    participant STT as Foundry transcription
    participant D as Foundry Decision
    participant E as Foundry embedding
    participant S as Azure AI Search
    participant B as Blob Storage

    UI->>API: POST /run/{id}
    API->>STT: Open one session per audio channel
    API-->>UI: ready (NDJSON)
    loop 100 ms stereo frames, paced in real time
        API->>STT: Append mono PCM for both speakers
        Note over API: Per-channel VAD: 500 ms silence or 4 s cap
        API->>STT: Commit when that channel endpoints
        STT-->>API: Completed transcription
        API-->>UI: transcript event
        opt Completed customer turn before a match
            Note over API: Queue evaluation; representative turns provide context
            par Intent classification
                API->>D: Classify bounded transcript
                D-->>API: Intent and probability
            and Embedding prefetch
                API->>E: Embed retrieval query
                E-->>API: Query vector
            end
            alt Intent accepted
                API->>S: Filter by category and retrieve top vector hit
                S-->>API: Candidate and score
                opt Candidate score accepted
                    opt Blob mode
                        API->>B: Read content/{id}.json
                        B-->>API: Content matching candidate id and category
                    end
                    API->>D: Assess candidate usefulness
                    D-->>API: Relevance probability
                end
            end
            alt Useful result
                API-->>UI: match; no further intent evaluation
            else No intent, no candidate, or candidate not useful
                Note over API: Continue on later customer turns
            end
        end
    end
    API-->>UI: finished
```

This is a logical sequence, not a strict ordering of every event: transcription
continues while a customer evaluation runs. Completed customer turns are queued and
processed serially; representative turns do not trigger evaluation. Only a
completed transcript triggers evaluation; partial transcription deltas are not
used for speculative requests. A result is emitted once at most, but transcription
continues through the remainder of the recording.

## Synthetic data and indexing

```mermaid
flowchart LR
    Specs["fixtures.py<br/>30 fictional scenarios"] --> Voice["synthesize.ps1<br/>Windows speech voices"]
    Voice --> Local["generated/<br/>stereo WAV + manifest"]
    Specs --> Local
    Local --> Publisher["setup_assets.py"]
    Publisher -->|"audio, content, manifest"| Blob[("Azure Blob Storage")]
    Publisher -->|"content batch"| Emb["Foundry embeddings"]
    Emb -->|"vectors"| Publisher
    Publisher -->|"documents + vectors"| Search[("Azure AI Search")]
```

Blob holds `manifest.json`, `audio/{id}.wav`, and `content/{id}.json`. Search
contains the content text and vector alongside its ID and category. Indexing uses
the configured embedding deployment, which must also be used for queries. The
publisher can run just one branch with `--only blob` or `--only search`. Asset
publication overwrites matching IDs; use dedicated resources.

## Hosting and security boundary

```mermaid
flowchart LR
    Client["Browser and deployment client<br/>inside authorized network"]
    Host["Optional private App Service<br/>authentication + HTTPS"]
    Runtime["FastAPI process"]
    PrivateBlob[("Private Blob endpoint")]
    Azure["Foundry and Search<br/>configured endpoints"]
    Client -->|"private app / SCM endpoints"| Host
    Host --> Runtime
    Runtime -->|"VNet integration and private DNS"| PrivateBlob
    Runtime -->|"authorized API calls"| Azure
```

The application does not implement its own user
authentication. The separate `deployment/azure.yaml` packages it for an existing,
private, authenticated Linux App Service and invokes a pre-deployment guard. The
guard checks selected site and authentication settings, WebSockets and single-instance
capacity at deployment time, not later scaling, autoscale rules, network reachability,
RBAC, authorized users, or the correctness of all application settings. App Service
inbound private access and outbound VNet integration are distinct requirements.

The root `azure.yaml` and `infra/` define a different operation: optional provisioning
of a private storage account/container and an embedding deployment against an
existing resource group, Foundry account and Search service. They do not create a
private endpoint, DNS, roles, an app host, fixture data or a Search index. See the
[README](../README.md) for setup, deployment prerequisites and current limitations.
