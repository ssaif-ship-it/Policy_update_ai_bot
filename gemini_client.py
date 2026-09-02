"""
One shared Gemini client, used by agent.py for answering questions and
by embeddings.py for the PDF semantic index. Both need the same api key
and the same generous timeout, pulling this out stops each module from
building its own client and stops agent.py and embeddings.py from having
to import each other just to share one.
"""

from google import genai
from google.genai import types

import config

# 300 seconds per call. See agent.py for why the timeout is this long,
# the same reasoning applies to embedding calls.
client = genai.Client(
    api_key=config.GEMINI_API_KEY,
    http_options=types.HttpOptions(timeout=300000),
)
