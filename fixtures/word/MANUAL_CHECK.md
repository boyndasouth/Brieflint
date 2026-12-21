# Manual check, M2–M6 (run in Word desktop AND Word on the web)

Setup: README → "Run the add-in locally (Windows)". Use copies of the fixture docs, not the originals.

CLI reference (run once, from `backend\`):
`uv run brieflint check tests/fixtures/mata_excerpt_word.txt` and `… clean_excerpt_word.txt`.
Compare the pane with **your** CLI run. Offline, from the recordings, the CLI gives:
fixture 1: 16 citations, 0 verified, 13 problems, 1 warning, 2 unverifiable, 0 not checked.
fixture 2: 15 citations, 13 verified, 0 problems, 0 warnings, 0 unverifiable, 2 not checked.

The pane's wording differs from the CLI's in only three places:
- The summary says "couldn't check" where the CLI says "unverifiable".
- An unverifiable reason reads "Couldn't check: <reason>", with the reason's first letter in lowercase.
- The CLI's "Refers to c8." prefix appears as its own line, "Refers to <full cite>".

## 1. Open
- [ ] The pane opens. You may briefly see "Waking the server…", then **Check document** becomes clickable.
- [ ] Copy the **Host:** line at the bottom for your report.

## 2. Fixture 1 (`fixture1_mata.docx`)
- [ ] **Check document.** The summary reads `16 citations · 0 verified · 13 problems · 1 warning · 2 couldn't check · 0 not checked`.
- [ ] The groups are in this order: Problems (13), Warnings (1), Couldn't check (2). Each item's reason matches the CLI.
- [ ] The two Westlaw items read "Couldn't check: CourtListener doesn't index Westlaw/Lexis numbers…". They are styled neutral (dashed grey edge), not red.
- [ ] Highlights: every problem cite is red and Shaboon (`2013 IL App (1st) 111279-U`) is yellow. The two WL cites have no highlight.
- [ ] The text is unchanged, and no content-control boxes or tags are visible.
- [ ] Click each item. Word selects **exactly** that cite. Especially:
  - [ ] The two `925 F.3d 1339` items. The first selects the cite after "squarely so held in Varghese…", and the second selects the one after "Plaintiff relies above all on…", in the same paragraph.
  - [ ] `905 F. Supp. 2d 121` (it has a non-breaking space) and `174 F.3d  366` (it has a double space).
  - [ ] The table rows: `516 F.3d 1237` (Zicherman) and `738 F.2d 1153` (Holliday). Each selects inside the table, not the earlier body-text cite.
  - [ ] `Id. at 1255` and `925 F.3d at 1345`.
- [ ] No item shows "Couldn't find this citation in the document."
- [ ] Click **Check document** again. You get the same results and highlights. Then **Clear highlights** should say "…from 16 citations", not 32, which shows there are no duplicate markers.
- [ ] After **Clear highlights**, no highlight is left anywhere and the text is unchanged. On desktop, Developer → Design Mode shows no content controls. Clicking an item still selects its cite (by searching again).

## 3. Fixture 2 (`fixture2_clean.docx`)
- [ ] The summary reads `15 citations · 13 verified · 0 problems · 0 warnings · 0 couldn't check · 2 not checked`. There are no highlights, because verified cites aren't highlighted.
- [ ] Jumps work for:
  - both `634 F.3d 647` in one paragraph;
  - `732 F.3d 104` (non-breaking space) and `496 U.S.  384` (double space);
  - `Id.` (it selects the "Id." after "no chance of success.");
  - the table rows Chambers (`501 U.S. 32`) and Reich (`479 F.3d 179`).

## 4. Your own highlight survives
- [ ] In fixture 1, highlight `174 F.3d  366` green yourself, then **Check document**. It turns red. Then **Clear highlights**: it should be green again.

## 5. Track Changes ON (fixture 1, fresh copy)
- [ ] Turn on Review → Track Changes, then **Check document**. Report:
  - Do the highlights show up as tracked formatting changes?
  - Do the content controls show up as tracked insertions?
  - How many revisions does the Reviewing Pane list?
- [ ] **Clear highlights**. Report whether any revisions are left: the Reviewing Pane revision count, and whether markup shows anything from Brieflint.
- [ ] Report whether the document text is still unchanged, with Track Changes ON and with it OFF.

**Results so far (2026-12-20):**
- **Word desktop, by hand (fixture 1):** Check with Track Changes on added 73 revisions: 32 insertions (two per content control) and 41 formatting (highlights). After **Clear highlights**, 0 revisions were left. Reject All afterwards left the text unchanged. Word on the web was not tested.
- **Offline, Word desktop engine via COM** (scratch copies of fixture 1, 3 cites, same content-control and highlight calls; not the add-in itself, so the by-hand re-check below still applies):
  - Marks made **with tracking on**: 2 insertion revisions per cite plus formatting revisions. The text is never changed.
    - **Reject All** while marks are present removes the controls and highlights and leaves the text unchanged.
    - **Accept All** keeps the controls and highlights as ordinary marks, and **Clear** still removes them.
  - **Comments are not revisions.** Neither Reject All nor Accept All removes or changes them.
  - **Clear with tracking on, after marks became permanent** (accepted, or made with tracking off) leaves one formatting revision per cite. Rejecting those brings the red highlight back **without** its content control, so Brieflint can no longer find or clear it. Clear with tracking off leaves nothing behind.
  - So Brieflint must turn tracking off for adding **and** removing marks (D41 proposal).

**One pass after slice 7 (D41): run on Word desktop AND Word on the web, fixture 1 fresh copy each time.** Keep the Reviewing Pane open (Review → Reviewing Pane) to count revisions.
- [ ] **0 Brieflint revisions:** turn Track Changes ON (For Everyone), then **Check document**. The Reviewing Pane shows 0 revisions, the highlights are there, and Track Changes is still ON.
- [ ] **Mode restored exactly:** repeat with Track Changes → **Just Mine** (desktop; on the web, use whatever modes it offers). The same mode is on afterwards. Then with Track Changes OFF: it is still OFF afterwards.
- [ ] **Reject All with marks present:** after a check (tracking ON), Review → Reject All. The text is unchanged (compare with an untouched copy). Report whether highlights or markers remain. They should, because they were added untracked. Then **Clear highlights** removes them, with 0 revisions.
- [ ] **Accept All, then Clear:** fresh copy, check (tracking ON), Accept All, **Clear highlights**. 0 revisions and no highlight left. Then Reject All: still no highlight comes back.
- [ ] **Comments with tracking ON:** check, then **Add as comments**. There is one comment per problem or warning, each starting "Brieflint:", with 0 revisions. **Add as comments** again offers **Replace** or **Cancel**. Replace leaves one set, not two. Reply to one comment yourself, then **Remove Brieflint comments**: it says it kept 1 with replies, and 0 revisions are left. Tracking is still ON throughout.
- [ ] **Closing the pane mid-check:** tracking ON, **Check document**, close the pane while results are still arriving. Reopen it: Review → Track Changes is still ON. Report any leftover highlights (**Clear highlights** should remove them).
- [ ] **No WordApi 1.4** (only if you have such a host; check the Host line): the pane shows "If Track Changes is on, Brieflint's marks will appear as revisions…". There are no comment buttons, and checking still works.

## 6. States
- [ ] Stop the backend, then reopen the pane. You should see "Waking the server…" and, after the timeout, an error with **Try again**. To shorten the wait, build with `set BRIEFLINT_WAKE_TIMEOUT_MS=15000` (PowerShell: `$env:BRIEFLINT_WAKE_TIMEOUT_MS=15000`) before starting the dev server.
- [ ] Start the backend and click **Try again**. **Check document** becomes clickable.
- [ ] Stop the backend while the pane is open and click **Check document**. You should get the plain-English error and **Try again**.

## 7. Theme
- [ ] Desktop: File → Account → Office Theme → Black, then click into the pane. It should turn dark. Back to White: it turns light.
- [ ] Web: switch dark mode on and off (View → Dark Mode, if your Word on the web has it). Report what the pane does.

## 8. Fixture 3 (`fixture3_altered.docx`, M3 quote checks)
- [x] The summary shows 1 problem and no "quotes not checked" count.
- [x] Storey (paragraph 3) is a **problem**, "Quote not found in opinion.". The quote section shows "In your brief" with the changed words struck through, then "Closest text in the opinion" with the opinion's words underlined (including **not**), then the legend.
- [x] "Open opinion on CourtListener" opens Storey v. Cello Holdings (347 F.3d 370), without also selecting the cite.
- [x] The correct quotes (Cooter, Muhammad, the two Id. quotes, Reich supra) show no quote section.
- [x] Jumps and "Refers to …": `496 U.S. at 393` → Cooter & Gell, the `Id.` in paragraph 4 → Storey, `Reich, supra, at 188` → Reich.
- [x] Fishoff (paragraph 5) shows no quote finding (proposition checks are M4).
- [x] Word on the web: the struck-through and underlined marks and the link render the same as on desktop.

**Result (M3 close-out, 2026-12-15): all pass in Word desktop and Word on the web** (manual run by the project owner).

**M4 close-out (2026-12-16):** the full check (with propositions) on fixture 3 in Word was reported successful by the project owner.

## 9. Notes on flagged citations (D35, check at M6)
D35 shows a check that couldn't run on a cite that is already a problem or warning as a note, for example "Proposition couldn't be checked: …". To find a cite that has one, look for a `Note:` line under it in `uv run brieflint check <file>`.
- [ ] Desktop: the note appears under the reason line, in muted text, and the cite keeps its Problem or Warning chip (not "Couldn't check").
- [ ] Web: the same note renders the same way.
- [ ] A cite with no finding at all still shows "Couldn't check: …" and no note.

## 10. Streaming and privacy mode (M6, D38/D39)
- [ ] Fixture 1: during **Check document**, results appear a few at a time, with "N of 16 citations checked so far…" above them. The final list and summary match §2.
- [ ] The step line under the spinner moves through "Looking up citations…", "Checking quotations against the opinions…", "Checking what each case says…" (or "Waiting for another check to finish…" if one is running).
- [ ] Turn on **Privacy mode: no AI review**. The explanation appears under the toggle. Close and reopen the pane: the toggle is still on.
- [ ] With privacy mode on, check fixture 2. No cite is a Problem only because of a proposition, and no reason says "AI review".

## 11. Budget banner (D39, deployed Space)
- [ ] If the daily AI-review limit has been reached, a blue banner says "AI review isn't available right now…" before the check (it is hidden when privacy mode is on).
- [ ] If the daily checking limit is reached, an amber banner says "Today's checking limit…" and the check stops with a plain-English message, not a crash.
- [ ] Run more checks than the hourly limit within an hour. The pane says "You've run N checks in the last hour…" and when to try again.

## 12. Footnotes (D40, WordApi 1.5)
Make a copy of fixture 2. At the end of the paragraph that ends "…347 F.3d 370, 391 (2d Cir. 2003).", insert a footnote (References → Insert Footnote) with the text `See Storey, 347 F.3d at 391; Id. at 392.` Add a second paragraph to the same footnote with `Fishoff v. Coty Inc., 634 F.3d 647, 654 (2d Cir. 2011).`
- [ ] The Host line shows WordApi 1.5 or later. **Check document**. The footnote cites appear in the list, in reading order, right after the cites of that body paragraph. The `Id.` refers to Storey.
- [ ] Clicking each footnote cite selects it inside the footnote, or the item shows "Couldn't find this citation in the document." Report which. Nothing is dropped.
- [ ] Report whether footnote cites flagged as problems or warnings get highlighted. (Word doesn't document content controls inside footnotes.)
- [ ] **Clear highlights** removes highlights in the body and the footnotes. The count includes the footnote cites, and the text is unchanged.
- [ ] Report whether a body paragraph's cite next to a footnote mark is still selected exactly. (Word doesn't document whether paragraph text includes the mark.)
- [ ] On a host without WordApi 1.5 (if you have one): an amber banner says "Footnotes not checked (this version of Word can't read them)…" after each check.

## 13. Web playground (D42)
- [ ] Open the playground URL. Paste `backend/tests/fixtures/clean_excerpt.txt` and click **Check text**. The summary matches the CLI's for that file.
- [ ] The character counter shows. Paste more than 200,000 characters: the box turns red, says "Too long to check at once", and **Check text** is disabled.
- [ ] Reload the page: the text and results are gone. The URL never contains any of the text. DevTools → Application shows nothing for this site in Local storage, Session storage or Cookies.
- [ ] Privacy toggle and disclaimer are shown. Clicking a result does nothing in particular (there's no document to jump to).

## 14. Deployed URLs (slice 10)
Run §1–§3, §10, §12 and §13 again with the add-in sideloaded from the public manifest URL, on desktop and on the web. Also record:
- [ ] In the pane, open DevTools (web: F12; desktop: right-click → Inspect, if enabled). Network → a request to `/v1/checks`: the `Origin` request header (D43 CORS question).
- [ ] Results still stream one by one through the Space's proxy, not all at the end.

## Report back
For each host:
- the Host line;
- pass or fail for each box above;
- any cite that showed "Couldn't find…" or selected the wrong text;
- what you saw with Track Changes on;
- §12 footnote results and the §14 `Origin` header;
- the §5 after-slice-7 pass, per host.

Web only: also include any `Brieflint:` lines from the browser console (F12).
