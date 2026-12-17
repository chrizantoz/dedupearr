# Contributing to Dedupearr

Thanks for looking under the hood. Dedupearr is small on purpose: one Python file, one HTML page, a SQLite file, and a test harness that is bigger than the app. Here is how to work on it without breaking the promises it makes.

## 🧭 The three rules

1. **A verdict needs evidence.** A hardlink is a shared inode across the library and the download folder. "Stored twice" needs identical content, confirmed by checksum. Same size with different content is "Looks alike", never waste. If you add a verdict, add the rule that proves it and a fuzz invariant that checks it.
2. **Nothing is changed without a dry run and an undo.** Every fix shows its steps as a dry run first (`FIX_MODE=dryrun` is the default), runs only when someone presses its button with `FIX_MODE=on`, moves files to a holding bin instead of deleting them, and can be undone for 14 days. A pair whose header differs is never relinked.
3. **Plain language first.** Every verdict gets a name a non-technical person understands, every file one sentence that says what it is and what would change, every button a verb. Codes and paths stay under *evidence*.

## 🗂️ Where things live

| what | where |
|---|---|
| the whole backend: scanner, verdicts, scheduler, HTTP API | `dedupearr.py` |
| the whole page | `ui.html` |
| plain names and sentences | `LABEL` and `sentence()` in `dedupearr.py` |
| the fake disk with every situation | `tests/fake_disk.py` |
| tests | `tests/` (see `docs/TESTING.md` for what each one proves) |
| UI bots and fixtures | `uibot/` |
| docs for users | `docs/USER-GUIDE.md`, `docs/INSTALL.md`, `FEATURES.md` |
| roadmap | `ROADMAP.md` (pick an unticked item or open an issue first for anything bigger) |

## 🧪 Before you open a pull request

```bash
python3 tests/plain_language.py && python3 tests/verdicts.py && python3 tests/api.py
python3 tests/fuzz_disk.py 25 && python3 tests/chaos.py && python3 tests/perf_budget.py && python3 tests/mutation_check.py all
cd uibot && npm install && node ui_bot.js ../ui.html fixtures && node fuzz_ui.js ../ui.html fixtures 300 && python3 lint_checks.py && python3 lint_buttons.py && cd ..
```

CI runs all of that plus the edge worlds, a real-browser pass with screenshots, ruff and an image scan. A pull request needs the `test` job green; the maintainer merges with squash.

## ✍️ Adding a verdict

1. Decide it in `judge()` with a code, the evidence string and whether it counts as waste.
2. Give it a plain name in `LABEL` and a sentence in `sentence()`; add it to `NEEDS_YOU` if a person has to decide.
3. Plant the situation in `tests/fake_disk.py` and assert it in `tests/verdicts.py`; add a golden sentence to `tests/plain_language.py`; add its rule to `tests/fuzz_disk.py`; add a mutant to `tests/mutation_check.py` that breaks it.
4. Give it a tone in the page (`TONE` map) and, if it needs a filter, a chip.
5. Describe it in `FEATURES.md`, `docs/USER-GUIDE.md` and `CHANGELOG.md`.
6. If the verdict will show up on libraries that run today, add its code to `NEW_KINDS` (one code per line) in the same pull request. See below.

## 🆕 A release that adds a kind of verdict (`NEW_KINDS`)

Before a new image goes live, the staged update (`docs/dedupearr-deploy.sh update`) runs it on a copy of the database and compares its verdicts with production's. A kind of verdict that production never had, appearing on 5 or more files, holds the release back: usually that is a rule gone wrong, not a disk that changed overnight.

When the new kind is the point of the change, say so:

1. Put its code (as in `LABEL`) in the `NEW_KINDS` file at the top of the repository, one per line; `#` starts a comment. CI fails if a line is not a code or names a verdict `LABEL` does not have.
2. CI writes the list into the image as the label `io.github.chrizantoz.new-kinds`. The staged update reads that label from the very image it staged, never from a tag or another image, and lets only those kinds appear from nowhere. They are still named in the log and in the update message, with their count and a few of their files, so a person can look. Any other new kind, a kind that vanishes, a total that swings by more than 20 % and a client staging could not read still hold the release.
3. Once an update with the new kind is live, production has the kind and the declaration no longer matters: empty `NEW_KINDS` again in the next pull request. Leaving it filled would let the same kind come back unchecked one day, after production had none of it again.

An image without the label (built by hand, or before this rule existed) gets the strict rule for every kind.

## 🐞 When a bug is found

Every bug found in the wild produces three things in the same commit: the fix; a check in the test bots that would have caught it (a bot check, a fuzz or chaos case, a mutant, or a browser persona), so that class of bug cannot come back; and an issue on the board for any feature, wording, design or bot improvement the debugging revealed, even when it is not done now.

## 🐛 Reporting problems

Use the issue templates. For anything security-related, use the private report on the Security tab instead of an issue.

## 📄 Licence

GPL-3.0. By contributing you agree your changes are licensed the same way.

## 🚀 Releasing

`scripts/release.sh vX.Y.Z` runs the whole checklist (checks, notes from the changelog, screenshots, tag, GitHub release, boot check). `docs/RELEASING.md` explains each step.
