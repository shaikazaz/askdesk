# AskDesk Status

## FEATURE FREEZE from 2026-12-17
Only deploy (Prompt 10), reliability (Prompt 11), fixes and docs from here.
Exceptions, asked for by the owner: new screens on 2026-12-23 (D84), a simpler app on 2026-12-27 (D101).

## Current
Prompt 9G done (2026-12-22): every finding of the 2026-12-18 morning check is fixed or decided (DECISIONS D63-D74, pending the owner), and the Groq checks from 8B are run. The building work is finished. Then the Principal Engineering Review Panel (2026-12-22): docs/review/PANEL-REVIEW.md, 9 small fixes, D75-D78. Next: the owner's hand check (docs/HUMAN-CHECKS.md), the decisions table, then hosting and the deploy (Prompt 10).

## The public demo on free hosting (2027-01-02, D112)
- [x] The repository is public; the release branch is merged into main
- [x] One small container for Render, with Neon, Upstash and Cloudflare Workers AI; 221 MB at most under a 512 MB limit
- [x] Tried locally in production mode: first start, a restart with an empty disk, a verified answer, a Groq answer with sources, limits per visitor
- [x] Owner: the accounts and the secrets in Render (docs/RUNBOOK.md, "Free hosting")
- [x] Live at https://askdesk-demo.onrender.com: an answer with sources, the source window, a question without an answer, a document page
- [x] The home page of the demo server offers the demo (it showed a login that no visitor can use)
- [x] The real Cloudflare, Neon and Upstash services work together
- [x] 30 demo starts an hour per address, 50 AI calls a day; the limit message says how long the wait is (D113)

## Clear folders and guides (2026-12-29, D110)
- [x] Frontend, backend, database, evaluation and infrastructure are separate folders; the RAG pipeline is one package in the backend
- [x] New guides: codebase, frontend, backend, RAG pipeline, database, evaluation, local setup, troubleshooting; new README; VS Code tasks
- [x] Tests after the move: API 2,956 passed, 0 failed, 40 skipped, the same as before; web 204 passed; type check and build clean
- [x] The dev stack starts in the new layout; the database was not changed
- [ ] Playwright and the production images were not run on the new layout
- [ ] `notebooks/askdesk_pipeline.ipynb`: three cells import modules that were removed with D100
- [ ] Open from the unfinished D109: answers about FF can leave out the weightage rule or mix the reasons of two grades
- [ ] Owner: approve D110

## The right evidence for each question (2026-12-28, D108)
- [x] The foreign line in an answer came from our own list code, not from the chat history; the same mistake had pushed an exception out of the context
- [x] "Also explain ..." is searched; the table of contents takes no place among the sources
- [x] Exceptions stand beside their rule; a failed sentence is replaced by a quote of the source; a requested table is a table
- [x] Live with Groq, all three questions: the project table, the grade rules, the credit limits with their exceptions. The page of one grade rule was corrected after its live run and checked again on the same text without Groq
- [x] Tests: API 2,956 passed, 0 failed, 40 skipped; web 202 passed, 2 skipped. Playwright not run
- [ ] Owner: approve D108

## General accuracy (2026-12-28, D107)
- [x] Words cut at a line end are whole again; codes such as grades must stand in the cited source; a left-out "However, ..." is quoted
- [x] Fixed: calendar pages came into answers about the rulebook (an empty audience counted as a branch)
- [x] The answer says what was not read, and for "every mention of X" which pages it does not cover
- [x] The published rulebook was read again: 585 -> 282 pieces, 114 kept their id; the old pieces are in `private/backups`
- [x] Eight real questions with Groq: grades, categories, attendance, a project table, every mention of a word, a question without an answer, tentative entries, days between two dates
- [x] 100 earlier questions: no document that an answer had cited was left out
- [x] Tests: API 2,939 passed, 0 failed, 40 skipped. The web app did not change; its tests and Playwright were not run
- [ ] The 20-question calendar benchmark (17/20) was not run again after D106 and D107
- [ ] Owner: approve D107

## PDFs of any layout (2026-12-28, D106)
- [x] Highlighted text, turned pages, turned scans and wrong letter tables are read; a rule keeps its exception over a page break
- [x] Staff see which pages could not be read, and why ("Reading check" on the document page)
- [x] The calendar gives exactly the same pieces as before; the 52-page rulebook 282 instead of 533
- [x] The three questions about the rulebook: answered on the new text in a trial that changed no stored data (real Groq). The last trial of the final code had no Groq answer: the daily limit was reached
- [x] 60 earlier questions: no calendar question lost a passage that its answer had cited
- [x] Tests: API 2,912 passed, 0 failed, 40 skipped; web 200 passed, 2 skipped. Playwright not run
- [x] The published rulebook was read again with the new code (D107)
- [ ] The 20-question calendar benchmark (17/20) was not run again after D106
- [ ] Owner: approve D106

## Faster reading of PDFs with coloured text boxes (2026-12-28, D105)
- [x] Paragraphs in coloured boxes are no longer read as tables: 37% less text to embed for the owner's 52-page rulebook
- [x] The amended calendar gives exactly the same pieces as before
- [x] Tests: API 2,875 passed, 0 failed, 40 skipped
- [ ] Owner: a draft uploaded before this change is read again when its title or date is changed and saved
- [ ] Owner: approve D105

## No right line is lost at the end (2026-12-27, D104)
- [x] "Every entry marked tentative": 4 events and all 21 rows of the labelled table, with date and page (real Groq)
- [x] Events of a department from August to December: 5 of 5, no event that starts in January (real Groq)
- [x] Comparison of two semesters: all five dates of each, with both result dates (real Groq)
- [x] Tests: API 2,871 passed, 0 failed, 40 skipped. Web tests not run (no web file changed)
- [ ] Owner: approve D104

## Python does the exact work on tables (2026-12-27, D103)
- [x] Rows are chosen by exact days, months, group, quoted word or printed label ("(Tentative)"), also over many pages and in the title of a table
- [x] A list is compared with the table: forgotten rows are added, or the answer says that it is not complete
- [x] "Which dates or weekdays are wrong?" and "how many days from ... to ...?" are answered without the AI; totals are checked too
- [x] Source check: page numbers, a department above a list, a calculation below its dates
- [x] Tests: API 2,865 passed, 0 failed, 40 skipped. Web tests and Playwright not run (no web file changed)
- [x] Offline, other PDFs: the same facts reach the AI as before (12 of 13, 17 of 18, 23 of 24)
- [ ] Not measured with Groq yet: the owner's 10 questions were replayed with written replies, not with the real AI
- [ ] Owner: approve D103

## The weak joints of the pipeline (2026-12-27, D102)
- [x] A complete question in a chat costs one AI call, not two
- [x] Rows that the question names (a department, a quoted word) are picked by Python, in any PDF; best matches before month rows; month ranges
- [x] Source check: adds a missing source only for a named row; refuses a department or semester of another row; keeps a conclusion that says nothing new
- [x] Prompt answer-v10; waits up to 60 seconds for Groq's limit per minute, and the wait is no failed try
- [x] The API can no longer run old code unnoticed: checked by changing a file and by stopping the file watcher
- [x] Offline, no AI: the needed facts reach the AI for 17 of 18 calendar questions (before: 16); two sets about other PDFs unchanged, 35 of 37. This is not answer accuracy
- [x] Tests: API 2,835 passed, 0 failed, 40 skipped; web 199 passed, 2 skipped. Playwright not run (no screen changed)
- [ ] Not measured with Groq yet: no accuracy number for this version
- [ ] Known: the spelling fixer turns a right word that no document has into a similar one ("section" to "selection") for a part of the search; the words of the student are always searched too
- [ ] Owner: approve D102

## One small app (2026-12-27, D101)
- [x] Screens: login at `/`; the menu is Ask, Past chats, Documents, Account and Log out for everybody. 13 screens removed; their APIs, tables and tests stay
- [x] Chat: a question is saved at once and shown in Past chats without its answer; "Try again" stores it once; Stop; the page no longer jumps while an answer is written
- [x] AI errors say the reason (daily limit, limit per minute, timeout, not reachable, other) and a time only when Groq named one
- [x] A crashed page shows "Reload"; page titles; staff pages load only for staff; Privacy page checked line by line against the code
- [x] Found by the browser tests and fixed: "Check an answer" crashed on the real reply of the API; a stop during the search was saved as a crash
- [x] Search: rows with equal scores now follow the order in the document (before: a random id, so the same PDF uploaded again could give other rows)
- [x] Tests: API 2,796 passed, 0 failed, 39 skipped; web 199 passed, 2 skipped; Playwright on phone and PC in Chromium and on the phone in WebKit: every test passed at least once on the final screens (the failed ones after their fix, not one single full run). WebKit on PC: 6 tests only
- [ ] Two open questions to a coordinator are still in the database; no screen shows them now
- [ ] Roles and a 2FA reset can only be changed through the API
- [ ] Owner: approve D101

## One question, one AI call (2026-12-27, D100)
- [x] About 20 rule modules and the second engine removed; one Groq model (`openai/gpt-oss-20b`), prompt answer-v9, Python for calculations and checks
- [x] First try, counted by script: Groq 29 of 35 (83%) on two sets of new questions; all 4 questions without an answer in the PDFs were refused. The same sets with the local model: 15 of 35
- [x] Found there and fixed after: a kept sentence could lose its source number
- [ ] A third set (27 questions, not used yet) has run only with the local model: 19 of 27. Groq is open (daily limit). The old code was never measured on Groq, so there is no before/after number
- [ ] Owner: approve D100

## Weak answers from other documents (2026-12-26, D99)
- [x] 90 new questions about some 30 PDFs, written before they were asked, local AI. First try: set 1 (44): 30 right by script, 29 read by hand. Set 2 (46): 37 by script; at least 2 of these were wrong when read by hand
- [x] After the fixes: set 1 43 of 44, set 2 46 of 46, put together from several runs while fixing. Both sets are used up now and prove nothing about new questions
- [x] Older questions on the final code: 22 of 22, scanned policy 30 of 30, held-back set 14 of 15 (the 16th was cut off by a time limit)
- [x] Calendar, four sets: code answers 155 of 182, all right; of the 27 left to the AI 26 are right
- [x] Found on the way and fixed: three of the new checks first made older answers worse (a right answer with a wrong source number was refused; a table of another subject was used; a second AI call went round the check of lists)
- [x] Asked on the live workspace through the real app code and undone after: 7 questions. The 2 from the D98 report were right; of 5 new ones none was fully right at first (2 wrong, 3 with the date but not the point of the question). Three were fixed: the last one of a series, "in the same week", an office and its days
- [x] Tests: API 3807 passed, 0 failed, 39 skipped (Docker, four parts, two at a time)
- [ ] Open from these: "In which month do freshers get their orientation?" names another event ("Fresh ers" is still stored in the live calendar until it is reprocessed; not tested after that), and "Is Alumni Day on a public holiday?" gives only the date
- [ ] Known misses: "How much is the re-evaluation fee?" shows the application dates and says that the fee was not found; "When is the even semester registration complete?"; "Who won ...?" shows the date of the event too; the closing day of the 12 week MOOC course is shown under the "4 weeks" heading of a merged table cell
- [ ] Reprocess of the calendar in the live app, and asking in the browser, are open: the browser extension was not connected
- [ ] Playwright, web tests and Groq were not run (no web file changed)
- [ ] Owner: approve D99

