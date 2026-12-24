# Files the reading check reads

`scripts/reading_check.py` reads these four with the real document-reading libraries and checks what
came out. They are small so the check can run before every release.

| File | What it is |
|---|---|
| `annual-report-page.pdf` | One page of a public university's annual financial report, with a text layer and tables (from `benchmarks/corpora`) |
| `court-order-scan.pdf` | The first page of a public court order, a scan with no text layer (from `benchmarks/corpora`) |
| `letter.docx` | An invented letter with a table |
| `speech.mp3` | Eleven seconds of John F. Kennedy's 1961 inaugural address, a United States government recording in the public domain |
