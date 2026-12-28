# AskDesk: the owner's full hand check (start to end)

About 2 hours. Do it in parts if you like; tick each box. The automated tests (2,400+ API
tests, 210+ web tests, 158 browser tests) prove the logic. This check is for what only a person
can judge: does it look right, read right, feel right, and answer YOUR college correctly?

**How to note a problem:** under the box write what you did, what you saw, and what you
expected (a screenshot helps). Then give this file to Claude: every note becomes a fix with a
test.

**Safe to do:** everything runs on your laptop. Emails go to Mailpit (http://localhost:8025),
not to real inboxes, so made-up addresses work. Parts 1-6 use a separate **Test College**, so
your real pilot workspace stays clean. Only Part 7 uses the pilot, and only reads.

**First check the mail setting (D79):** if `.env` has `EMAIL_PROVIDER=brevo`, emails are REAL and
made-up addresses get nothing. For this check set `EMAIL_PROVIDER=smtp`, then run
`docker compose up -d api worker`. Set it back to `brevo` afterwards.

---

## Part 0: start (10 minutes)
- [ ] Start Docker Desktop and Ollama. Wait until Docker says "Engine running".
- [ ] In PowerShell, in `D:\askdesk`:
  ```powershell
  docker compose up -d
  ```
  Wait 1-2 minutes, then check every line says `healthy` or `Up`:
  ```powershell
  docker compose ps
  ```
- [ ] Open http://localhost:5173: the AskDesk start page appears.
- [ ] Make the Test College (type a password of 10+ characters when asked; remember it):
  ```powershell
  docker compose run --rm api python -m app.seed --slug test --name "Test College" --domain college.test --admin-email admin@college.test
  ```
- [ ] Have your phone ready with an authenticator app (Google Authenticator or Microsoft
  Authenticator): staff and admins need a 2FA code.
- [ ] For the phone-size checks: in Chrome or Edge press F12, then the phone icon
  ("Toggle device toolbar"), and pick a phone (e.g. iPhone 12). Check each part at phone size
  AND at normal PC size.

## Part 1: a visitor tries the demo (15 minutes)
- [ ] Start page: the text is clear, nothing overlaps, no sideways scrolling on phone size.
- [ ] Press **Try the demo**. The banner says it's a demo and shows "Demo date: 17 Dec 2026".
- [ ] Press each of the 8 **Try these** buttons (press **New chat** between them). Each answers
  at once with "Verified answer". Read each answer: is it clear and correct for its document?
- [ ] Type: `What time should I reach the examination hall?` and press **Ask**. The answer
  appears word by word, with **Source 1** chips.
- [ ] Press a **Source 1** chip: the document's sentence is shown and highlighted. Close it
  with Esc.
- [ ] Type `Who won the cricket world cup?`: AskDesk says it couldn't find it (no made-up
  answer).
- [ ] Type `meri attendance?`: it says it can't see personal records.
- [ ] Start page -> **What coordinators see** (staff tour): the screenshots load.
- [ ] Menu -> **Privacy**: read it once. Is anything wrong or unclear?
- [ ] Menu -> **Leave the demo**: back to the start page.

## Part 2: the admin sets up the Test College (15 minutes)
- [ ] Go to http://localhost:5173/w/test/login and log in as `admin@college.test`.
- [ ] You must set up 2FA: scan the QR code with your authenticator app, type the code. You
  get backup codes: you may ignore them for this test.
- [ ] Menu -> **College settings**: set Branches to `CSE, ECE, ME` and Number of years to `4`.
  **Save**. The page says it was saved.
- [ ] Menu -> **Users**: only you are there (the admin, "2FA on").

## Part 3: a student, from sign-up to the end (25 minutes)
- [ ] Open a **private / incognito window** (so the admin stays logged in in the other one).
- [ ] Go to http://localhost:5173/w/test/signup. College email: `student1@college.test`.
  Press **Send the link**.
- [ ] Open http://localhost:8025 (Mailpit): the email is there. Open its link, set a password
  twice, press **Create account**.
- [ ] Log in as the student. The chat asks **Which branch are you in?** Tap **ECE**, then
  **2nd year**. It shows "Your branch: ECE, 2nd year".
- [ ] Ask anything. With no documents yet, it says it couldn't find it. That is correct.
- [ ] Press **Ask a coordinator** at the top, type a question, send. You see "A coordinator
  has your question".
- [ ] Menu -> **My questions to coordinators**: your question is there, waiting.

## Part 4: staff work (30 minutes)
Make a small Word file first: open Word, type 3-4 lines like
"Hostel notice. The hostel gate closes at 10 pm for all students. Warden phone 9876543210."
and save it as `hostel.docx`.

- [ ] In the incognito window, sign up a second person: `staff2@college.test` (same steps as
  Part 3, Mailpit link, password).
- [ ] In the admin window: Menu -> **Users** -> change `staff2@college.test` to **Staff**
  (confirm). It may ask "Confirm it's you" (your password and a 2FA code).
