# Synthetic live transcription and intent detection

This demonstration streams a prerecorded stereo WAV at real-time speed. The left
channel is the customer and the right channel is the representative. Each channel
uses a separate Foundry transcription session. Customer utterances trigger Decision
classification and category-filtered Azure AI Search vector retrieval. Decision then
assesses whether the selected content addresses the specific question. In Blob mode,
the selected content is fetched from Blob after Search identifies the candidate. Detection
continues after an unclear intent, low-scoring or irrelevant result, or recoverable
service error, and stops after one useful result or the end of the recording.

**Synthetic data only.** The generated content is fictional and must not be used for
real benefit, policy, or coverage decisions. The app has no built-in authentication.
Run it on localhost unless it is behind a private, authenticated hosting boundary as
described below; never expose it publicly.

## Documentation

- [Architecture and Azure service diagrams](documents/architecture.md) and
  [editable Excalidraw overview](documents/system-overview.excalidraw)
- [Repository structure](documents/repository-structure.md)
- [Functionality and implementation](documents/implementation.md)

## Prerequisites

- Python 3.11+, PowerShell 7, and Windows with at least two installed
  `System.Speech` voices (for fixture generation).
- Azure CLI signed in to the intended tenant; the user or managed identity needs
  access to Foundry model inference, Search index management and data, and Blob data.
- Existing Foundry transcription, Decision, and embedding deployments; Azure AI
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
python -m uvicorn transcription_demo.app:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`. The generator creates 30 distinct fictional content
items and 30 stereo recordings, ten per category, with varied pre-question delays.
It refuses to overwrite an existing manifest. The publisher creates a dedicated
Search index if absent, indexes the content, and uploads recordings, content, and
manifest to Blob. It overwrites assets with the same IDs in the configured container
and index; use dedicated resources. If re-running only one portion, pass
`--only search` or `--only blob`.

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
azd env set FOUNDRY_ACCOUNT_NAME <existing-foundry-resource>
azd env set SEARCH_SERVICE_NAME <existing-search-service>
azd env set EMBEDDING_DEPLOYMENT ltid-embedding-small
azd provision --preview
# After reviewing the preview:
azd provision
```

The deployment outputs the endpoint settings listed above. Set them in the shell
before generating or publishing assets. Provisioning does not create private
network connectivity, grant roles, upload assets, create the Search index, or deploy
the application code. Arrange an authorized private endpoint and network path before
using Blob. This configuration does not deploy a public service.

### Optional deployment to an existing private App Service

The separate `deployment\azure.yaml` packages the application for an existing,
dedicated Linux App Service. This deployment path has not been exercised end to end
because no suitable private target is available. Before deploying:

- Configure private endpoints and DNS for both the app and its deployment endpoint,
  disable the app's public network access, and require HTTPS. The deployment machine
  must be able to reach the private deployment endpoint.
- Enable App Service Authentication with an identity provider, require authentication
  for every application path, and use no external authentication configuration file.
  Configure appropriate authorization for the intended users.
- Configure Linux Python 3.11 or later and this exact startup command:
  `python -m uvicorn transcription_demo.app:app --host 0.0.0.0 --port 8000`.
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
runtime and startup command, and mandatory App Service Authentication. It does not
create or verify network routes, role assignments, identity-provider authorization,
application settings, or Blob connectivity. The package excludes local generated
data, environment files, repository metadata, and tests.

## Verification and limitations

Run `python -m unittest discover -s tests -v`. To replay the generated corpus against
the configured live services, run:

```powershell
python -m transcription_demo.evaluate --directory generated --concurrency 3
```

The evaluation reports endpoint-to-result and an estimate of question-end-to-result
for successful matches only. It reads audio locally and uses content returned by
Search, not the Blob content path. The latter estimate uses the last audible customer-channel
sample in each generated single-question recording and server-side event timing.
Neither includes browser playback synchronization or screen rendering, and neither
establishes complete key-phrase-to-screen latency. The latest warmed run returned the
expected category and topic for all 30 generated calls, with a 2.739-second
endpoint-to-result p95 and an estimated 3.343-second question-end-to-result p95.
Earlier runs included a 29/30 result; this variation is not evidence of dependable
accuracy. The corpus is not an independent test set.
The setup was exercised with the
specified Foundry and Search services and an embedding deployment named
`ltid-embedding-small`; the dedicated `ltid-synthetic-demo` index contains the 30
synthetic items. The new storage account `ltiddddbc5d78ee044` has public network
access disabled and cannot be reached from this environment; publish the Blob assets
from an authorized private network. Scoped Search Index Data Contributor and Storage
Blob Data Contributor roles were granted to the signed-in user on the Search service
and new storage account respectively. These Azure resources and role assignments
persist and may incur costs.

The endpoint detector uses WebRTC VAD with a 500 ms silence trigger and a 4-second
cap. Shorter endpointing can split hesitant speech; VAD behavior and thresholds still
need validation on representative recordings.
Transcript context is bounded to 60 seconds and 12,000 characters. Embeddings are
prefetched concurrently with intent classification to reduce latency; this can incur
embedding cost for utterances that have no matching intent. Application logs contain
stage durations and acceptance scores, not transcripts. Each retrieved candidate also incurs a Decision
relevance check. The UI displays endpoint-to-result time, not
key-phrase-to-render latency. Live examples have exceeded the 2.5-second target, so
further latency and accuracy work is necessary. A text-query check on the 30 generated
items returned the matching topic at rank one, but this is not an independent
evaluation set and does not measure false positives or establish production quality.

At startup the app makes one synthetic Decision request, one embedding request, and
one Search query to warm shared connections. These requests may incur charges.
Warmup failures are logged and do not prevent later attempts.

One synthetic recording and content item were uploaded and retrieved through a local
Blob emulator over HTTPS. This does not validate the private Azure Storage account.

GitHub Spec Kit is initialized with the Copilot integration and PowerShell scripts.
Use `/speckit-specify`, `/speckit-plan`, and related skills in a new Copilot session.
