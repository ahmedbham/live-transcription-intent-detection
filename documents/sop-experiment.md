# Fictional SOP section experiment

This opt-in proof of concept retrieves source sections independently of the
demo's three intent categories. It is not a real-insurance ingestion or decision
system. The original PDF is authoritative; extraction can distort table layout.
Existing recording, microphone and first-useful-result behavior is unchanged.

## What is implemented

The offline generator creates six fictional PDFs, eleven physical pages, ten
reviewed procedures and 32 fixed queries. Cases include a scanned benefit table,
a table continued over two pages, identity prerequisites, missing and cyclic
references, a retired document, a restricted document, ambiguity and nonmatches.
They are a narrow test corpus, not representative insurance SOPs.

Two extraction arms use the same PDF bytes:

- Direct Content Understanding `prebuilt-layout`, API `2025-11-01`, code-point
  offsets. Raw extraction is cached by source hash, analyzer/API and encoding.
  Reviewed contiguous page assignments assemble procedures without rewriting.
- Search-managed Content Understanding with semantic chunks of up to 500 tokens,
  API `2026-10-01`, location metadata and a separate embedding skill.

The deployed path uses the direct arm's reviewed parent procedures. Small
paragraph/table-aware children are hybrid-search candidates; they are not the
display unit. Decision selects among eligible candidates by meaning and can
return `needs_context` or `no_match`. Independent relevance checks screen
alternatives. A confident comparative primary selection is not vetoed by a
second binary relevance question. The experimental SOP probability cutoff is
0.8; this does not change the existing demo's 0.95 usefulness cutoff and is not
a calibrated safety guarantee.

The result includes original extracted text, reconstructed tables, document
version/effective date, physical PDF pages, applicability, alternatives and up to
five one-hop prerequisites. Missing, inaccessible and deeper references are
explicit warnings; dependency completeness is not guaranteed. Each PDF request
rechecks eligibility and SHA-256 integrity. Source text is never inserted as
HTML; only table structure and bounded numeric cell spans are reconstructed.

All app-authorized users have the fictional `demo` scope. `restricted`, retired,
future and unapproved documents are excluded. This is **not per-user document
authorization**. Catalog identities must be unique; this is not a general
version-conflict resolver. The experimental index, private container and managed
comparison objects are separate from the existing synthetic demo.

## Operator workflow

Install the extra only on the ingestion machine:

```powershell
python -m pip install -e ".[sop]"
python -m transcription_demo.sop_fixtures --output <fictional-corpus-directory>
```

Set the normal Foundry, Search, Blob and embedding environment variables from
the main README. Keep those resources in the approved environment. Stage and
review extraction before publication:

```powershell
python -m transcription_demo.sop_ingest `
  --directory <fictional-corpus-directory> --output <extraction-directory> `
  --index sop-<fresh-revision> --container sop-<dedicated-container>
```

Review the PDF against the staged catalog: complete procedure/scope, table
headers, every critical cell, units, footnotes, page assignments and references.
The POC uses reviewed page assignments because this corpus puts procedure
boundaries on page boundaries; it does **not** solve arbitrary within-page
segmentation. A table escaping a reviewed selection rejects ingestion rather
than extending content beyond its cited pages. Real-document upload and
automatic LLM approval are deliberately absent.

For this fictional corpus only, rerun with `--approve-fictional`. The publisher
refuses an existing Search index. A failure can leave an inactive partial
publication: inspect and remove only that failed run's dedicated objects or
choose fresh names; never activate an incomplete run. Catalog publication uses
an immutable revision path printed by the command.

Activate only after verifying the published artifacts:

```powershell
$env:SOP_ENABLED = 'true'
$env:SOP_SEARCH_INDEX = 'sop-<fresh-revision>'
$env:SOP_STORAGE_CONTAINER = 'sop-<dedicated-container>'
$env:SOP_CATALOG_BLOB = 'catalogs/<printed-revision>.json'
```

These are App Service application settings when hosted. Normal installation
does not need the PDF-generation extra. `SOP_ENABLED` defaults to false;
setting it to false hides the panel and makes query/source routes return 404.
An enabled service validates its catalog on startup. Roll back by disabling
SOP mode; do not delete the original demo index or container.

In the panel, enter a fictional request and choose **Find SOP sections**.
For example: `I need to change my name after getting married`. Product and
state are explicit operator confirmations, not inferred defaults. The fictional
acupuncture procedure requires product `Maple` and state `OR`.

To refine from live audio, check **Use completed live turns** before starting.
The last sixty seconds (at most 12,000 characters) stay in browser memory.
Customer turns trigger retrieval; CSR turns provide context. A new search
cancels/invalidates old responses and hides the previous selection while waiting.
New live sessions clear live SOP context. Queries are processed by configured
Azure services; no application transcript persistence is added.

## Private managed indexing

