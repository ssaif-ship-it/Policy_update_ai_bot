"""
Thin wrapper around Gemini's embedding endpoint. Kept separate from
agent.py's own retry loop around generate_content, an embedding call and
a generate_content call are different requests against what is, as far
as we actually know, a different daily quota bucket, so a failure in one
should not be read as a failure of the other.
"""

import time

from google.genai import errors as genai_errors
from google.genai import types

from gemini_client import client

# gemini-embedding-001 is Google's current general purpose embedding
# model. output_dimensionality trims its native size down to keep
# pdf_index.json smaller, 768 is one of the officially supported
# truncated sizes for this model.
EMBEDDING_MODEL = "gemini-embedding-001"
EMBEDDING_DIMENSIONS = 768

# task_type tells the model which side of a search this text is on, the
# same model produces slightly different vectors for "this is a document
# to be found" versus "this is a query trying to find something," using
# the matching type on each side is what actually makes retrieval work
# well instead of just roughly.
DOCUMENT_TASK_TYPE = "RETRIEVAL_DOCUMENT"
QUERY_TASK_TYPE = "RETRIEVAL_QUERY"

RETRYABLE_STATUS_CODES = {429, 500, 503}
RETRY_DELAYS_SECONDS = (2, 5, 10)

# How many chunks go into one embed_content call while building the
# index. Batching cuts the number of requests way down, one call per 20
# chunks instead of one call per chunk, without making any single call
# so big it risks timing out.
BATCH_SIZE = 20


def _call_with_retry(fn):
    delays = iter(RETRY_DELAYS_SECONDS)
    while True:
        try:
            return fn()
        except genai_errors.APIError as error:
            delay = next(delays, None)
            if getattr(error, "code", None) not in RETRYABLE_STATUS_CODES or delay is None:
                raise
            print(f"Embedding call got {error.code}, retrying in {delay} seconds")
            time.sleep(delay)


def _embed(texts, task_type):
    embed_config = types.EmbedContentConfig(
        task_type=task_type,
        output_dimensionality=EMBEDDING_DIMENSIONS,
    )
    response = _call_with_retry(
        lambda: client.models.embed_content(model=EMBEDDING_MODEL, contents=texts, config=embed_config)
    )
    return [list(embedding.values) for embedding in response.embeddings]


def embed_documents(texts):
    """
    Embeds a list of PDF chunks for storing in the index. Batched, since
    build_pdf_index.py may be embedding a few thousand chunks in one run
    across the whole sheet.
    """
    vectors = []
    for start in range(0, len(texts), BATCH_SIZE):
        batch = texts[start:start + BATCH_SIZE]
        vectors.extend(_embed(batch, DOCUMENT_TASK_TYPE))
    return vectors


def embed_query(question):
    """
    Embeds one question at ask time, so pdf_search.py can compare it
    against the chunk vectors already sitting in pdf_index.json.
    """
    return _embed([question], QUERY_TASK_TYPE)[0]
