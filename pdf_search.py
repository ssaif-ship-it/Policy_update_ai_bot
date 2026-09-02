"""
Answers "which chunks of which linked PDFs are closest to this
question," using cosine similarity against the embeddings already sitting
in pdf_index.json. This module never talks to Drive and never downloads
a PDF, build_pdf_index.py already did that offline, this only reads what
it wrote and embeds the incoming question to compare against it.
"""

import numpy as np

import embeddings
import pdf_store


def index_available():
    return pdf_store.index_exists()


def top_chunk_hits(question, max_hits):
    """
    Returns up to max_hits chunks, at most one per distinct PDF link,
    ranked by cosine similarity to the question, highest first. Returns
    an empty list rather than raising when there is no index built yet,
    agent.py treats an empty list here as simply nothing to add on top of
    the existing keyword search, not a reason to fail the question.
    """
    index = pdf_store.load_index()
    files = index.get("files", {})
    if not files:
        return []

    all_chunks = []
    for link, file_entry in files.items():
        for chunk in file_entry.get("chunks", []):
            if chunk.get("embedding"):
                all_chunks.append((link, chunk))

    if not all_chunks:
        return []

    vectors = np.array([chunk["embedding"] for _, chunk in all_chunks], dtype="float32")
    vector_norms = np.linalg.norm(vectors, axis=1)
    vector_norms[vector_norms == 0] = 1e-8

    query_vector = np.array(embeddings.embed_query(question), dtype="float32")
    query_norm = np.linalg.norm(query_vector)
    if query_norm == 0:
        return []

    similarities = (vectors @ query_vector) / (vector_norms * query_norm)

    best_per_link = {}
    for (link, chunk), score in zip(all_chunks, similarities):
        score = float(score)
        current = best_per_link.get(link)
        if current is None or score > current["score"]:
            best_per_link[link] = {"link": link, "score": score, "text": chunk["text"]}

    ranked = sorted(best_per_link.values(), key=lambda hit: hit["score"], reverse=True)
    return ranked[:max_hits]
