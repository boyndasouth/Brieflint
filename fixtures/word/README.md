# Word fixtures (M2, M3)

| File | Text twin (CLI reference) | What it exercises |
|---|---|---|
| `fixture1_mata.docx` | `backend/tests/fixtures/mata_excerpt_word.txt` | Fake cites from *Mata v. Avianca*. `925 F.3d 1339` twice in one paragraph; a non-breaking space in `905 F. Supp. 2d 121`; a double space in `174 F.3d  366`; Zicherman and Holliday again in a table. |
| `fixture2_clean.docx` | `backend/tests/fixtures/clean_excerpt_word.txt` | Real cites. `634 F.3d 647` twice in one paragraph; a non-breaking space in `732 F.3d 104`; a double space in `496 U.S.  384`; Chambers and Reich again in a table. |
| `fixture3_altered.docx` | `backend/tests/fixtures/altered_excerpt_word.txt` | M3 quote checks: `backend/tests/fixtures/altered_excerpt.txt` with Word's curly quotes and apostrophes. One altered quote (Storey, `problem` with a diff; the change drops "not", so the sentence also contradicts Storey and C4 flags it too, M4); one misattributed proposition (Fishoff, for M4); correct quotes with `[A]n`, `[appellate]`, `[i]n`, an ellipsis and "(emphasis added)"; a short cite, an `Id.` in the next paragraph and a `supra`, each with its own quote. |

Both start with a heading and an empty paragraph, so paragraph ids (original `body.paragraphs` indexes) have gaps.

Fixtures 1 and 2 only repeat cites the M1 fixtures already contain, so every cite has the original fixture's verdict, and the offline tests replay the M1 recordings (`tests/test_fixtures_e2e.py`, `tests/test_api.py`).

Regenerate the docs and their twins (don't edit either by hand):

```
uv run --project backend --with python-docx python fixtures/word/make_docx.py
```

CLI reference for the manual Word check:

```
cd backend
uv run brieflint check tests/fixtures/mata_excerpt_word.txt
uv run brieflint check tests/fixtures/clean_excerpt_word.txt
uv run brieflint check tests/fixtures/altered_excerpt_word.txt
```
