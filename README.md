# Policy Update Assistant

A small web app that answers questions using a single tracked Google
Sheet of policy updates from sources like NPCI and RBI. Open the page,
type a question, get an answer with the source. It refreshes twice a
day and runs continuously without you needing to check on it.

See the enclosed Setup Guide document for full instructions written out
in plain, readable form. This file is the short technical version kept
alongside the code, standard practice for a project like this.

## Why a web app instead of Slack

Some workspaces don't allow installing new Slack apps, which is common
in managed corporate workspaces. A plain web page needs no workspace
approval, no admin sign off, just a URL. It also happens to unlock a
genuinely free hosting tier, since Render only excludes background
workers from its free plan, not regular web apps.

## Why OAuth instead of a service account

The usual approach here is a Google Cloud service account with its own
JSON key, shared onto the sheet. That does not work when the Workspace
sharing settings only allow cashfree.com addresses, since a service
account's email is never a cashfree.com address. Instead, the app signs
in once as a real cashfree.com Google account that already has view
access to the sheet, using OAuth. Run `python authorize.py` once on a
machine with a browser to link that account, it saves a token file that
the app then uses and refreshes on its own from then on.

## What the sheet should look like

The tracking sheet is the NPCI Circular Tracker, on the tab named
`UPI Circulars`. Row 1 there is a title banner, not a header, so the
real header row is row 2 and data starts at row 3, which is why
`SHEET_RANGE` is set to `UPI Circulars!A2:L` rather than starting at
row 1.

The assistant reads these columns from that header row:

| Date | Title | Link | Applicable to | Applicability status | Action Items | Summary |
|------|-------|------|---------------|-----------------------|---------------|---------|

The sheet also has `Sl. No.`, `Ref. No.`, `SPOCs`, `Status`, and
`reasons` columns, these are not currently read by the assistant.
Source is not a column, it is fixed to NPCI in code since this tab
only ever tracks NPCI circulars.

## Two plans, same code

**Free plan, for the demo.** Render's free web service plan, no card,
no time limit. The only tradeoff, it goes to sleep after about 15
minutes with no visits, and takes roughly 30 seconds to wake back up on
the next question.

**Starter plan, once approved.** About $7 a month, stays awake all the
time, no wake up delay. Same `render.yaml`, just change the plan in
Render's dashboard, nothing about the code changes.

## Searching inside the linked PDFs too

Most answers come from the sheet's own Title, Applicable to, Action
Items, and Summary columns. Some things a person asks about are only
written inside the linked PDF itself, never typed into the sheet, an
exact limit buried in a table on page four, say. build_pdf_index.py
handles that separately from the everyday app:

1. It downloads every row's linked Drive PDF, extracts its text, splits
   it into overlapping chunks, and embeds each chunk with Gemini, then
   writes the result to `pdf_index.json`.
2. That file is committed to the repo like any other source file, not
   regenerated automatically. Embedding a few hundred PDFs costs real
   Gemini API calls, and a circular's PDF almost never changes once it
   is issued, so rebuilding this on a schedule would just re-embed files
   that have not moved for no reason. Run it by hand after enough new
   circulars pile up, `python build_pdf_index.py`, then commit and push
   `pdf_index.json`, same as any other change.
3. At ask time, agent.py embeds the question itself, one small live call
   per question, and compares it against the chunks already sitting in
   `pdf_index.json`. The closest matching excerpts go in alongside the
   sheet's own fields as extra source material, on top of the existing
   keyword and recency search, not instead of it. If `pdf_index.json`
   does not exist yet, or a lookup against it fails for any reason, the
   app quietly falls back to exactly the keyword based search it already
   had, this layer is additive and never blocks an answer.

This needs Drive read access on top of the existing Sheets scope. If
`token.json` was created before this feature was added, run
`python authorize.py` again to re-consent with both scopes, that opens a
browser. `build_pdf_index.py` will otherwise fail with an insufficient
scope error the first time it runs.

### Keeping the index in sync automatically

