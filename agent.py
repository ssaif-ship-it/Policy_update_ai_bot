import re
import time
from datetime import datetime

from dateutil import parser as date_parser
from google.genai import errors as genai_errors
from google.genai import types

import config
import pdf_search
import store
from gemini_client import client

# The model says this, and nothing else, when the entries it was given do
# not contain the answer. answer_question watches for it to decide whether
# to widen the search and try again.
NOT_FOUND_MARKER = "NOT_FOUND_IN_SUBSET"

SYSTEM_PROMPT = f"""You are a policy update assistant for a payments team,
answering like a colleague who actually read the circular, not a search
index handing back raw fields.
You answer questions using only the entries listed below. They are a
subset pulled from a larger tracked NPCI circular sheet, not necessarily
the entire sheet.
If the entries shown do not contain enough information to answer, respond
with exactly this single line and nothing else: {NOT_FOUND_MARKER}
Do not guess or make anything up when the answer is not present.

For each relevant entry, explain in your own words what the circular
actually changed or requires, drawing on its summary and action items as
your source material. Do not just restate the field labels, "Applicable
to:", "Applicability status:", "Action items:", as their own bullet
points, weave who it applies to and its status into the explanation only
where that changes what the reader needs to know. If a field is empty or
says N/A, leave it out of the answer entirely rather than naming it as
empty or not specified.

Each entry either gives a Link starting with http, or a Reference file
name with no working link on file, or no link at all. Only when a real
Link starting with http is given, name the source and wrap it as a
markdown link, like [Title](url), never a bare or truncated url. When an
entry only gives a Reference file name, or no link at all, name the
circular by its title alone, plain text, no brackets or parentheses
around it, and do not invent a url for it.

Some entries also include a line labelled "Relevant excerpt from the
linked PDF," a passage pulled directly out of that circular's own
document rather than typed into the sheet. Treat it as real source
material too, the exact number or clause a question is asking about is
sometimes only there, not in the summary above it.

Format your answer in clean markdown. Use **bold** for the title of each
circular. When there is more than one relevant entry, give each its own
markdown bullet point, starting with a dash, the explanation follows
right after the title, not run together with other entries in one
paragraph.

Keep it tight, two or three sentences of real explanation per entry, not
a checklist of fields."""

GENERATION_CONFIG = types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT)

# Common words that are not useful for matching a question against the
# sheet, kept short on purpose, this is a simple keyword filter, not real
# search.
STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "were", "in", "on", "at", "to",
    "for", "of", "and", "or", "this", "that", "any", "new", "update",
    "updates", "about", "what", "when", "which", "with", "from", "has",
    "have", "did", "do", "does", "recent", "recently", "week", "month",
    "year", "please", "tell", "me", "us", "there", "been",
}

# A question that says one of these is not asking "what's new", it wants
# breadth, so it skips the recency bias entirely and goes straight to a
# wide keyword only pass.
BROAD_HISTORY_PHRASES = (
    "ever", "all time", "entire history", "full history", "since inception",
    "everything", "complete list", "history of", "all updates", "all circulars",
)

FOUR_DIGIT_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")

# Row budgets. The first pass is small on purpose, most questions get
# answered from it. It only widens when the model itself reports the
# answer was not in that smaller subset, or when the question points at a
# specific year or asks for real breadth.
FIRST_PASS_ROWS = 60
WIDE_PASS_ROWS = 150
YEAR_MATCH_HARD_CAP = 200

# How many PDF chunks the semantic pass pulls in, at most one per
# distinct file, before keyword matching and recency fill in the rest of
# whatever row budget is left. Kept smaller than FIRST_PASS_ROWS on
# purpose, this is meant to surface a handful of the most specific
# matches, not replace the row budget on its own.
SEMANTIC_TOP_K = 12


def _keywords(text):
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {word for word in words if word not in STOPWORDS and len(word) > 2}


def _row_text(row):
    return " ".join(
        [
            row.get("Title", ""),
            row.get("Applicable to", ""),
            row.get("Applicability status", ""),
            row.get("Action Items", ""),
            row.get("Summary", ""),
        ]
    ).lower()


def _row_date(row):
    raw = (row.get("Date") or "").strip()
    if not raw:
        return None
    try:
        return date_parser.parse(raw, fuzzy=True)
    except (ValueError, OverflowError):
        return None


def _question_years(question):
    """
    Years explicitly named in the question, either as digits (2019, 2024)
    or as "this year" / "last year" relative to today. An empty result
    means the question did not point at a specific year.
    """
    years = {int(year) for year in FOUR_DIGIT_YEAR.findall(question)}
    lowered = question.lower()
    now_year = datetime.now().year
    if "this year" in lowered:
        years.add(now_year)
    if "last year" in lowered:
        years.add(now_year - 1)
    return years


def _wants_broad_history(question):
    lowered = question.lower()
    return any(phrase in lowered for phrase in BROAD_HISTORY_PHRASES)


def _rows_in_years(rows, years):
    matches = []
    for row in rows:
        row_date = _row_date(row)
        if row_date and row_date.year in years:
            matches.append(row)
    matches.sort(key=lambda row: _row_date(row) or datetime.min, reverse=True)
    return matches