## Twelve weaknesses of the calendar answers (2026-12-26, D98)
- [x] Three new question sets about the real calendar, each written before it was asked, local AI. First try, read by hand: 29 of 44, then 34 of 44, then 31 of 36 (graded by script: 31, 36, 32). The rules were fixed after each set
- [x] All 124 on the final code: 123 right. The other one ("Who won ...?") says that nothing was found about it, but shows the date of the event too
- [x] Two expected answers of the second set were wrong and were corrected by hand after reading the PDF: no event runs from January into February, and only the first day of the summer break is printed
- [x] Without any AI, code answers 155 of the 182 calendar questions, all right (gather() only, on the PDF); 27 go to the AI
- [x] Nothing older got worse: calendar set 58 of 58, scanned policy 30 of 30, older questions 22 of 22 and 15 of 16
- [x] Letter fix compared on 23 PDFs: 23 broken words repaired, no other text changed
- [x] Tests: API 3772 passed, 0 failed, 39 skipped (Docker, four parts, two at a time)
- [ ] All three sets are used up now: only new questions can measure it again
- [ ] Known miss: "When is the even semester registration complete?"
- [ ] PDFs already in AskDesk need "Reprocess" for the letter fix. The live workspace was not touched
- [ ] Playwright, web tests and Groq were not run (no web file changed)
- [ ] Owner: approve D98

## Scanned tables and numbered rules (2026-12-26, D97)
- [x] 30 questions on a 42-page scanned policy, local AI: 19 right before, 30 of 30 after (asked in full several times while fixing; one question failed once in between)
- [x] 45 new questions on the same policy, first try: 34 right (12, 12 and 10 of 15). After fixes made with them in view: 15, 15 and 12 of 15. They are no longer unseen
- [x] Calendar set (58 questions): all 58 right in three full runs. Search is unchanged
- [x] Older questions on 27 PDFs: 22 of 22 and 15 of 16
- [x] Tests: API 3729 passed, 0 failed, 39 skipped (Docker, four parts one after the other)
- [ ] Known misses: "Can I run a business in the hostel?" (not found, the rule is there), "penalty for tearing library books" (says misconduct, not the penalty), "medicines prescribed by a doctor" (sometimes not found)
- [x] The 30 questions and the calendar set were asked once more on the final code: 30 of 30 and 58 of 58. The 45 newer and the older questions were not repeated after the last small change
- [ ] **Scanned documents already in AskDesk must be reprocessed** to get the better reading. The live workspace was not touched
- [ ] Playwright, web tests and Groq were not run (no web file changed)
- [ ] Owner: approve D97

## Exact days, whole lists (2026-12-26, D96)
- [x] New fixed question set about the real calendar (58 rows in private/eval, answers worked out by a separate script): 31 of 58 right before, 56 of 58 after, local AI. The two others were fixed and asked again: right. The 58 were not all repeated after that last fix
- [x] Without any AI, code answers 53 of the 58, all right; 5 go to the AI
- [x] Search before the change: every needed page was found (recall 1.0), so the search was not changed
- [x] Tests: API 3660 passed, 0 failed, 39 skipped (Docker, four parts one after the other; two at once used up the memory)
- [ ] The rules were made with these 58 questions in view: new questions will score lower
- [ ] Playwright, web tests and Groq were not run (no web file changed)
- [ ] Owner: approve D96

## Conditions, parts, periods and clock times (2026-12-25, D95)
- [x] The owner's list R01 to R15 on the real calendar, local AI: 8 of 16 questions right before, 16 of 16 now. 16 more in other words: 11 at first, 16 after fixes (so they are no longer unseen)
- [x] Older questions on 27 PDFs: 22 of 22 (21 before), 15 of 16 (14), 48 of 53 (46). After that one regression was fixed (Convocation 2028) and asked again
- [x] Tests: API 3586 passed, 0 failed, 39 skipped (Docker); web 250 passed, 2 skipped (one worker: with more the laptop is too slow and tests time out)
- [ ] Still open: exam session timings in January 2027 ("could not check"); a question that needs the AI takes 30 to 100 seconds on the laptop
- [ ] Playwright and Groq were not run
- [ ] Owner: approve D95; try new PDFs and new questions

## One day, and the rule itself (2026-12-25, D94)
- [x] Local AI, same questions as D93: 22 questions on 2 PDFs 21 right (19 before), 16 control questions 14 (12), 52 older questions 45 (39). The control questions were used to find errors this time, so they are no longer untouched
- [x] After these runs five more fixes; only the questions they touch were asked again, all right: OD travel, CGPA 7.5, cyclone holidays, the sum of 25%, the seed grant name
- [x] Tests: full suite API 3516 passed, 0 failed, 39 skipped (Docker). After one last small fix only the 7 test files around it ran again: 300 passed. The 5 old failures are fixed
- [ ] Still wrong or unclear: exam session timings in January 2027 (now "could not check"), "when do the exams start?" and "when is the registration complete?" (one of two possible readings)
- [ ] Playwright was not run
- [ ] New control questions are needed for the next measurement
- [ ] Owner: approve D93 and D94; push

## A short question for a small AI (2026-12-25, D93)
- [x] 22 questions about 2 college PDFs (attendance, on-duty), local AI: 19 right, 8 before. Prompt and rules were tuned on these
- [x] 16 control questions about 3 other PDFs: 12 right, 10 before. Afterwards one more rule ("does not mention" is no answer) and only 3 of them asked again: the trip abroad is right now
- [x] 52 older questions: 39 right, 30 before (automatic grade; "is 25th a holiday?" and "Monday ko chutti hai?" pass it with a poor answer)
- [x] Tests: API 3473 passed, 5 failed, 39 skipped (Docker). Four are the old ones below. The fifth, test_email_sending, depends on the order of the files; it fails in the same order without this change
- [ ] Still "not found": how many leaves, exam during an open appeal, 15% + 10% OD, 65% and appeal, CGPA 7.5 and seed grant
- [ ] The check refuses the CGPA the student wrote (7.5): right answer hidden
- [ ] New wrong answer in the control: in whose name the seed grant is released
- [ ] Owner: approve D93; push

## Table rows that answered another question (2026-12-25, D92)
- [x] Test of the search and answers alone on 27 college PDFs, 53 old pilot questions, local AI (qwen2.5:3b): reading 26/26, search 44/46, right answers 25/46, "not found" 4/7
- [x] The 5 wrong answers written by code are gone or corrected: 2 are right now, 1 says that it covers the even semester only, 2 go to the AI, which still fails on them
- [x] The same 53 questions after the fix: 31 right (29 before). One false "another date" (Republic Day) seen there was fixed afterwards; 7 date questions were asked again, not all 53
- [x] Tests: API 3425 passed, 4 failed, 39 skipped (Docker). The 4 fail on the code before this change too
- [ ] Those 4: test_ask_limits (2, AI calls of a follow-up) and test_demo_journeys (2)
- [ ] Still wrong, written by the AI: next holiday, "is 25th a holiday?", exams on 15 January 2027, Convocation 2028
- [ ] Right answers hidden by the citation check: not looked at yet
- [ ] Owner: approve D92; commit

