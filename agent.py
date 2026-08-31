import re
from datetime import datetime

from dateutil import parser as date_parser
from google import genai
from google.genai import types

import config
import store

# 45 seconds is plenty now that select_relevant_rows keeps the prompt to a
# bounded subset of the sheet instead of every row, still bounded so a slow
# or unreachable network fails fast instead of hanging the single web
# worker indefinitely.
client = genai.Client(
    api_key=config.GEMINI_API_KEY,
    http_options=types.HttpOptions(timeout=45000),
)

SYSTEM_PROMPT = """You are a policy update assistant for a payments team.
You answer questions using only the entries listed below. They are a
relevant subset pulled from a larger tracked NPCI circular sheet, chosen by
matching your question against the sheet plus the most recently dated
entries, not necessarily the entire sheet.
Each entry may include who it applies to, its applicability status, and
any action items, mention these when they help answer the question.
If the answer is not present in the entries shown, say it does not look
like it is in this subset and suggest asking a more specific question,
do not guess or make anything up.
When you do answer, name the source and include the link as a markdown
link, like [Title](url), never a bare or truncated url.
Format your answer in clean markdown. Use **bold** for the title of each
circular, and when you list more than one entry put each on its own line
as a proper markdown bullet point, starting with a dash, not run together
in one paragraph.
Keep answers short and direct, a few sentences per entry at most."""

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

# How many rows get sent to the model on each question. Matched rows and
# the most recently dated rows are combined, capped here so the prompt
# stays a bounded size no matter how big the sheet grows.
MAX_ROWS_TO_MODEL = 80
RECENT_ROWS_TO_INCLUDE = 40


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


def select_relevant_rows(rows, question):
    """
    Picks a bounded subset of rows to send to the model instead of the
    whole sheet: rows whose text matches a keyword from the question, plus
    the most recently dated rows so "what is new" style questions still
    work, deduplicated and capped at MAX_ROWS_TO_MODEL.
    """
    keywords = _keywords(question)

    matched = []
    if keywords:
        for row in rows:
            text = _row_text(row)
            if any(keyword in text for keyword in keywords):
                matched.append(row)
        matched.sort(key=lambda row: _row_date(row) or datetime.min, reverse=True)

    dated_rows = sorted(rows, key=lambda row: _row_date(row) or datetime.min, reverse=True)
    recent = dated_rows[:RECENT_ROWS_TO_INCLUDE]

    combined = []
    seen = set()
    for row in matched + recent:
        row_id = id(row)
        if row_id in seen:
            continue
        seen.add(row_id)
        combined.append(row)
        if len(combined) >= MAX_ROWS_TO_MODEL:
            break

    return combined


def format_entries(rows):
    lines = []
    for row in rows:
        line = (
            f"Date: {row.get('Date', '')} | "
            f"Source: NPCI | "
            f"Title: {row.get('Title', '')} | "
            f"Link: {row.get('Link', '')} | "
            f"Applicable to: {row.get('Applicable to', '')} | "
            f"Applicability status: {row.get('Applicability status', '')} | "
            f"Action items: {row.get('Action Items', '')} | "
            f"Summary: {row.get('Summary', '')}"
        )
        lines.append(line)
    return "\n".join(lines)


def answer_question(question):
    data = store.load_rows()
    rows = data.get("rows", [])

    if not rows:
        return "The sheet cache is empty right now. Click Refresh now and try again."

    relevant_rows = select_relevant_rows(rows, question)
    entries_text = format_entries(relevant_rows)
    user_prompt = f"Entries:\n{entries_text}\n\nQuestion: {question}"

    try:
        response = client.models.generate_content(
            model=config.GEMINI_MODEL,
            contents=user_prompt,
            config=GENERATION_CONFIG,
        )
        return response.text
    except Exception as error:
        print(f"Gemini API call failed: {error}")
        return "Something went wrong answering that just now, please try again in a moment."
