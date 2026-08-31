from google import genai
from google.genai import types

import config
import store

# A 45 second cap on each call, long enough for the full sheet's worth of
# entries to get processed, still bounded so a slow or unreachable network
# fails fast instead of hanging the single web worker indefinitely.
client = genai.Client(
    api_key=config.GEMINI_API_KEY,
    http_options=types.HttpOptions(timeout=45000),
)

SYSTEM_PROMPT = """You are a policy update assistant for a payments team.
You answer questions using only the entries listed below, which come from a
tracked NPCI circular sheet. Each entry may include who it applies to, its
applicability status, and any action items, mention these when they help
answer the question.
If the answer is not present in the entries, say it is not in the sheet yet,
do not guess or make anything up.
When you do answer, name the source and include the link as a markdown
link, like [Title](url), never a bare or truncated url.
Format your answer in clean markdown. Use **bold** for the title of each
circular, and when you list more than one entry put each on its own line
as a proper markdown bullet point, starting with a dash, not run together
in one paragraph.
Keep answers short and direct, a few sentences per entry at most."""

GENERATION_CONFIG = types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT)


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

    entries_text = format_entries(rows)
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
