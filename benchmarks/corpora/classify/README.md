# Classifier corpus

57 public documents covering 31 of the record skills, for comparing classifier models and how many
opening pages to show them (`classify_pages`). First used 2026-12-23 (#531;
`benchmarks/2026-12-23-post-processing-long-document-classifier-results.md`).

**The documents are not in the repository.** Some are under copyright, and several concern private
individuals. What is here:

- `expected.yaml`: each file's right skill, labelled before any run.
- `sources.tsv`: where each file came from and its sha256, tab-separated.

## Running it

Download the files into this folder under the names in `sources.tsv` and check their hashes (a web
page's will have changed). Only each PDF's first five pages are needed. The runner skips the
classifier sweep until a PDF is here. No `.yml` sidecars: a pinned skill skips classification (D120).
Do not commit the documents.

The sweep's `fixed` stages in `benchmark.yaml` use DeepSeek, since classifying is all it measures and
the app classifies and extracts in one pass. With only an Anthropic key, call
`orchestrate._classify` on the prepared pages instead, as the first run did.

## Not covered

`vehicle-registrations`, `general-records`, and `bankruptcy` (corpus-v1 has it). No document is a
badly scanned one, and no letter or bundle with several pages before the real document is included.
The runner reads only the PDFs, so the seven text and web files need the direct call.