The managed comparison requires a Search managed identity with **Storage Blob
Data Reader** on only the SOP container and the documented **Cognitive Services
User** and **Cognitive Services OpenAI User** roles on the chosen Foundry resource.
Use a supported Search tier/region/creation date for private skillset execution.
Create and approve a Search-to-Blob shared private link and select private indexer
execution. Keep Blob public access disabled; do not add a public network bypass
to make the experiment work. The managed indexer has no schedule.

```powershell
python -m transcription_demo.sop_compare --name sop-<fresh-comparison> `
  --container sop-<dedicated-container> --storage-resource-id <verified-storage-arm-id> `
  --output <comparison-directory>
```

The command refuses existing named objects and records definitions, status,
errors, chunks and elapsed time. Partial failures are explicit and can leave
isolated objects for inspection. It does not activate the managed index in the
app. Shared private links and service usage can incur charges.

When running offline ingestion/evaluation through an approved private proxy,
`SOP_PROXY_URL` configures only the Blob client, for example
`socks5h://127.0.0.1:<proxy-port>`. Do not put that setting on the hosted app;
the app uses its existing VNet connection and managed identity.
The deployed paid App Service worker has Always On enabled to avoid an idle
worker/cold start behind private authentication. It remains a single instance;
the public-ingress and authentication settings are unchanged.
FastAPI is pinned to the locally exercised release: a newer unconstrained
release's native telemetry failed on App Service's bundled OpenTelemetry logger
API before reaching any HTTP route. Upgrade only with a hosted HTTP smoke check.

## Evaluation and decision

```powershell
python -m transcription_demo.sop_evaluate `
  --manifest <corpus-directory>\manifest.json --catalog <extraction-directory>\catalog.json `
  --output <evaluation-file>.json
python -m transcription_demo.sop_benchmark `
  --manifest <corpus-directory>\manifest.json --catalog <extraction-directory>\catalog.json `
  --managed-index sop-<comparison-index> --output <retrieval-comparison-file>.json
```

The benchmark adds a semantic configuration only to the dedicated SOP index.
The online app still uses ordinary hybrid search. Retrieval recall measures
eligible unique candidate parents before model selection; returned recall,
primary accuracy and status accuracy are reported separately. Managed chunks
are mapped to reviewed parent procedures by document and overlapping pages;
that discovery metric does not establish procedural completeness.

Observed comparison: both extraction arms processed all six PDFs. Managed
ingestion emitted seven chunks with no indexer errors/warnings and took 14.169
seconds of indexer execution (77.977 seconds including object creation/polling).
It combined several procedures into individual chunks and did not resolve
cross-document prerequisites. The direct catalog contains ten reviewed parents
and ten child chunks. Hybrid, hybrid with semantic reranking, and managed chunk
discovery each achieved 100% candidate recall@5 on the 22 positive cases. The
small corpus provides no evidence that paid reranking improves selection.
An uncached direct extraction pass took 31.745 seconds in total and reported
eleven `documentPagesStandard` units; individual PDFs took 4.323-8.256 seconds.
This excludes PDF generation, review, embeddings and publication.
The direct pass was sequential; managed indexing can process documents in
parallel, so these wall times are not an equivalent per-document speed comparison.

The final online-selection run used the published Azure catalog and actual
Search/Decision services:

| Measure | Observed |
| --- | --- |
| Candidate and returned procedure recall@5 | 22/22 positive cases |
| Correct primary selection | 20/22 positive cases |
| Correct ready/context/no-match status | 30/32 cases |
| Retrieval plus selection/assembly latency | p50 7.199 s; p95 8.425 s |

Two positive queries, about where letters go after a mailing update and the
review needed for an interstate move, conservatively requested clarification
instead of selecting a primary. Their expected sources remained candidates.
All ten seeded ambiguity/applicability/nonmatch cases had the expected status
in that run. These figures are not transcription latency or a production SLA.

Both arms' critical extracted text checks retain the seeded address fields, verification
stop condition, marriage evidence, acupuncture values/units and footnotes.
Original PDF hashes are verified; retired/restricted PDFs are denied.
Table geometry is **not** certified: extraction introduced a blank column in a
continued table. Open the PDF for the visual original.

**Go:** continue this fictional, opt-in experiment using reviewed parent
assembly. **No-go:** real SOPs or real member guidance. Real readiness requires
sanitized representative PDFs, independent insurance-domain review, reliable
within-page boundaries and scope inheritance, production per-user ACL/version
handling, stronger reference resolution, adversarial evaluation and a live
latency budget.

Gold annotations and implementation share authorship. Probability thresholds
and model results are provisional and can vary between runs. Actual monetary
charges have not been reconciled; standard-page usage, request counts and elapsed
times must not be presented as dollar costs.

## References

- [CU semantic chunking in Search](https://learn.microsoft.com/azure/search/search-how-to-semantic-chunking-content-understanding)
- [CU document elements and spans](https://learn.microsoft.com/azure/ai-services/content-understanding/document/elements)
- [Private outbound indexing](https://learn.microsoft.com/azure/search/search-indexer-howto-access-private)
- [Keyless skillset attachment](https://learn.microsoft.com/azure/search/cognitive-search-attach-cognitive-services)