def _match_score(row, keywords):
    """
    How many of the question's keywords show up in this row, not just
    whether at least one does. "upi" alone matches almost every row in
    this sheet, so treating any single match the same as several is how
    a specific detail (a particular MCC number, say) ends up ranked no
    differently than hundreds of rows that only happen to mention UPI.
    """
    text = _row_text(row)
    return sum(1 for keyword in keywords if keyword in text)


def _row_key(row):
    """
    A stable identity for a row that survives being copied, which the
    semantic pass does, it annotates a copy of a row with the PDF excerpt
    that matched rather than mutating the shared sheet cache. id() would
    treat that copy as a different row and let the same circular show up
    twice, once with an excerpt and once without.
    """
    link = (row.get("Link") or "").strip()
    if link:
        return link
    return (row.get("Title", ""), row.get("Date", ""))


def select_relevant_rows(rows, question, max_rows, include_recent=True, semantic_rows=None):
    """
    Picks a bounded subset of rows to send to the model instead of the
    whole sheet. semantic_rows, when given, are rows the PDF semantic
    search matched on meaning rather than shared words, annotated with
    the actual excerpt that matched, and go in first. After that, rows
    are ranked by how many of the question's keywords they actually
    match, most keywords in common first, with recency only breaking ties
    between rows that match the same number. Without that ranking, an old
    row matching several specific keywords could lose out to hundreds of
    newer rows that only match one generic word. If there is still room
    after that and include_recent is set, it is backfilled with the most
    recently dated rows so "what is new" style questions still work
    without a specific keyword to match on.
    """
    keywords = _keywords(question)
    matched = []
    if keywords:
        scored = [(row, _match_score(row, keywords)) for row in rows]
        scored = [(row, score) for row, score in scored if score > 0]
        scored.sort(key=lambda pair: (pair[1], _row_date(pair[0]) or datetime.min), reverse=True)
        matched = [row for row, score in scored]

    combined = []
    seen = set()

    def add(row):
        key = _row_key(row)
        if key not in seen and len(combined) < max_rows:
            seen.add(key)
            combined.append(row)

    for row in (semantic_rows or []):
        add(row)

    for row in matched:
        add(row)

    if include_recent and len(combined) < max_rows:
        dated_rows = sorted(rows, key=lambda row: _row_date(row) or datetime.min, reverse=True)
        for row in dated_rows:
            add(row)

    return combined


def _get_semantic_rows(question, rows):
    """
    Runs the PDF semantic search and maps its hits back onto the current
    sheet rows, each returned as a copy carrying the specific excerpt
    that matched. Any failure here, no index built yet, a network hiccup,
    an embedding quota issue, is swallowed and logged rather than raised,
    this pass is an addition on top of keyword search, not a
    replacement, so losing it should never be the reason a question fails
    to get answered.
    """
    try:
        hits = pdf_search.top_chunk_hits(question, SEMANTIC_TOP_K)
    except Exception as error:
        print(f"PDF semantic search skipped, {error}")
        return []

    if not hits:
        return []

    by_link = {row.get("Link", ""): row for row in rows if row.get("Link")}
    semantic_rows = []
    for hit in hits:
        row = by_link.get(hit["link"])
        if not row:
            continue
        row_copy = dict(row)
        row_copy["_pdf_excerpt"] = hit["text"]
        row_copy["_pdf_score"] = hit["score"]
        semantic_rows.append(row_copy)
    return semantic_rows


def _link_line(row):
    """
    Most rows in the real sheet only have a bare file name in the Link
    column, not a working url, someone typed a name for their own local
    copy rather than pasting the page's actual address. A markdown link
    built from that just shows up as broken looking bracket text that
    goes nowhere when clicked. So only a value that actually starts with
    http is ever handed to the model as a Link, everything else is
    labelled as a reference file name instead, and the system prompt
    tells the model not to wrap that in link syntax.
    """
    value = (row.get("Link") or "").strip()
    if value.lower().startswith(("http://", "https://")):
        return f"Link: {value}"
    if value:
        return f"Reference file, no working link on file: {value}"
    return "Link: none on file"


def _pdf_excerpt_line(row):
    excerpt = (row.get("_pdf_excerpt") or "").strip()
    if not excerpt:
        return None
    return f"Relevant excerpt from the linked PDF: {excerpt}"


def format_entries(rows):
    lines = []
    for row in rows:
        parts = [
            f"Date: {row.get('Date', '')}",
            "Source: NPCI",
            f"Title: {row.get('Title', '')}",
            _link_line(row),
            f"Applicable to: {row.get('Applicable to', '')}",
            f"Applicability status: {row.get('Applicability status', '')}",
            f"Action items: {row.get('Action Items', '')}",
            f"Summary: {row.get('Summary', '')}",
        ]
        excerpt_line = _pdf_excerpt_line(row)
        if excerpt_line:
            parts.append(excerpt_line)
        lines.append(" | ".join(parts))
    return "\n".join(lines)