## The AI engine (2026-12-24, D90)
- [x] `ANSWER_ENGINE=ai`: an AI plans, reads, writes and verifies; code checks quotes, sums, permissions and limits (services/ai_rag). No rule of plan.py, request.py or evidence.py reads the question on this way (tested: they are not called)
- [x] OpenAI and Claude as providers, off until `ALLOW_PAID_LLM=true`
- [x] `python -m app.evals.engine_benchmark` runs both engines on the same questions: accuracy, coverage, unsupported answers, calls, time, cost. 19 questions with other wordings in private/eval/engine_questions.jsonl
- [x] Tests: API 3367 passed, 0 failed, 1 skipped (Linux, not the project's Docker image); 89 are new, with a scripted AI
- [x] First runs with real models (Groq, 24 Dec 2026), cut short by the free daily limits. classic, gpt-oss-20b, 19 questions: 14 right; it misses freely worded ones. ai engine: 1 of 2 right with gpt-oss-20b, 1 of 5 with gpt-oss-120b, about 10,000 tokens and 20 to 120 s a question (classic: 0 to 11,000 tokens, 1 to 27 s)
- [x] Fixed after them, tested offline only: right claims deleted by a word check, a printed total called a sum, the neighbour piece not read, waiting for the limit per minute, a false "nothing found" note
- [ ] NOT PROVED BETTER yet: run the benchmark again when the free limits are back. The default stays `classic`
- [ ] The staff page "Check an answer" gets the plan and the evidence in its data (`ai`), but does not show them yet
- [ ] Owner: run the benchmark; then decide the default (D90)

## The evaluation of 8 questions (2026-12-24, D89)
- [x] False exam date: "It was first set for 12 November" was copied from the example in our prompt (answer_v8.txt) and accepted because the working-day table has a 12 in November. A date now needs a record about the same thing (services/claims.py)
- [x] Both semesters' working days with sums, printed totals and the difference; the assessment marks deadline; the Student Affairs events in every wording tried
- [x] "Scan the academic calendar for anomalies" went to the AI since D88 (our own regression); code answers it again
- [x] The evaluation says the PDF prints 29.04.2026 and 04.01.2026. Its text and its page image print 29.04.2027, Thursday, and 04.01.2027, Monday; both are right, so they are not flagged. Misprints like these are tested on invented calendars
- [x] 189 saved replies of real AI models checked again: the new check removes nothing from them (it was tuned on them, so new wordings can still surprise)
- [x] Tests: API 3278 passed, 0 failed, 1 skipped (Linux, not the project's Docker image). Web code is unchanged since D88. Playwright was not run
- [ ] The example in the prompt is unchanged: a new prompt version (v9) needs a run with real models first
- [ ] Not checked with a real Groq or Ollama model after this change
- [ ] Owner: approve D89; check the 8 questions in the app; commit; push

## Facts, form and judgement (2026-12-24, D88)
- [x] The live failure ("... starting dates, ending dates, and weekdays for all four periods") is fixed at its cause: words about how to answer are no longer looked up as facts (services/request.py)
- [x] Table facts need no AI: they are answered with every provider down and with the daily AI limit used up; a half that was found is shown with the missing part named and "Ask a coordinator"
- [x] A date that looks wrong is flagged beside its own record; a question about records is never answered with a report about the whole document
- [x] The AI gets each chosen row with its table title (its semester); an answer line with the dates of another row is removed, also when there is no plan; code checks its own answer (`proved`)
- [x] "Check an answer" also shows the wishes about the form, the final route and which AI models did not answer and why
- [x] The brief for this work says the calendar prints 29.04.2026 for CLA-2 (even). It prints 29.04.2027, Thursday, which is right. The warning is tested on an invented misprint
- [x] Tests: API 3229 passed, 1 skipped, run on the files in this folder (Linux, not the project's Docker image); web 250 passed on the project's Node 24. Playwright was not run
- [ ] Not checked with a real Groq or Ollama model
- [ ] Owner: approve D88; restart api and worker; commit; push

## Lost facts in questions with several parts (2026-12-24, D87)
- [x] Reproduced on the real amended calendar with the owner's question (feedback window and examination registration, both semesters, "Give the exact starting and ending dates"): the reader, the pieces and the rows were right; the answer had 1 of 4 date ranges
- [x] Causes: the planner read "starting" and "ending dates" as two more facts and gave up; a cell named word for word in the question replaced the planner's rows, so the feedback rows were not pointed out to the AI (they were in its text, inside long lists); nothing compared the AI's answer with the facts code had found
- [x] Fixed: the question is answered from the rows without AI; when an AI is needed, found facts are always given to it and never lost; dates of a neighbouring row are removed; weekdays in ranges come from the calendar; an open part makes the answer PARTIAL
- [x] "Check an answer" also shows who answered and why, and every AI reply with its sources
- [x] Tests: 74 new (63 of them fail on the old code, 40 are random unseen PDFs). API 3172 passed, 1 skipped (Linux, not the project's Docker image). Web 247 passed, 1 failed (Insights BOM test; it fails without this change too on that machine). Playwright was not run
- [x] Owner's 45 calendar questions: 32 of 34 right, 0 wrong, same as before. 138 questions on 30 unseen PDFs of other kinds: code answered none, so none wrong
- [ ] Not checked with a real Groq or Ollama model: the AI was scripted in these tests
- [ ] Owner: approve D87; commit; push

## Forensic audit of PDF answers (2026-12-24, D85 + D86)
- [x] Root causes traced on a real calendar, not guessed: column names lost on continuation pages (D85) and in two-row headers (D86); one busy minute at Groq sent questions to the small local AI; no check of dates over a whole document; wrong reasons for "not found"
- [x] Questions a table can answer are now answered from its rows by code, without AI: one date or several, CLA-1 to CLA-3, all meetings of a series, everything between two milestones, day counts, totals and differences, wrong dates. Anything that does not fit exactly goes to the AI
- [x] "Check an answer" shows the status (COMPLETE, PARTIAL, CONFLICT, NOT_AVAILABLE), a trace ID and the facts that were looked up; `python -m app.trace_document` shows how a PDF was read
- [x] Before code answers, every document the reader may see is searched for another date of the same thing; both dates are then shown with the names of the documents (status CONFLICT)
- [x] Tests: the 3,039 API tests of the morning in parts (Windows, and Docker for scanned pages), then every test file near answering again on the final code: 931 passed, 1 skipped (23 of them in Docker); repo checks 39 passed; web 245 passed, 2 skipped. Playwright was not run
- [x] 45 student questions on the calendar, without any AI: 32 of 34 answered right, 0 wrong, 2 left to the AI; 11 of 11 questions that are not in the document were not answered. 129 more trick questions found 2 wrong answers, both fixed. A look at the demo screen found 4 more faults (old and new date not named, letterhead read as an event, false weekday warning, a conflict with another year), all fixed
- [x] Live app after the reload of the calendar (same ID, 341 pieces, 211 dates): the owner's tests A to F complete and right in about 1 second each, without AI; G correctly "not found". These ran as a separate program on the real database, not through the login screen
- [x] Not the model, not Top-K: no model, prompt or search number was changed
- [x] Owner's request: 31 old documents deleted, only the amended calendar stays (backup in private/backups)
- [ ] Owner: approve D85 and D86; push
- [ ] Code answers help with tables of dates and totals. Contracts, papers and free text still need the AI, and the small local AI is weak on hard questions

## Final engineering prompt (2026-12-23, D83 + D84)
- [x] Answers: every asked part has its own line or is named as missing ("Partial answer"); left-out table rows and second dates are added by code; sums always shown; mid-term dates never given as the regular exam; amended calendar before the old one
- [x] Screens: library, past chats, staff overview, activity log, start page with last chats and documents, document search and categories, "Changes a part of", common questions and most used documents, "Try again"
- [x] docs/ARCHITECTURE.md with every API endpoint
- [x] Search on all question sets (no fact lost): owner's 11 questions 0.917 of the facts reach the AI (0.887 before), deep set 0.984 (same), pilot 1.0 (same), demo 0.982 (same)
- [x] Tests on the final code: API 2803 passed, 39 skipped (repo-file tests run on the host: 39 passed); web 245 passed, 2 skipped; full Playwright matrix (phone and PC, Chromium and WebKit): 173 passed, 6 skipped, 5 failed. The 5: one was the laptop out of memory, four were the student test's old expectation about source 1; test fixed, both tests then pass on all four sizes
- [x] Owner's 11 hard questions with real free Groq models: 7 right (result-date conflict, one office's events, sums, no subject-wise timetable, meetings, department events ...), some of them on the day's code before the last fixes
- [ ] NOT verified with a Groq model after the last fixes (daily limits used up): own-01 (odd/even comparison; gpt-oss-120b right, gpt-oss-20b took the mid-term dates, fixed since), own-06 (even-semester timeline), own-09 (all assessment deadlines), own-10, own-11
- [ ] The small local model (qwen2.5:3b, used when Groq's day is over) answers none of these 5 completely: it gives a part, and mostly names what is missing. Not good enough for hard questions
- [ ] Owner: approve D83 and D84; Reprocess the published documents (tables over several pages keep their column names only after that); push

## No daily question limit (2026-12-23, owner's request, D82)
- [x] 15 questions a day removed for logged-in accounts; the laptop goes on with the local AI when Groq's free answers are used up (2 of 2 real answers right, 13-45 s each)
- [ ] Owner: `docker compose up -d api worker` once, so the laptop's new server setting is loaded; set a daily number again before many students use the online server

## Any PDF (2026-12-23, owner's request "like ChatGPT or Claude", D81)
- [x] Reads columns, tables without lines, boxes, charts with numbers, scans and unreadable fonts in the right order; limits against hostile pages
- [x] The AI reads whole documents when they fit, reads on before "not found", and looks again for a part that is missing; sums are checked by code; answer-v8
- [x] Cut answers: shorter thinking by default, one more try, never half a sentence
- [x] Random PDFs (9 kinds, new facts and layouts per seed; `evals/README.md`): facts in the AI's sources 0.91-0.94 before, 0.974 now on tuned seeds 11-13 and on unseen seeds 21-22 (184 questions); the rest are sums, whose result is not printed in a document
- [x] Real AI answers on random PDFs: tuned seeds 38 of 38 (old code: 15 of 19 on seed 11); unseen seeds 23 of 24. The one miss (a lone digit in a chart) was then fixed and is right on a second run
- [x] Real college questions (deep set, 16 of 38 asked with gpt-oss-120b before Groq's daily limit): 14 right. Search on all older sets: no fact lost
- [x] Tests (2026-12-23): API 2677 passed, 39 skipped (repo-file tests run on the host: 39 passed); after one last fix the 590 tests it touches were run again; web 229 passed, 2 skipped; Playwright quality + csp: 28 passed, 4 failed on a loose text match in "check an answer" (17 sources now), test fixed, the 4 pass (the full matrix was not run)
- [ ] Not verified: deep-03 (compare both semesters) with the final settings. Its missing date now reaches the AI, but all three Groq daily limits were used up. deep-07 stays wrong (a second date in another document)
- [ ] Answers with the final settings (short thinking, bigger source space) were checked on 6 random-PDF questions only: repeat the answer runs when the limit is back
- [ ] Owner: approve D81; add GROQ_MODELS to `.env`; Reprocess the published documents to give them the new reading; push

## RAG repair (2026-12-22, owner's failed questions, D80)
- [x] Root causes found by tracing real questions: our own check deleted right answers; table rows did not know their semester; other years' calendars crowded the sources
- [x] Fixed: day counts, lists line by line, table titles, named documents first, question parts, answer-v7, honest "not found" reasons
- [x] Staff page "Check an answer" (Insights): every step behind one answer; off in production by default
- [x] 38 real questions, same Groq models: 21 → 35 correct, wrong "not found" 10 → 1 of 33, completeness 0.565 → 0.941 (private report; tuned on these questions)
- [x] Tests: API 2610 passed, 39 skipped (repo-file tests run on the host: 39 passed); web 229 passed, 2 skipped; Playwright quality + csp specs 32 passed on phone and PC, Chromium and WebKit (the full matrix was not run)
- [x] Reprocessed all 28 published pilot documents (2026-12-22, owner's yes): 28 swapped, 0 failed, no word lost; live search: facts in the sources 0.855 → 0.978 on the 38 questions, older sets the same or better except MRR 0.804 → 0.768 on the 22-row test set (the right page still reaches the AI in every row)
- [ ] Owner: approve D80; decide about the old AY 2026-27 calendar that is published beside the amended one
- [ ] 5 older pilot test rows with answer-v7 (pilot-079, 085, 099, 216, 220): stopped at Groq's daily limit

## Real emails through Brevo (2026-12-22, owner's request)
- [x] EMAIL_PROVIDER=brevo (D79), as in QueueGate; Mailpit stays the default; tests can't send real mail
- [x] Owner copied the settings; one real reset mail arrived (2026-12-22). On the laptop its link opens only there
- [x] API suite: 2502 passed, 39 skipped (repo-file tests run on the host: 39 passed)

## Panel review (2026-12-22): Principal Engineering Review Panel
- [x] Eight-role review with findings tables: docs/review/PANEL-REVIEW.md (scorecard 7.4/10)
- [x] Fixed (each new test failed on the old code): P-FE1 no refresh without a session, P-FE2 a user switch in another tab drops the old chat, P-FE3 SourceViewer hook order, P-FE4 focus in the escalation "sent" dialog, P-BE1 members can't hide questions from Insights, P-BE2 damaged DOCX / NUL file names are no longer 500s, P-QA1 the deploy-script bash check can fail again, P-OPS1 production log rotation, P-OPS2 RUNBOOK/MAINTENANCE commands (D78)
- [ ] Owner: D75 (demo AI budget per visitor), D76 (/ask transaction across LLM calls), D77 (FK indexes migration); backups and monitoring before real users (OPS-1, OPS-7)

## Prompt 9G (2026-12-22): fixes from the morning check
- [x] HIGH: G-E1 branch ranking (D67), G-E2 Hinglish/close-call refusals offer a coordinator (D68), G-AN2 a page closed mid-answer still saves its row, G-E5 the synthetic mark survives on 3+ page PDFs
- [x] Weak tests replaced, each seen failing on the old code: AN3, AN4, AN7, AN8, AC2, AC3, AC6, Q3, QA3, SE7, ST1, TR2, WE6, WE8, WE9, WE11 (WE11 was not really fixed in 9C2; fixed now); TR7 finished (messages.origin, migration 0017); Q5 gap (backup-code hashing off the event loop)
- [x] Polish: sources numbered from 1 in citation order, no gap before the full stop, student titles without the leading date
- [x] Paperwork: README numbers each from a linked file (test), the pilot college's name in no tracked file (test), design check final "0 FAIL, 0 WARN, 2 WAIVED" (D66), docs/design/UNSLOP-AUDIT.md, docs/reprocess-dry-run.md, Python pinned by digest, D63-D70
- [x] Local quality check (qwen2.5:3b, answer-v4, 69 demo dev rows): 41 → 38 correct; the 3 worse rows are wrong on the old code too (2 of 2 re-runs): variation, not a regression (D70)
- [x] Groq part (gpt-oss-20b only; never Gemini): pilot test answer-v4 **90.9% correct, 78.9% right page, 22 rows** (resumed, done); answer-v5 72.7% / 68.4% → v4 stays (D74). Demo rows 049, 091, 092, 116-126: 8/14 before the fix; **row 117 now says 10** ("30 attend karne honge, isliye 10 miss kar sakta hai") after the number-check fix (D71); dev-118 (leaves) "not found", dev-121/122/124 ask to clarify, dev-123 "not found" (Hinglish rows added in 9G for the refusal fix: none is refused any more)
- [x] Groq chat checks through the real /ask (pilot, temporary member, rolled back, provider = groq): "When does the next semester start?" → 25 January 2027 ✔; "min CGPA for seed grant?" (the owner's 8B wording) → 8.00, or 7.00 with a Scopus paper, no UG/PG ✔; "What is the seed grant?" → explains the scheme but leaves out who can apply (Scopus option), although that rule was the 3rd search hit; "When is Diwali holiday?" → **20 October 2025 (last year's calendar) ✘**, see D73
- [x] Also fixed: 【S1】 markers (D72); the staff upload e2e test raced the first render of the phone menu
- [x] Tests (local, real output in the 9G report): API 2481 passed, 37 skipped; web 223 passed + 2 skipped; Playwright full matrix 158 passed + 6 skipped over three local runs (the laptop's Docker ran out of memory in the first run: 129 passed, 29 failed with ENOMEM/timeouts; all 29 passed on re-run). CI green after the single push: run 50910208223 (commit bc4290c: API, web, full Playwright matrix) and the security workflow 50910208120


## Prompt 10 preparation (2026-12-18, host-independent)
- [x] Visitor IP through the trusted proxy (TRUSTED_PROXY_IPS, required in production): AC-142
- [x] Production images: non-root, Debian/Alpine security updates, API without pip or dev packages; web = static build + Caddy
- [x] docker-compose.prod.yml (only Caddy open; Redis AOF; Ollama for embeddings only), Caddyfile (headers, CSP report-only, body limits, caching)
- [x] infra/deploy: deploy.sh (tag, build, migrate, health, automatic rollback), rollback.sh, first-run.sh, env.production.example; docs/RUNBOOK.md
- [x] Found and fixed: `packaging` missing in production (worker crashed), Gmail placeholders not refused
- [ ] Owner: host, DuckDNS, secrets in the server .env, first deploy, Turnstile (needs a Cloudflare account)

## Release candidate (2026-12-17, after Prompt 9F)
- Tests: API 2417 passed before the last fixes, 2437 in CI (local, Docker; the 21 local skips need the repo root and run in CI, where skips are refused); web 212 passed + 2 skipped (CI-only); Playwright in CI on phone 375x812 and desktop 1280x800, Chromium and WebKit, including 7 human-like journeys (`e2e/journeys.spec.ts`).
- CI green (run 50122320592, commit 9d44c8b): API 2437 passed, 1 skipped (the private pilot set); web unit + build; Playwright 158 passed, 0 flaky, 6 skipped (API-level checks run once, in chromium-desktop); security workflow green on every push. Hand-started CI run 50132689835 (commit 82a762b): the fresh-clone job follows the README from scratch and gets the demo's verified answer, plus API, web and Playwright green. Security run 50135825171: all scans green, incl. the weekly image scan (first run found base-image CVEs: fixed, D61).
- Acceptance: docs/ACCEPTANCE.md, 152 rows, every row names a real test (checked by script): 141 pass, 11 wait for the owner (8 deployment rows for Prompt 10, 3 real-phone checks).
- Quality, local Ollama qwen2.5:3b (no Groq): demo set 109 rows: correct 59.6%, right page 59.1%; unanswerable 8/8 and canaries 4/4 (nothing leaked). Search alone: hit@5 100% (88 scored), MRR 0.954; pilot search hit@5 92.3%, MRR 0.784. Last Groq number (private pilot, gpt-oss-20b, answer-v4): 89.5% correct on 19 test rows.
- Known limits: the small local model copies the prompt's worked example and often says NOT_FOUND with the right source (the number guard turns invented numbers into "not found"); the number guard can't see "attend 30" turned into "miss 30" (dev row 117, for the owner's Groq run) (fixed in 9G: D71); real-phone checks and deployment wait for Prompt 10.
- Longevity: demo date fixed (17 Dec 2026), images pinned by digest, Dependabot weekly (no major versions), CI with browser tests weekly, a fresh-clone job, docs/MAINTENANCE.md.

## Prompt 9F
Prompt 9F (acceptance of every feature, fixes, longevity): done (2026-12-17). Decisions D59-D60 pending owner approval.
- [x] Part 1 docs/ACCEPTANCE.md (150 rows, real test names)
- [x] Part 2 seven journeys (recruiter, ECE student, Civil student, two staff, admin, attacker-ish) on 4 browser projects; `tests/test_demo_journeys.py` asks their questions against the real demo PDFs. Found and fixed: verified answers mid-chat (student's own words first), the fake model's rewrite, CI races (menu, answer wait, axe during fade-in), a 9E test PDF under 12 words, the escalation page's email confirmation
- [x] Part 3 local Ollama check of all demo rows + 5 new student questions (dev rows 116-120); fixed: comparison words ("difference between OD and ML") no longer block the keyword search
- [x] Part 4 time bombs (demo date, eval runner date), pins, Dependabot, weekly CI, fresh-clone job, every-provider-down test, MAINTENANCE.md
- [x] Part 5 full suites, CI and security workflow (see the REPORT)

## Prompt 9E
Prompt 9E (final features, demo showcase, numbers): done (2026-12-17). Decisions D52-D58 pending owner approval.
- [x] E1 One helpdesk for every branch: optional branch/year/level profile (two taps in the chat, Security page, guests), admin "College settings", "applies to" on documents, branch-first ranking without hiding, "Source 1 is for ECE students", a clarify question when rules differ by branch; pilot display name changed in the dev database only (slug `cse` kept); 3 demo eval rows (two profiles + no profile)
- [x] E2 Own-record questions (English + Hinglish) get a fixed reply with the coordinator button; other people's records are refused; no LLM call
- [x] E3 GROQ_MODELS fallback chain, each model with its own daily budget; daily limit or retired model = off for the day; backup badge per model
- [x] E4 8 fictional circulars (versions, corrigendum, ECE/ME circulars, attendance policy, scan), 8 Try-these verified answers (0 LLM calls), kind demo-cap message, demo banner, public staff tour (`npm run tour:shots`)
- [x] E5 Demo-only production: startup check, `--demo-only` seed, synthetic test documents can't be published in production (warning in dev)
- [x] E6 `first_token_ms` + `scripts/perf_report.py`; CI concurrency smoke (20 parallel asks with exact counting, parallel publish/unpublish)
- [x] E6b The new texts pass the not-AI gate (design-gate test covers src and the README)
- [x] E7 README (sourced numbers only), MIT licence, test that nothing from private/ is tracked
- [x] E8 This freeze; every pending decision in the table at the top of DECISIONS.md, newest first

## Prompt 9D
Prompt 9D (UI polish with Hallmark + Unslop): done (2026-12-17). Decisions D48-D51 pending owner approval; the owner chose look A on 2026-12-18 (D47).
- [x] 9C.1 Two directions: A "editorial notice board" (built) and B "modern minimal" (screenshots only), side by side in private/ui/compare.html (D47)
- [x] 9C.2 DESIGN.md + `@theme` tokens (Tailwind's own colours switched off: ink, seal, ok, warn, danger, verified), self-hosted IBM Plex Sans + Source Serif 4, lucide-react (D48)
- [x] 9C.0 Not-AI-generated gate: docs/design/NOT-AI-CHECKLIST.md (all points pass), `src/design-gate.test.ts` (banned words, no "!" or emoji, two radii, one shadow, five sizes, no Tailwind colours); serif "A" favicon instead of a chat bubble
- [x] 9C.3 Start page (the chat's own components show a real demo answer; "Source 1" opens the real sentence), login/sign-up/2FA, chat (serif answers, 68-character lines)
- [x] 9C.4 Staff screens: same components, card lists stack on phones, fields at 3:1, Indian dates everywhere, commas instead of dot-joined meta
- [x] 9C.4a Motion: dialogs fade and rise, supporting sentence flashes once, press scale, newest streamed chunk fades in, skeleton rows, check marks; nothing moves under reduced motion (Playwright)
- [x] 9C.4b ST2, ST6 (`GET /sources/{chunk_id}/page`), ST7, ST8, ST9, ST11 ("Source 1", "My questions to coordinators", one-tap department link, "Department code", "Search the documents instead"), ST14, WE4, WE5 (+ e2e), DO12, What's new (`GET /whats-new`) (D49)
- [x] 9C.5 Hallmark sloplint 14 FAIL → 0 FAIL, 0 WARN (9D's saved file still said 22 WARN; the final run in 9G, saved as private/ui/sloplint-final.txt, says exactly: "0 FAIL, 0 WARN, 2 WAIVED across 51 file(s) and 4 URL(s)"; waivers 39b and 26b, D66); Unslop audit of start, chat, login, documents: every sign fixed (evidence: docs/design/UNSLOP-AUDIT.md, 9G); axe in e2e (D50); Lighthouse mobile start page 92 / 100 / 96 / 91; before/after screenshots of 17 pages in private/ui/
- [x] Tests (local): web 196 passed + 2 skipped, typecheck clean; API touched files pass; ruff clean. Full Playwright runs in CI

## Prompt 9C2
Prompt 9C2 (deep-review fixes, round 2): done (2026-12-17), CI green (runs 50052562938 and 50052578381: API, web, E2E; security 50052562389). Decisions D43-D46, D51 pending owner approval. Added by the no-skip rule: DO9 job token, Redis AOF in dev, QA5 (3d2c1b7).
- [x] Security/deploy: AC1 2FA enable needs (and no longer grants) re-auth; AC2 login re-checks the password after its lock; QA2 ENV required; QA1 CI never cancels main + more E2E paths; QA9 production refusals; QA10 worker waits for a healthy api
- [x] Answers: AN1-AN11, ST1 (question counts + code-checked arithmetic), ST2 (one "Not in the documents" line), ST3; grounding eval on local Ollama: correct 50.0 → 54.5 with answer-v4; answer-v6 not adopted (D46)
- [x] Documents: DO1-DO8, DO10, DO11 (+ QA8 stuck-document sweep); dry run of what reprocessing would change: in the REPORT
- [x] Search: SE1-SE8, ST13 glossary terms, kal/25th/bare weekday, QA7 real concurrency test
- [x] Trust loop: TR1-TR6, TR8, TR10 (TR9 in 9C); TR7 was only partly fixed here (direct escalations) and finished in 9G (previews and re-asks no longer counted)
- [x] Accounts: AC3-AC8
- [x] Web: WE1-WE3, WE6-WE11; student: ST4, ST5, ST7, ST10; 12 student questions as eval rows (demo dev; pilot rows private)
- [x] Tests/CI: QA3, QA4, QA6; QA5 done later by the no-skip rule (3d2c1b7: the e2e 2FA limit and Retry-After waits)

## Prompt 9C
Prompt 9C (fixes from the whole-project review): done (2026-12-17), CI green. Decisions D37-D42 pending owner approval; human checks in the 9C REPORT.
- [x] 9C.0 Beat running in the dev worker; stale STATUS lines; empty folder/probe file deleted
- [x] Part P privacy: P1 questions masked before LLM/DB; P2 verified-answer questions masked; P3 audit keeps question length only (migration 0012); P4 draft preview skips unconfirmed personal data; P5 tracebacks/SQL errors masked; P6 Insights screen masked; P7 stale open escalations deleted; P8 privacy page matches the code; P9 email only to the taker; P10 orphan files deleted daily
- [x] Part Q quota and abuse: Q1-Q3 caps 35/15/80/10 + every LLM call counted atomically + Gemini first for the demo; Q4 email limits; Q5 per-IP login limit + Argon2 off the loop; Q6 password chosen on the verify page (+ ST12 domain hint, Spam/24 h, Resend); Q7 DOCX 30 MB + crash-loop guard; Q8 lockout per email+IP; Q9 password change ends reset links and pending 2FA; Q10 production refusals; Q11 IPv6 /64
- [x] Part C student correctness: C1 relative-date questions never get/become verified answers (+4 bge-m3 pairs, 0 wrong); C2 publishing a close document flags verified answers (0.55, measured) + "Verified on"; C3/C4 whole-date grounding (Ollama before/after: correct 50.0 = 50.0, 3 unsupported claims removed, D42); C5 rewrite-v2 keeps "tomorrow" + "Answering: ..."; C6 NOT_FOUND only as the token; C7 backup-AI hint; C8 "Not my question" history; C9 reply emails retried hourly + unread badge (+ TR9)
- [x] Tests (local, 2026-12-17): API 2155 passed + 11 skipped (Docker; the 11 need the repo root and run in CI), ruff clean; web 158 unit passed + 2 skipped, typecheck clean
- [x] CI green (run 50043207229, commit c73f508: API, web, E2E Playwright on Chromium + WebKit at phone + desktop); security workflow green. The first 9C push failed 2 e2e specs (a race in the new sign-up test, and the menu link name with the new unread badge): fixed in 773cf2f

## Prompt 9B
Prompt 9B (security and privacy, SPEC I1-I4): built and tested (2026-12-17); human checks pending (see the REPORT). Decisions D29-D36 pending owner approval (one table at the top of DECISIONS.md).
- [x] 9B.0 Human checks of 9A and 8B recorded (below)
- [x] 9B.1 Dev robustness: `restart: unless-stopped` for the dev api and worker (worker watchfiles already watches only /app/app); test_compose.py
- [x] 9B.2 I2 headers: API security headers on every response (HSTS only in production), web CSP (vite preview enforce; Caddy snippet for Prompt 10, report-only first: D29), `POST /csp-report` (D30), no CORS (tested)
- [x] 9B.3 I1 attack tests: IDOR + CSRF tables from the route list (a new id route without a row fails), SQL injection, prompt injection, XSS (Vitest + Playwright); fix: NUL characters → 422 (were 500); answer links: http(s) + mailto only
- [x] 9B.4 I3 security workflow (gitleaks, Bandit, pip-audit, npm audit, Semgrep, Trivy fs/config; image scan weekly), docs/SECURITY.md, CI: docs-only pushes skipped, E2E only on app/compose/Dockerfile/lock changes, actions pinned (D31, D32); local gitleaks: 2 test-only keys allowlisted
- [x] 9B.5 I4 privacy page (/privacy, linked from login/signup, menu, chat footer; review date left for the owner), chat warning for phone/email/roll-number questions (send anyway), phone/email masked in all logs; fix: tests no longer see the owner's real TOTP key
- [x] 9B.6 I4 retention: daily 03:00 IST + hourly guest job (Celery Beat inside the one dev worker), `python -m app.retention --dry-run|--run`, audit `retention_run` (counts only); periods pending owner approval (D33, D34)
- [x] 9B.7 I4 delete my data: `DELETE /me` + `DELETE /admin/users/{id}/data` (re-auth, last admin 409, email first, audit without email, staff content as "Deleted user"), web Security + Users screens (D35); scan fixes: Semgrep search.py bound parameter, accepted DS-0002 dev images + e2e DROP DATABASE (D36, SECURITY.md)
- [x] 9B.8 Whole-project recheck (3 read-only agents): docs/SPEC-CHECK.md (A1-K2: 61 ok, A14 + K1 partial, J deferred; every retrieval path through the permission filter). Fixed: production refuses dev placeholders (JWT example, mail catcher, .local sender, localhost links), make_env generates the 2FA key; a route hidden from the schema now fails the role matrix; stale STATUS lines; pending decisions in one table
- [x] Tests (local, 2026-12-17): API 2072 passed + 11 skipped (Docker; the 11 need the repo root and run in CI), ruff clean; web 150 unit passed + 2 skipped (Caddy snippet, runs in CI); new Playwright specs (csp, xss, privacy, delete-data) 18/18 on Chromium phone + PC; the full Chromium + WebKit matrix runs in CI
- [x] CI green (run 50017486397, commit 65c609b): API 2082 passed, 1 skipped in 168.46s (0:02:48); Web 150 unit + build; E2E Playwright 108 passed, 0 flaky (27 per project: phone + PC, Chromium + WebKit; 36 new for 9B). Security workflow green (run 50017486114). The first final run (50012311747) failed 2 Chromium tests in the e2e 2FA helper: fixed (9B.9)
- [ ] HUMAN 9B: the 🔔 list in the 9B REPORT (privacy page review date, delete-my-data check with a throwaway account, retention dry run, approve D29-D36 + retention periods, start Beat with `docker compose up -d worker`)

## Prompt 9A
Prompt 9A (login security, SPEC A10-A15): done; human checks passed (2026-12-17). Decisions D20-D27 pending owner approval (D28 is a plain record).
- [x] 9A.0 Prompt 8B finished: answer-v5 vs v4 on the same 22 pilot test rows (Ollama) → answer-v4 stays (DECISIONS row 7); demo v5 report committed
- [x] 9A.1 A15 weak passwords: 10k SecLists list (MIT, bundled) + added digits/symbols, email name, workspace slug, "askdesk"; signup, reset (the link survives a refusal), change password
- [x] 9A.2 A11-A13 device sessions (migration 0010, `sid` in the access token, instant logout), new-login email (no IP), Devices API, max 3 devices (`MAX_SESSIONS_PER_USER`), change password (other devices logged out)
- [x] 9A.3 A10 TOTP 2FA (migration 0011): required for staff/admins (setup gate), optional for members; 5-minute pending cookie; encrypted secret (dev key refused in production); single-use codes (last step) and Argon2id backup codes; rate limit + shared lockout; admin reset; `python -m app.reset_2fa`
- [x] 9A.4 A14 re-auth (`POST /me/reauth`, per device, 5 minutes) on role change, delete document, 2FA reset, new backup codes, 2FA off; bulk publish and delete-user-data endpoints don't exist yet (D21)
- [x] 9A.5 Web: login code step, Set up 2FA (local QR + key, backup codes once), Devices, Security (backup codes, 2FA off for members, change password), re-auth dialog with retry, admin "Reset 2FA"; password hints
- [x] 9A.6 Scripts: docs_client/ask_client ask the code with getpass, keep a device id, log out at the end; e2e seed gives staff/admin a throwaway TOTP secret; Playwright computes codes (otpauth)
- [x] 9A.7 Logs: a structlog processor masks password/code/secret/device_id/token keys; tests check codes and the device id never reach the logs
- [x] 9A.8 Fix (found by Playwright): the re-auth dialog opened under the page's own "Delete this document?" dialog (same z-index, earlier in the page), so Confirm couldn't be clicked; it now sits on a higher layer (`Dialog onTop`), unit test added
- [x] Tests: API 1853 passed + 1 skipped (Docker, ruff clean); web 120 unit (web container); Playwright 72 passed (18 per project: phone + PC, Chromium + WebKit; 20 new for 9A)
- [x] HUMAN 9A PASSED by hand (2026-12-17): TOTP key added to .env without showing it; admin 2FA set up (audit 2fa_enabled, 10 backup codes); login with a phone code; login with a backup code (audit backup_code_used); the same backup code refused the second time (401); Devices page, second-browser login, new-login email in Mailpit, "Log out all other devices" (audit sessions_revoked_others; the other browser's refresh got 401); delete of a test document asked "Confirm it's you" (403 reauth_required, then reauth + delete in the audit log); "password123" refused at change password (422). Item 8 (reset_2fa) not run on purpose (emergency only).
- [x] Groq confirmation for 8B (last task of 9A): done in 9G (v4 22/22 rows: 90.9% correct). Before: At 03:11 UTC on 2026-12-17 gpt-oss-20b was still at its rolling daily limit: `--resume` answered 5 more rows, so answer-v4 now has 19 of 22 pilot test rows (89.5% correct, 78.9% right page; the 3 left: near_miss, unanswerable, canary); answer-v5 on gpt-oss-20b has 1 row. Next: `--resume` v4 (label 8b-test-v4-20b), then v5 (label 8b-test-v5-20b, `--rows-from pilot-answer-8b-test-v4-20b`, `--resume`)

## Prompt 8B
Prompt 8B (quality, feedback and evals, SPEC G1-G3, H1-H3; owner's update: student-first answers, Part 7): done (2026-12-17). Groq confirmation pending: last task of 9A.
- Pilot set = real college documents + 5 synthetic upcoming documents (Circulars 14, 15, 16, Notification 64, Academic Calendar AY 2027-28) and one new version (AY 2027-28 Revised v2), marked "SYNTHETIC TEST DOCUMENT" in their footer. Never presented as real.
- [x] 0.1 Seed-grant condition error: `answer_not` rows (pilot-043 must say Scopus/journal and must not say "PG student"), condition-trap rows in both sets, judge rule that flags "7.00 for PG students" (unit test), answer-v5 rule 3 (keep conditions exactly; never add groups from a title)
- [x] 0.3 Member view is the main pilot view (owner). All real documents are published now, so member = staff on the new set (retrieval hit@5 92.7, MRR 0.775 both). The first 8B table (36 draft-only questions, 12 drafts) is no longer needed (private/eval/reports/pilot-publish-table.md)
- [x] 0.4 One-word questions: `answer_type: "clarify|answer"` rows (5 new per set); DECISIONS D15
- [x] 0.5 D14 date check: 1 note over 110 stored eval answers (the real one), 0 false warnings; a cited corrigendum (Circular 16) settles the date (no false note)
- [x] 0.6 F3 re-check with the eval sets' near-miss rows: 13 near-miss pairs, 0 wrong matches (closest: fee "without" vs "with" late fee 0.958 < 0.965)
- [x] G1 feedback API + chat buttons (reason dialog, escalation offer), migration 0008
- [x] G2 Insights (numbers, knowledge gaps, thumbs-down list), G3 weekly blind review CSV (key for admins only, PII masked, CSV-injection safe), migration 0009
- [x] H1 dev/test splits, test files frozen by SHA-256 (evals/frozen.json); demo 49 dev + 45 test; pilot 42 dev + 22 test (the owner's 10 spot-check questions are in the pilot test file)
- [x] H2 judge (llama3.2:3b, dev only) with a number-group rule; agreement with Claude's hand grades on 37 dev answers: 29.7% exact / 59.5% supported-vs-not (judge-v1), 32.4% / 40.5% (judge-v2): BELOW 80%, so the judge is advisory only
- [x] H3 offline evals in CI: canary + injection rows through /ask with a leaky fake LLM (0 leaks)
- [x] 7.7 citation chips show the document date and "changed later by ..." / "newer version" hints
- [x] 7.1-7.6 answer-v5 vs answer-v4, same 22 pilot test rows on local Ollama (Groq at its limit): correct 50.0 → 50.0, right page 42.1 → 57.9, but near_miss 1/1 → 0/1 (a wrong "5th convocation" date) and Hinglish answered in English → **answer-v4 stays the default** (DECISIONS row 7)
- [x] Groq confirmation (gpt-oss-20b, v4 then v5 on the same rows): done in 9G: v4 90.9% / 78.9%, v5 72.7% / 68.4% (22 rows each); answer-v4 stays
- [x] HUMAN 8B PASSED by hand (2026-12-17): 9 hand-grade (owner agreed with all 10 pre-grades: 9 correct, pilot-043 partly); 11 thumbs up/down + escalation offered and sent; 12 insights matched; 13 review CSV has no model names.
- [x] 8B Groq chat checks run in 9G (see Prompt 9G): next semester ✔, seed grant ✔ (owner's wording), Diwali ✘ (D73). Before: On local qwen2.5:3b + answer-v4 the chat got Diwali right, but said "sem starts 14 December 2026" (the registration date, already passed) and dropped the Scopus option for the seed grant.
- .env: LLM_PROVIDERS=groq,ollama (owner's choice, 2026-12-17).
- Tests: API 1691 passed + 1 skipped (Docker), web 107 unit, Playwright 56 (48 + 8 new) at phone and PC sizes in Chromium and WebKit; CI green (run 49919183921)

## Prompt 8A
Prompt 8A (smart search, SPEC D5-D13): done. The owner's 10-answer spot-check found the seed-grant condition error (fixed in 8B, 0.1).
- [x] 8A.0 Eval sets written by Claude: evals/dev_questions.jsonl (68, demo) and private/eval/pilot_questions.jsonl (96, real documents; never committed), 12 categories incl. the owner's 3 university-name failures. `python -m app.evals.run` (retrieval: hit@5, MRR, blocked; answers through Groq, graded by rules) + `app.evals.compare`. Baseline saved first.
- [x] 8A.1 D5 keyword OR fallback (half the words, Hinglish filler dropped, opens the gate only): pilot blocked 9 → 3, ranking unchanged
- [x] 8A.2 D7 typo matching (pg_trgm vocabulary of member-visible words, migration 0005): pilot blocked 3 → 1
- [x] 8A.3 D8 glossary (migration 0006, /glossary API + phone-first screen, starter list `python -m app.seed_glossary`): pilot blocked 1 → 0, demo 7 → 4
- [x] 8A.4 D10 relative dates (date search, answer-v3 notes, grounding trusts computed dates): pilot hit@5 90.1 → 93.8, relative_date 62.5 → 100
- [x] 8A.5 D9 table rows as chunks + OCR holiday-list fix + per-document ranking rule + admin reprocess-in-place (audited); dev data re-ingested (pilot 822 chunks): hit@5 → 95.1, MRR → 0.829
- [x] 8A.6 D13 document catalog for list questions (answer-v4 rule 9): pilot list answers 3/5 → 5/5
- [x] 8A.7 D9+ small-to-big (a row hit gives the model its full table chunk)
- [x] 8A.8 D6 query rewrite: built (Groq qwen3.8-27b else Ollama), 9 variants measured, OFF by default (no variant beat "no rewrite")
- [x] 8A.9 D11 language notes; D12 clarifying question + closest documents (migration 0007; web badge + list)
- [x] 8A.10 Gate re-tuned 0.45 / 0.35 (blocked 4 → 1 of 138 answerable, off-topic 2/2 still stopped); LLM rerank tried (pilot hit@5 95.1 → 91.4): rejected; chunk summaries skipped (owner); answer-v4 is the default
- [x] Final eval: pilot hit@5 90.1 → 95.1, MRR 0.769 → 0.831, blocked 9 → 0; dev blocked 10 → 1; answers dev 69.4% → 83.3%, pilot 63.9% → 97.2% (different model, see DECISIONS FINAL)
- [x] Tests: 1530 API (Docker; canaries 47 passed, 0 leaks), 97 web unit (web container), Playwright: 39 of 44 passed in the full run; the 5 failures (4 = a bug in the new glossary test, 1 WebKit upload under load) passed on re-run (8/8) after the test fix
- [x] HUMAN: 10-answer spot-check against the PDFs (owner, 2026-12-17): findings handled in Prompt 8B Part 0
- [x] Same-model re-run: replaced by the owner in 8B (the 8A before/after stays as reported; 8B runs a new baseline on the new set with gpt-oss-20b)

## Prompt 7
Prompt 7 (escalations and verified answers, SPEC F1-F4 + K1 screens): built and tested; the manual loop was not done by hand (covered by Playwright, 40 passed).
- [x] 7.1 F1: escalations (ask a coordinator with the question + sources tried, staff queue open/in progress/answered oldest first, take, answer, email through Celery, response time; students see only their own); messages.sources_tried; migration 0003
- [x] 7.2 F2: verified answers (propose with published sources or a knowledge gap, approval by a different staff member: self-approval 403 in code + DB, reject, archive, edit = new revision that needs approval again, audit for each); migration 0004
- [x] 7.3 F3: verified answer before normal search for a near-identical question ("Verified answer to: '…'"), "Not my question" → normal search, flag verified_matching per workspace (default on, admin endpoints); threshold 0.965 + same-numbers guard tuned on 20 real bge-m3 pairs (12 near-miss incl. DBMS exam / DBMS lab exam): 0 wrong (DECISIONS D11)
- [x] 7.4 F4: replace / unpublish / delete → needs_review, not served until another staff member re-approves (sources move to the published version, or pick new ones; DECISIONS D12); knowledge-gap list (`?kind=gap&status=proposed`)
- [x] 7.5 K1 screens: Ask a coordinator (not-found answer + header), Not my question, My escalations, Escalation queue + detail/answer (+ propose / mark gap), Approvals (who proposed, no self-approve), Verified answers (needs-review filter, edit, archive, admin matching switch), Knowledge gaps; Escalations and Approvals menu items enabled (Insights still soon)
- [x] 7.6 E2E: trust loop (escalate → answer → reply + Mailpit email; A proposes → A can't approve → B approves → student gets the verified answer → new version published → needs review → not served) in Chromium/WebKit at phone/desktop size: 40 passed
- [x] Dev database migrated to 0004 (escalations, verified-answer revisions); api and worker restarted
- [x] Tests: 1288 API (Docker), 90 web unit (web container, exit 0), 40 Playwright (e2e profile)
- [x] CI green (runs 49839032933 and 49841159865): API, Web and E2E jobs passed
- [x] 7.7 Fix: re-approval without a published source says to edit the answer (Approvals has no source picker)
- [x] HUMAN (2026-12-16): the owner signed up the college account (the second staff account). Promoting it to staff and creating a test student were not reported as done.
- [ ] HUMAN manual loop (13 checks): not done by hand; covered by Playwright (40 passed: escalate → staff answer → reply + Mailpit email; A proposes → A can't approve → B approves → student gets the verified answer → new version → needs review → not served). Not covered by any run on the real pilot documents: the 5th vs 6th convocation near-miss with real bge-m3 by hand (the tuning script measured it), the admin on/off switch in the browser, unpublish → needs review on a real document.
- [x] Owner approved DECISIONS D11 (threshold 0.965 + same numbers, flag default on) and D12 (revisions, re-approval rules)

## Prompt 6
Prompt 6 (web app on phone and PC, SPEC K1, K2): done. Laptop checks passed (2026-12-16); phone checks deferred to Prompt 10 (HTTPS domain).
- [x] 6.1 API for the web: GET /sources/{chunk_id} through the permission filter (role matrix, canaries), /me example questions, Cache-Control: no-store on every API response
- [x] 6.2 Typed API client (openapi-typescript + openapi-fetch), CSRF header, single-flight refresh (5 parallel 401s → 1 refresh; fixes the "two refreshes log you out" issue); CI checks the generated types
- [x] 6.3 Auth pages (start, login, sign-up, forgot password, /verify-email#token, /reset-password#token: token read from the fragment, removed from the URL, never logged), app shell with role menu (Escalations/Approvals/Insights disabled), route guards
- [x] 6.4 Chat: streaming, [S#] chips + Sources list → source viewer, badges (verified, not found, OCR, verified-only mode), example questions, staff draft preview; done.content replaces the streamed text; react-markdown without HTML or images
- [x] 6.5 Staff documents: upload (PDF/DOCX), list with status filters (auto-refresh while processing), date/title/visibility edit, personal-data review + confirm, publish (confirm, names the replaced version), new version, unpublish, delete (confirm), reprocess, draft preview, other versions
- [x] 6.6 Admin users (role change with confirm, last-admin message) and "Try the demo" (guest session → chat)
- [x] 6.7 Demo data: 5 fictional PDFs in demo_docs/ (owner's choice), `python -m app.seed_demo` (checks, ingest, publish, v1 → replaced, example questions); publish logic moved to services/publishing.py; live run into the dev demo workspace: 5 published
- [x] 6.8 K2: web manifest + icons (192, 512, maskable, apple-touch), no service worker, no-store on dev/preview servers; phone-first layout (sidebar from md), 44 px targets, 16 px inputs, safe areas
- [x] 6.9 E2E: docker compose profile "e2e" (fake LLM/embedder, Mailpit, fresh seeded askdesk_e2e DB, Redis db 1); Playwright at 375×812 and 1280×800 in Chromium and WebKit: 32 passed; CI job only on pushes to main
- [x] 6.10 Fix: the test FormData now accepts a form element (React submit raised an unhandled error that failed CI's web job while all tests passed)
- [x] Live check (dev stack, real qwen2.5:3b): a guest asking "What time should I reach the exam hall?" got "45 minutes" citing Examination Rules 2026 (Revised), never the replaced v1
- [x] Tests: 1101 API (Docker), 76 web unit (web container), 32 Playwright (e2e profile)
- [x] CI green (run 49822431945): API, Web and E2E jobs passed; Playwright on the runner 32 passed (job 3.5 min)
- [x] HUMAN (laptop, 2026-12-16): 1 log in + ask + open a citation; 2 "Try the demo" answers 45 minutes citing Examination Rules 2026 (Revised); 7 still logged in after 15+ minutes (single-flight refresh); 9 GROQ_MODEL=openai/gpt-oss-20b is set in .env
- [ ] DEFERRED to Prompt 10 (owner's decision): phone checks 3-6 (open on the phone, log in, ask, open a citation; upload + publish a PDF from the phone; install to the home screen on iPhone and Android). Reason: the owner's Wi-Fi is a shared hostel network, so port 5173 is not opened on it; the checks run on the real HTTPS domain instead. .env keeps the safe defaults (no WEB_BIND, COOKIE_SECURE not set = true).

## Prompt 5 (search and AI answers): done.
Final run: Ollama qwen2.5:3b right page 9/10 (Q4 fails safely as not found); Groq gpt-oss-20b 10/10.
- [x] 5.1 E1: OpenAI-compatible client (Ollama, Groq, Gemini), provider chain with retries and fallback; Gemini only for the public demo workspace (enforced twice in code, 9 privacy tests)
- [x] 5.2 D2: hybrid search (vector 40 + keyword 40, RRF k=60, top 8); D1 canary tests (draft, staff-only, replaced): 0 leaks for member and guest
- [x] 5.3 D4 + E2: context builder ([S#] labels, 6000-token budget, OCR note), versioned prompt files
- [x] 5.4 D3: follow-up rewrite, original question on any error
- [x] 5.5 E3: NOT_FOUND detected across stream pieces; zero valid citations → not found; weak search → no LLM call
- [x] 5.6 E4: POST /ask (SSE: meta, token, citation, done, error), answers saved with type, citations, tokens, latency, provider, model, prompt version; GET /search; both in the role matrix; canaries through the API
- [x] 5.7 E5 + E6: limits (members 10/min, 100/day; guests per IP 5/min, 30/day; 500 characters), daily workspace cap → verified answers only; outage → verified answer or a friendly message
- [x] 5.8 CLI `scripts/ask_client.py` (ask, chat, search, batch table)
- [x] Live check: right document on top for 10/10 test questions; weak-search threshold tuned to 0.50; Ollama prompt truncation found (needs OLLAMA_CONTEXT_LENGTH=8192)
- [x] HUMAN: OLLAMA_CONTEXT_LENGTH=8192 (model loads with 8,192 context); 10 questions given; 9 drafts published and 2 personal-data flags confirmed by the owner's admin account
- [x] 5.9 docs_client: confirm-personal-data and publish take several ids (one login)
- [x] Real-model run (qwen2.5:3b, member view): 8 answered + 2 not found (no LLM call); 7 fully cited, 1 partly; correct page 8/10; 7–16 s. Results in private/p5_results.md
- [x] 5.10 Fix: the table scorer treated "B.Sc." / "B. Tech" as sentence ends
- [x] 5.11 A (C6): OCR ordinal dates repaired (`02"4` / `0274` / `02nd December` → `02 December`); `docs_client delete`; owner deleted and re-uploaded Circular 10 (now reads "02 December 2026 (Wednesday)")
- [x] 5.12 B (E2): prompt answer-v2 (copy dates exactly; newest document date from the label wins and is named); version is a setting; answer-v1 kept
- [x] 5.13 D (E3): grounding check: uncited sentences dropped (Q8 rule); numbers must be in the cited sources; nothing left → not found; counts in `done.checks` and the log
- [x] 5.14 Fix: flaky tests (rate-limit clock pinned; HNSW dead rows → exact scan in two old tests; iterative scan proven safe)
- [x] 5.15 Fix: grounding kept only the last line of a list written without bullet marks (Q7), and list numbers ("2)") were checked as facts; ask_client now prints the server's final text when sentences were dropped
- [x] answer-v2 run (qwen2.5:3b, member view): 7 answered + 3 not found; citations valid on all 7 answers; correct page 8/10. Results v1 vs v2 in private/p5_results.md
- [x] 5.16 D4: at most 2 chunks per document in the answer context (CONTEXT_MAX_CHUNKS_PER_DOC); freed places go to the next documents
- [x] 5.17 E3: a citation closing a paragraph covers its earlier sentences (owner's Q8 decision); a paragraph ends at a blank line
- [x] 5.18 E3: the citation follows the words (owner's Q2): a sentence quoted from another source gets that source's marker; Q2 now cites page 4
- [x] 5.19 Fix: tests blank real third-party secrets (a real GROQ_API_KEY broke a test and could have reached Groq)
- [x] 5.20 E1: Groq default model openai/gpt-oss-20b (llama-3.1-8b-instant retired); LLM_MAX_TOKENS 2000 + `llm_answer_cut` warning (reasoning used all 700 tokens)
- [x] Final run (member view): Ollama 7 answered + 3 not found, all cited, right page 9/10, 9–18 s; Groq gpt-oss-20b 8 answered + 2 not found, all cited, right page 10/10 (Q4 3/3 after the token fix), 1–2.5 s. Results in private/p5_results.md
- [x] Q4 (version test): passes on Groq; on qwen2.5:3b it still fails safely (the grounding check turns its wrong citation into not found)

## Prompt 4 (documents and ingestion, SPEC B1–B7, C1–C6): done. Human checks passed (2026-12-16); C6 added.
- [x] 4.1 Disk storage + upload checks: magic bytes, 20 MB, 300 pages, SHA-256 duplicates, random key (B1)
- [x] 4.2 Parsing (pdfplumber per page, python-docx by section), chunker 400/60, header "Title · date · Section" (C2–C4)
- [x] 4.3 Personal-data warning, masked; blocks publishing until staff confirm (B7)
- [x] 4.4 OllamaEmbedder for bge-m3, batched (C5); live check from the worker container: 1024 numbers
- [x] 4.5 Documents API: upload, list, detail, chunks, edit, versions, reprocess, confirm; status machine with 409 (B1–B4, B7)
- [x] 4.6 Celery ingest task: retries with backoff, 5-minute soft limit, failed with a reason, idempotent (C1)
- [x] 4.7 Publish/replace (group lock, one transaction, verified answers → needs_review), unpublish, delete, audit; permission filter + staff draft preview (B5, B6, A9, D1)
- [x] Live check with public fixtures: upload → Celery → Ollama → draft → publish → new version → v1 "replaced" (test account removed)
- [x] 594 API tests pass in Docker; web 5 tests pass in the web container
- [x] CI green after push (run 49735257318: API and Web jobs passed)
- [x] HUMAN: 22 samples uploaded; 12 text PDFs → draft; Academic Calendar 2025-26 v1 replaced, v2 published
- [x] C6 decision (owner): needed. 62 of 106 PDF pages had no text (10 files fully scanned), 10 files with tables
- [x] 4.8 Fix B7 phone false positives on calendar rows; "[personal data confirmed]" label in docs_client
- [x] 4.9 Table rows as "Header: value" text (PDF and DOCX) (C6)
- [x] 4.10 OCR with Tesseract for pages with no text, chunks.is_ocr (migration 0002); `python -m app.reprocess` (C6, C1)
- [x] Reprocessed the 10 scans: 10/10 reached draft (41-page Code of Conduct: 81 s; worker ~220 MB)
- [x] 641 API tests pass in Docker
- [x] 4.11 OCR letterhead noise removed, sections from body headings (Code of Conduct: 0 "UNIVERSITY AP" sections, was 51 of 72)
- [x] Refreshed all 21 drafts with the table, phone and letterhead rules: 21/21 draft; phone flags left only on the Academic Calendar 2025-26 v1 (replaced) and v2 (published), which can't be reprocessed
- [x] 4.12 No chunk under 12 real words (merged into the next or previous chunk on the same page); pages with fewer are skipped and logged (C3, owner's rule)
- [x] Refreshed all 21 drafts again: 21/21 draft, 174 chunks, 0 under 12 real words
- [x] 675 API tests pass in Docker

## Prompt 3 (accounts and access, SPEC A1–A9): done. Human checks passed (2026-12-16).
- [x] 3.1 Seed command (`python -m app.seed`): pilot workspace + admin + public demo workspace (A1)
- [x] 3.2 Email through Celery + SMTP (Mailpit now, Gmail later) (A2, A5)
- [x] 3.3 Signup at /w/{slug}/auth/signup + email verification (A2)
- [x] 3.4 Login, refresh rotation with reuse detection, logout, GET /me (A3)
- [x] 3.5 Double-submit CSRF middleware (A4)
- [x] 3.6 Password reset, logs out every session (A5)
- [x] 3.7 Redis rate limits and 15-minute lockout (A6)
- [x] 3.8 Roles and role changes, last admin protected (A7)
- [x] 3.9 Guest demo sessions, 2 hours, per-IP limit (A8)
- [x] 3.10 Audit log + GET /admin/audit-logs (A9)
- [x] 3.11 IDOR tests and the full role matrix (A1, A7)
- [x] Seeded (2026-12-16): workspace `cse` (CSE Department, sign-up domain: the pilot college's), admin = owner's personal email, demo workspace `demo`
- [x] Live check: signup → email in Mailpit (sent by the Celery worker) → verify → login; test account removed afterwards
- [x] 293 API tests pass in Docker; CI green

## Prompt 2 (foundation): done. Human checks passed (2026-12-16).
- 2.1 API skeleton · 2.2 Database (14 tables, migration 0001) · 2.3 Test setup with fakes · 2.4 Web skeleton
- 2.5 Dev Docker Compose · 2.6 Local .env script · 2.7 OpenAPI export + role matrix · 2.8 GitHub Actions CI

## Done
- Prompt 1: CLAUDE.md, SPEC, DECISIONS, folders, .gitignore, .gitattributes, .env.example.
- Computer check passed: Docker, uv, Node, Ollama (bge-m3 gives 1024 numbers, qwen2.5:3b answers), gh logged in, ports 5432/6379/5173/8000/8025 free.
- Private GitHub repo created: https://github.com/shaikazaz/askdesk

## Known issues
- SPEC A14: there is no "publish/unpublish many at once" endpoint, so nothing to guard (D21). SPEC K1: no automatic accessibility scan (axe); only role/label selectors and 44 px checks. Suggested: one @axe-core/playwright scan per main page (new dev dependency, owner's call).
- Done 9C.0: the dev worker was recreated; its log shows "beat: Starting..." (retention schedule runs).
- Dev Docker images run as root (Trivy DS-0002, accepted until Prompt 10): the production images must use a non-root user.
- Tests import PyYAML and Pillow/pypdfium2, which arrive only through other packages (uvicorn[standard], pdfplumber); add them to the dev group if one of those ever drops them.
- No README.md at the repo root yet (portfolio: owner's call). The empty folder `demo_docs;C` and the empty `apps/api/tests/test_zz_probe.py` were deleted in 9C.0. `evals/public/.gitkeep` is unused.
- Small local model (qwen2.5:3b) confuses the registration date with the class start ("sem starts 14 December 2026") and drops the Scopus option for the seed grant; Groq gets both right in the eval (pilot-201, pilot-043).
- Fixed in 9B.1: the dev worker crashed with "Cannot allocate memory (os error 12)" inside watchfiles and stayed down for hours (no restart policy).
- 2FA secrets are encrypted with TOTP_ENCRYPTION_KEY. Set the real key in .env BEFORE anyone sets up 2FA: secrets made with the dev key can't be read with a new key (that user gets an error at login; fix: `python -m app.reset_2fa`, then set up again). Never change the key later without resetting everyone's 2FA.
- Done 2026-12-17: the owner added a real TOTP_ENCRYPTION_KEY to .env (the app refuses the dev key when ENV=production).
- Done 2026-12-17: the owner's admin account has 2FA (9A human checks).
- "Last active" on the Devices page moves with each token refresh (about every 15 minutes), not with every click.
- Re-auth in the e2e test is triggered by answering the first DELETE with the server's own "reauth_required" reply (the real 5-minute expiry is covered by API tests).
- Command-line tools save a random device id in ~/.askdesk/device_id inside the container; with `docker compose run --rm` it is lost after each run, so each run sends a new-login email (set ASKDESK_DEVICE_FILE to a mounted path to avoid it).
- Groq free tier: 100 requests AND 200,000 tokens per day per model (gpt-oss-20b, gpt-oss-120b, qwen3.8-27b are separate). One answer uses ~5,000 tokens, so about 40 answers a day per model. The Prompt 8A experiments used up gpt-oss-20b for 2026-12-16; a production workspace needs a plan for this (several models in LLM_PROVIDERS order, or Ollama fallback).
- The 2027 holiday list PDF prints Deepavali as 29-09-2027 (Friday); the D14 date check notes it, and Circular 16 (synthetic corrigendum) gives 29-10-2027.
- D6 query rewrite and the LLM rerank are built but off (measured); see DECISIONS.
- Reprocessing a published document replaces its chunk ids; citations in older answers then open as "not found".
- 9G, Groq: "When is Diwali holiday?" (no year) answers from last year's calendar (20 October 2025) because it ranks above the 2027 list; owner decision in D73.
- 9G, Groq: "What is the seed grant?" explains the scheme but not who can apply (the Scopus option); "min CGPA for seed grant?" gets it right.
- 9G: the dev worker's file watcher (hot reload only) runs out of memory now and then and Docker restarts it (12 restarts in 3 hours on 2026-12-21, while other projects' containers ran too); production has no file watcher.
- 9G: the full Playwright matrix needs about 1.5 GB free in Docker; with other projects' containers running on the 8 GB laptop it hit ENOMEM (re-run the failed tests with `npx playwright test --last-failed --trace off`). CI is not affected.
- DEFERRED HUMAN CHECKS (Prompt 6 → Prompt 10): the phone checks were not done on the laptop's network (shared hostel Wi-Fi). Do them on the HTTPS domain: open on a phone, log in, ask, open a citation, upload + publish a PDF from the phone, install to the home screen (iPhone Safari and Android Chrome). Playwright already covers the phone size (375×812) in Chromium and WebKit, but not a real device.
- Phone testing over plain http on the laptop would need WEB_BIND=0.0.0.0 and COOKIE_SECURE=false in .env and an open port; not used (see the deferred checks above). Android Chrome installs a real app only over HTTPS.
- The source viewer shows the chunk text with the PDF's own line breaks.
- The Playwright image (askdesk-playwright) uses about 4 GB of disk.
- Client IP comes from the direct connection. Behind the Vite proxy (dev) and Caddy (prod) every visitor looks like one IP, so per-IP limits are shared. Fix with the trusted proxy header in SPEC J1, before going live.
- Two refreshes at the same moment from two different TABS (each has its own single-flight lock) still count as reuse and log the user out. Within one tab this is fixed (6.2). A short grace period can be added if it happens in practice.
- `users.failed_login_count` and `users.locked_until` are unused: the lockout lives in Redis so it also covers emails with no account.
- Fixed in 9B.6: guest user rows are deleted 24 hours after their demo session ended (hourly retention job).
- Windows Smart App Control blocks SQLAlchemy's compiled files on the laptop: run API tests in Docker (`docker compose run --rm api python -m pytest`).
- AVG HTTPS scanning: Docker builds need `infra/certs/*.crt` (see infra/certs/README.md).
- Vitest on Windows now fails to load rolldown's native file ("Cannot find native binding"), probably Smart App Control again. Run web tests in the container: `docker compose exec web npm test` (they pass there and in CI).
- Uploads: the whole request body is received before the 20 MB check runs. Caddy must limit the body size in production (SPEC J1).
- "unpublished" is final, as in SPEC B2. To bring it back, delete it and upload again (the same file can't be uploaded while the old row exists: duplicate check).
- The roll-number pattern (B7) is read from `workspaces.settings.roll_number_pattern`, but there is no admin endpoint to set it yet (only SQL).
- Token counts are an estimate (words + punctuation), not bge-m3's tokenizer. PDF heading detection is a heuristic (bigger or short bold lines).
- `scripts/docs_client.py` logs in once per command, so more than 5 commands a minute hit the login rate limit (A6); wait a minute.
- Published documents can be reprocessed in place by admins (SPEC D9, Prompt 8A). Old answers' citations point to chunk ids that a reprocess replaces: opening such an old citation shows "not found". The replaced Academic Calendar 2025-26 v1 is not reprocessed (it is never searched).
- OCR: numbered penalty items (for example "17. Leaving the hostel ...") are read as section headings, which gives some short sections in the Code of Conduct.
- OCR: superscripts are lost ("6th" becomes "6").
- OCR text can have small errors; `chunks.is_ocr` marks it, and the answer prompt labels such sources "(scanned text, may contain small errors)" (Prompt 5).
- Ollama's OpenAI endpoint silently cuts prompts longer than its context window (2,050 tokens used by default here). Set the Windows environment variable OLLAMA_CONTEXT_LENGTH=8192 and restart Ollama. The API logs `llm_prompt_truncated` when it happens.
- Keyword search needs every word; since Prompt 8A an OR fallback (half the words) opens the weak-search gate (SPEC D5).
- If the browser disconnects in the middle of an answer, the question is saved but the answer is not.
- Verified-answer matching (F3): re-checked in 8B on 13 near-miss pairs, 0 wrong; 'without' vs 'with late fee' scores 0.958 (threshold 0.965): a negation guard would make it safer (pending owner).
- With the fake embedder a "not found" depends on hash slots (the demo text fills 789 of 1024): journey 2 uses words in free slots and tries the next pair if an uploaded test document collides.
- Escalation emails contain the coordinator's answer text (the student's own question and reply). Gmail SMTP will carry it in production (J3).
- No real revised version of a pilot document is on disk, so the manual needs_review check uses "unpublish"; "replace" is covered by Playwright and API tests.
- The weak-search threshold was re-tuned on 164 eval questions in Prompt 8A (0.45 / 0.35).
- OCR read superscript ordinals as junk (`02"4 December`); fixed for new uploads (5.11). Other stored scans had no such misreads.
- qwen2.5:3b fails the Q4 version test (cites Circular 13 or last year's calendar for "02 December 2026"); the grounding check turns it into "not found". The 2-per-document cap and 4 prompt variants did not change that. Groq gpt-oss-20b passes. Local Ollama is for development; the server answers through Groq (SPEC J2).
- An uncited list followed by a blank line and a separately cited sentence is dropped (the cover works only inside a paragraph). Seen once on Groq (Q7), not in the final run.
- The citation move needs a near-quote (4+ words in a row, 60% of the sentence); a paraphrase citing the wrong page is not corrected.
- The running api container must be recreated to see .env changes (`docker compose up -d api`).
- The Academic Calendar AY 2025-26 (last year) is still published and competes with this year's circulars.
- Memory: qwen2.5:3b (8k context) + bge-m3 + Docker + VS Code briefly used up the 8 GB RAM during the run; it recovered when Ollama unloaded the idle models.

- DEFERRED to Prompt 10 (HTTPS): the owner's glossary check on a phone (8A human check 11). Not over the hostel Wi-Fi.
- Student Code of Conduct (Revised) is stuck in "processing": a code edit restarted the worker (watchfiles) during its ingestion at about 02:21 IST on 2026-12-17. The owner re-queues it (the reprocess command only takes failed/draft documents).
- The LLM judge (llama3.2:3b) agrees with hand grades far below 80%; use it as a hint, not a grade.
- Retrieval: "next sem classes kab start honge?" misses Circular 15 (Hinglish + "next sem"); Circular 10 ranks 6th for "last teaching day of the odd semester in 2026".

## Next
- The owner: the hand check (docs/HUMAN-CHECKS.md), the decisions table (D47-D74), D73 (Diwali), whether to reprocess 6 pilot documents (docs/reprocess-dry-run.md); then the host and Prompt 10 (deploy).
- Prompt 10 (free deployment; run the deferred phone checks on the HTTPS domain; CSP report-only; production images as non-root: built in the Prompt 10 preparation).
