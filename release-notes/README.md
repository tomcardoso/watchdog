# Release notes

One file per stable release, named for its version (`1.4.0.md`), written in the pull request that bumps `version` in `pyproject.toml`. App release puts it at the top of the release's page, so nobody has to edit the page afterwards. A stable release without one stops before anything is built, and so does the bump's own pull request (`tests/test_release_notes.py`).

The file has two parts:

1. **A short account, first.** One to three plain paragraphs, 40 to 200 words in all, before any heading or list: what changed for a reporter since the last release, why it matters, and anything to do after updating. Write it as you would tell a colleague. It isn't a list in sentences.
2. **The list.** Bullets under `##` headings, grouped by what a reporter does.

App release adds the download instructions and the list of merged pull requests below it. The rules for `docs/` apply: serious, precise, no hype, Canadian English. Never name an investigation.

To see the finished page: `python scripts/release_notes.py show 1.4.0`.