The sheet's own fields already refresh twice a day on their own. The PDF
index does not, on purpose, see above, so a circular added between two
manual runs of `build_pdf_index.py` would only be found through the
sheet's fields, not its PDF, until someone reindexes by hand.

`.github/workflows/build-pdf-index.yml` closes that gap. It runs
`build_pdf_index.py` once a day on GitHub's own servers (also runnable
any time from the Actions tab, Run workflow), and only commits and
pushes `pdf_index.json` if that run actually changed something, most
days it changes nothing and pushes nothing. A push to `pdf_index.json`
is a push to `main` like any other, so Render's existing auto deploy
picks it up the same way it would a code change.

Run the first, heavy build yourself locally first, `python
build_pdf_index.py`, so you can watch it and catch any real problems
directly rather than through Action logs covering a few hundred files at
once. Once that first `pdf_index.json` is committed, the scheduled job
only ever has new or changed circulars left to do.

To turn the workflow on, add these under the repo's Settings, Secrets
and variables, Actions:

- `GEMINI_API_KEY`, the same key used everywhere else in this project.
- `SHEET_ID`, the tracking sheet's ID.
- `GOOGLE_OAUTH_TOKEN_JSON`, the entire contents of your local
  `token.json`, the same file described in the Render deploy steps
  below, pasted in as one secret rather than uploaded as a file.

The workflow file already installs Tesseract on GitHub's own runner for
you (`apt-get install tesseract-ocr`), that step is only needed on your
own machine when you run `build_pdf_index.py` by hand.

Also check Settings, Actions, General, Workflow permissions is set to
Read and write permissions, GitHub's default is often read only, and the
workflow cannot push its own commits without this.

## What you need

1. A Google Cloud OAuth client of type Desktop app, and one real
   cashfree.com Google account that already has view access to the
   tracking sheet.
2. A Gemini API key from aistudio.google.com, free, no card.
3. This project pushed to a GitHub repository.
4. If you plan to run `build_pdf_index.py`, the Tesseract binary
   installed on that machine, `brew install tesseract` on a Mac, used
   to OCR the scanned circulars, see Known Limits below.

## Deploying to Render

1. Push this project to a GitHub repository.
2. In Render, New, then Blueprint, point it at your repo. It reads
   `render.yaml` and creates a web service called
   `policy-update-assistant` on the free plan.
3. Fill in the secret environment variables Render asks for: `SHEET_ID`
   and `GEMINI_API_KEY`.
4. Run `python authorize.py` locally first if you have not already,
   it saves a `token.json` file in the project folder. Open that file
   and copy its entire contents, then in the service's Environment
   tab, scroll down to Secret Files, add one named `token.json`, and
   paste the contents in. Render mounts it at `/etc/secrets/token.json`,
   the same path `render.yaml` already points `GOOGLE_OAUTH_TOKEN_FILE`
   at, so no other config is needed. Render mounts Secret Files read
   only, the app already handles that, it just refreshes the access
   token in memory on each restart instead of writing back to disk.
5. Deploy. Render gives you a URL, that's the page to share.

Full walkthrough is in the Setup Guide document.

## Testing locally before deploying

1. Copy `.env.example` to `.env` and fill in your values.
2. `pip install -r requirements.txt`
3. `python authorize.py`, sign in with a cashfree.com account that
   already has view access to the sheet, this saves `token.json`.
4. `python app.py`
5. Open `http://localhost:5000`

## Known limits of this proof of concept

- Only one sheet is supported. Adding more means pulling each one in
  `sheets_client.py` and merging the rows before caching.
- The model does not see every row on every question anymore. A first
  pass sends a small subset, about 60 rows, matched by keyword plus the
  most recently dated rows. If the model reports the answer was not in
  that subset, agent.py automatically retries once with a wider pass,
  about 150 rows. A question that names a specific year skips both of
  those and pulls every row from that year directly, and a question
  asking for real breadth ("the entire history of", "everything ever")
  goes straight to a wide keyword only pass. This is still mostly a
  keyword match, but see "Searching inside the linked PDFs too" above,
  a real embeddings based semantic pass now runs alongside it and gets
  first pick of the row budget, specifically to catch what pure keyword
  matching still misses.
