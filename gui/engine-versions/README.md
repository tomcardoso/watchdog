# The engine's version lists

Every Python library the app installs on a reporter's computer, at one exact version with the fingerprints (hashes) of its files, for each platform a release ships for. The installer carries its platform's list and installs from that alone (`src/main/engine.ts`, D505). A new version of a library reaches nobody until it is in here and the Reading check has read a PDF, a scan, a Word file and a recording with it.

`<platform>/requirements.txt` and `src/watchdog/gui/capture-requirements.txt` (the optional capture browser) are written by `scripts/lock-engine.mjs`. Don't edit them by hand.

## Updating them

Once per release, before its installers are built, and whenever a security alert names one of these libraries:

1. Run **Actions → Update engine versions**. It pushes a branch and links to a new pull request.
2. Open the pull request. Reading check installs the lists on all four platforms and reads the files.
3. Merge it when every platform passes. If one fails, cap the library in `pyproject.toml` (or, for one platform, in `lock-engine.mjs`) with a comment saying why, and run it again.

A pull request that adds a dependency to `pyproject.toml` must add it here too, or `tests/test_engine_versions.py` fails: run the workflow with **upgrade** off on that branch.

The lists leave out any version less than a week old, because a hijacked release is usually found and withdrawn within days. Anthropic's two libraries and PyTorch are exempt; `lock-engine.mjs` says why.

## Platforms

- **Mac, Apple silicon**: macOS 14 or later, the oldest with ready-made builds of the document reader. On macOS 13 the app still resolves versions on the computer itself, as it did before there were lists; that install is untested.
- **Mac, Intel**: macOS 13 or later. PyTorch stopped making Intel Mac builds at 2.2.2, which holds back NumPy, pandas, GLiNER, OpenCV and transformers; these get no more fixes, so GitHub keeps listing alerts for them. Docling and Pillow, which open the reporter's files, are current. docling-parse has no current Intel build and is left out: Docling opens PDFs with pypdfium2 there. cryptography stopped at 48.0.1, whose flaws are in certificate and PKCS#7 code Watchdog never calls.
- **Windows** and **Linux**: PyTorch's processor-only builds.