- [ ] Admin window: Menu -> **Documents** -> **Upload**: pick `hostel.docx`, Title
  `Hostel notice`, a document date, tick **ECE** under Applies to, **Upload**.
  After a few seconds the page shows **Draft preview**.
- [ ] It warns about personal data (**Phone numbers: 1**). Press
  **I checked it: OK to publish**, then **Publish** and confirm.
- [ ] Also upload one fictional demo PDF from `D:\askdesk\database\seeds\demo_docs` (e.g.
  `exam-rules-2026-revised.pdf`) and publish it. (These are made up, safe to use.)
- [ ] Student window: ask `When does the hostel gate close?`. The answer cites the hostel
  notice and says who it is for. Ask `What time should I reach the exam hall?`: correct, with
  a source.
- [ ] Student: press **Not helpful** on an answer, pick a reason, **Send**. Then
  **Ask a coordinator** under that answer: only ONE such button is shown.
- [ ] Admin window: Menu -> **Escalations**: the student's questions are there. Open one,
  **Take it (mark in progress)**, write an answer, **Send answer**. It says
  "The student was emailed." within a few seconds.
- [ ] Mailpit: the student got the answer email. Student window: the menu shows
  "1 new answer"; the answer is under **My questions to coordinators**.
- [ ] Admin window: Menu -> **Approvals** -> **Propose an answer** for
  `When does the hostel gate close?`, pick the hostel notice as its source, **Propose**.
  It says a different staff member must approve it (you can't approve your own).
- [ ] Log in as `staff2@college.test` (another incognito window; set up its 2FA too):
  **Approvals** -> **Approve**.
- [ ] Student: ask `When does the hostel gate close?` again: now a **Verified answer**.
- [ ] Admin: open the hostel notice -> **Upload new version** (change the time in the Word
  file to 9 pm, save, upload), publish it. **Approvals**: the verified answer is back for
  review. Student: the answer now says 9 pm, not 10 pm.
- [ ] Admin: **Glossary** -> add a term (e.g. `HG` = `hostel gate`). Student: ask
  `HG timing?` and get the hostel answer.
- [ ] Admin: **Insights**: numbers and the thumbs-down are there. **Make a review CSV**:
  open it in Excel; no model names, phone numbers masked.

- [ ] Student: **Library** (menu): search a word of a title, choose a category, open a document, press Next.
      The text is easy to read and is the same as in your PDF.
- [ ] Student: **Past chats** (menu): open an old chat, ask one more question in it, then delete it.
- [ ] **Overview** (menu): the numbers under "Waiting for you" fit what you know; each line opens
      the right page.
- [ ] **Documents**, open one: set category, department and "Changes a part of", save, and look at
      the document in the Library: it says which document changed it.

## Part 5: admin and account safety (15 minutes)
- [ ] Student window: Menu -> **Devices**: one device, "This device".
- [ ] Student: Menu -> **Security**: change your branch; turn on 2FA (scan, code); turn it
  off again.
- [ ] Admin: **Users** -> **Reset 2FA** for staff2 (confirm). Staff2 must set up 2FA again
  at the next login.
- [ ] Log in wrong 5+ times with a wrong password for `student1@college.test`: you get a
  friendly "too many tries" message, not an error page.
- [ ] Student: **Security** -> **Delete my data**: type `DELETE`, press the button (it asks for your password only if you logged in more than 5 minutes ago).
  You are logged out; logging in again says "Email or password is incorrect."; Mailpit has the
  "your data was deleted" email.

- [ ] **Activity log** (menu, admin): your publish and unpublish from Part 4 are there with your name.

## Part 6: look and feel (10 minutes)
- [ ] Every page you used, at phone size: buttons are easy to tap, nothing overlaps, no
  sideways scrolling, text is readable.
- [ ] Every page at PC size: nothing stretched or empty-looking.
- [ ] Wording: anything confusing, too technical, or with a typo? Note it.
- [ ] Keyboard only (PC): Tab through the chat page; you can see where the focus is.

## Part 7: YOUR college, the real test (20 minutes, read-only)
This is the check that matters most: correct answers from your real circulars.
- [ ] Log in to your pilot workspace (http://localhost:5173/w/cse/login) as your admin.
- [ ] Ask 10 questions a real student would ask (exam dates, holidays, fees, attendance,
  timetable changes), including 2 in Hinglish and 2 about things NOT in the documents.
- [ ] For each answer, open the source and check: right fact? right year? the NEWEST circular
  (not an old version)? Does the source sentence really say it?
- [ ] Note every wrong, outdated or unclear answer with the question you typed. (Local
  answers use the small laptop model; on the server Groq answers better. Wrong FACTS or wrong
  DOCUMENTS still matter here.)

## Part 8: finish
- [ ] Remove the Test College when done (optional; it's local only). Ask Claude to do it.
- [ ] Give this file (with your notes) to Claude. If everything is ticked with no notes, say
  "hand check passed": that is the go-ahead for the second review and then the deploy.

Deferred until the server has HTTPS (Prompt 10): the real-phone checks (install to the home
screen, log in, open a citation, upload as staff).