- Matched rows are ranked by how many of the question's keywords they
  actually share, not just by date. A common word like "upi" matches
  almost every row, so without that ranking a rare, specific detail (a
  particular MCC number, say) could get pushed out of the row budget by
  hundreds of newer rows that only share that one generic word. Recency
  is still used, but only to break ties between rows with the same
  number of matching keywords.
- A circular's action items are sometimes spread across several sheet
  rows, only the first carries a Title and Date, the rest are
  continuation rows. get_sheet_rows() now folds those back into the
  titled row above them, so the whole circular is one entry again
  instead of several headless fragments the search could lose track of.
- Links without a summary are not read by the bot, only the title and
  link are known for that row.
- Almost every row in the sheet has a real link in the Link column, most
  of them as a Google Drive smart chip (the small file icon next to the
  name, not plain underlined text), a few as an ordinary hyperlink. Both
  are invisible to a CSV export and to the plain values().get() call the
  app first used to read the sheet with, that endpoint only ever returns
  the displayed file name, silently dropping the actual link either way.
  sheets_client.py now reads the sheet's richer cell data instead, and
  checks chip links, plain hyperlinks, and a HYPERLINK() formula's link,
  in that order, so whichever one a row actually uses is what the
  assistant sees and turns into a clickable markdown link. A row still
  shows up as a plain, unlinked title only when its file name genuinely
  has none of these attached, or its Link cell is blank.
- Every answer includes a collapsed "Searched N entries" list underneath
  it, showing exactly which rows from the sheet that question was run
  against, title and date for each. This is meant for checking the
  bot's work, not for reading every time.
- Gemini's free tier occasionally returns a 503, "this model is
  currently experiencing high demand", or a similar 429 or 500, when
  Google's own service is under load, this is on their end, not a bug in
  this app. agent.py now retries a call automatically up to three times,
  waiting a few seconds longer each time, before giving up and showing
  the person the generic error message. A 504 deadline exceeded is a
  different case, that one can mean either this app's own client gave up
  waiting or Google's backend itself ran out of time on a slow request,
  there is no reliable way to tell which from the error alone.
- The free tier also caps gemini-3.6-flash at a small, fixed number of
  requests per day, 20 a day as of the quota error this was built
  against, not per minute. A question can use one or two of those (the
  adaptive widen retry), so this runs out fast under real use. Once it
  is gone for the day, retrying does nothing, it is not a transient
  fault, agent.py now recognises this specific error and tells the
  person plainly instead of the generic "try again in a moment" message.
  It resets on its own, usually around midnight Pacific time, the actual
  fix for a team using this daily is turning on billing for the Gemini
  API key in AI Studio, which lifts this cap by a lot.
- On the free plan, the first question after a period of inactivity
  takes longer while the service wakes up.
- The PDF semantic index only knows what it knew the last time someone
  ran `python build_pdf_index.py` and pushed the result, a circular
  added or changed on the sheet after that will not be found inside its
  PDF, only through the sheet's own fields, until the index is rebuilt.
- Most circulars in this tracker turned out to be scanned pages, a
  photographed or printed page saved as a PDF, with no actual text
  layer for pypdf to read directly. build_pdf_index.py now falls back
  to OCR automatically when a direct read comes back empty, rendering
  each page and running Tesseract on it, entirely locally, no API call
  and no effect on any Gemini quota. This needs the Tesseract binary
  itself installed on whatever machine runs build_pdf_index.py, `brew
  install tesseract` on a Mac, the pytesseract package alone is only a
  thin wrapper around that binary, not an OCR engine by itself. Only a
  genuinely blank or unreadable scan still gets logged as failed after
  this.
- Gemini's exact daily quota for the embedding model, separate from the
  20 a day generation cap described above, has not been confirmed
  against a real quota error the way that one was, it is assumed to be
  higher since embeddings are a different model with their own bucket.
  If that assumption turns out wrong, the app still keeps answering
  questions, this layer just quietly stops contributing until the quota
  resets.