# Codes worth a short wait and a retry rather than failing the question
# outright. 503 is Gemini itself saying it is overloaded right now ("high
# demand, try again later"), 429 is a rate limit, 500 is a generic server
# side fault. None of these mean the request itself was wrong, so a
# second try a few seconds later often just succeeds.
RETRYABLE_STATUS_CODES = {429, 500, 503}
RETRY_DELAYS_SECONDS = (2, 5, 10)


class DailyQuotaExhausted(Exception):
    """
    Gemini's free tier caps this model at a small, fixed number of
    requests per day, not per minute (20 a day, as of the error that led
    to this). Once that is used up, no short wait and retry brings it
    back, only time (it resets daily) or turning on billing does, so this
    gets its own honest message instead of the generic "try again in a
    moment" one, which would just be wrong for this specific case.
    """


def _is_daily_quota_error(error):
    text = getattr(error, "message", None) or str(error)
    return "PerDay" in text or "free_tier_requests" in text


def _ask_gemini(question, rows):
    entries_text = format_entries(rows)
    user_prompt = f"Entries:\n{entries_text}\n\nQuestion: {question}"

    delays = iter(RETRY_DELAYS_SECONDS)
    while True:
        try:
            response = client.models.generate_content(
                model=config.GEMINI_MODEL,
                contents=user_prompt,
                config=GENERATION_CONFIG,
            )
            return response.text
        except genai_errors.APIError as error:
            if error.code == 429 and _is_daily_quota_error(error):
                raise DailyQuotaExhausted(str(error)) from error
            delay = next(delays, None)
            if getattr(error, "code", None) not in RETRYABLE_STATUS_CODES or delay is None:
                # Either a permanent kind of failure (a bad key, a bad
                # request), or the retries are used up, either way let it
                # bubble up to answer_question's own except block.
                raise
            print(f"Gemini call got {error.code}, retrying in {delay} seconds")
            time.sleep(delay)


def _as_searched(rows):
    """
    A trimmed, JSON friendly view of whatever subset actually went to the
    model, just enough for the page to show the person what was searched,
    title and date, plus whether that row got in because a PDF excerpt
    matched the question rather than the sheet's own fields.
    """
    return [
        {
            "title": row.get("Title", ""),
            "date": row.get("Date", ""),
            "pdf_matched": bool(row.get("_pdf_excerpt")),
        }
        for row in rows
    ]


def answer_question(question):
    """
    Returns a tuple, the answer text, and the list of rows that subset was
    drawn from, so the page can show what was actually searched alongside
    the answer.
    """
    data = store.load_rows()
    rows = data.get("rows", [])

    if not rows:
        return "The sheet cache is empty right now. Click Refresh now and try again.", []

    try:
        # One embedding call for the question, reused across every pass
        # below, rather than re-embedding the same question again if the
        # search has to widen.
        semantic_rows = _get_semantic_rows(question, rows)

        years = _question_years(question)

        if years:
            # A specific year was named, that is a different kind of
            # question than "what's new", pull everything from those
            # years directly instead of leaning on recency or keywords.
            candidate_rows = _rows_in_years(rows, years)[:YEAR_MATCH_HARD_CAP]
            if not candidate_rows:
                candidate_rows = select_relevant_rows(rows, question, FIRST_PASS_ROWS, semantic_rows=semantic_rows)
            answer = _ask_gemini(question, candidate_rows)
            used_rows = candidate_rows

        elif _wants_broad_history(question):
            # Wants breadth, not "what's new", so skip the recency bias
            # and just take as many keyword matches as the wide budget
            # allows.
            candidate_rows = select_relevant_rows(rows, question, WIDE_PASS_ROWS, include_recent=False, semantic_rows=semantic_rows)
            if not candidate_rows:
                candidate_rows = select_relevant_rows(rows, question, WIDE_PASS_ROWS, semantic_rows=semantic_rows)
            answer = _ask_gemini(question, candidate_rows)
            used_rows = candidate_rows

        else:
            first_pass = select_relevant_rows(rows, question, FIRST_PASS_ROWS, semantic_rows=semantic_rows)
            answer = _ask_gemini(question, first_pass)
            used_rows = first_pass

            if answer.strip().startswith(NOT_FOUND_MARKER) and len(rows) > len(first_pass):
                wider_pass = select_relevant_rows(rows, question, WIDE_PASS_ROWS, semantic_rows=semantic_rows)
                if len(wider_pass) > len(first_pass):
                    answer = _ask_gemini(question, wider_pass)
                    used_rows = wider_pass

        searched = _as_searched(used_rows)

        if answer.strip().startswith(NOT_FOUND_MARKER):
            return "I could not find that in the tracked sheet, even after widening the search, it may not be logged yet.", searched

        return answer, searched

    except DailyQuotaExhausted:
        print("Gemini's free tier daily request limit for this model is used up for today")
        return (
            "Today's free Gemini quota for this model is used up, this is "
            "not a bug in the app, Google caps the free tier at a small "
            "number of requests per day. It usually resets around "
            "midnight Pacific time, or turning on billing for the Gemini "
            "API key raises this limit by a lot.",
            [],
        )

    except Exception as error:
        print(f"Gemini API call failed: {error}")
        return "Something went wrong answering that just now, please try again in a moment.", []
