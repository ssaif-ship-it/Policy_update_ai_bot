"""
Run this by hand, python build_pdf_index.py, whenever the linked circular
PDFs need indexing for the first time, or after enough of them have
changed to matter. It is not part of the automatic twice daily refresh on
purpose, extracting and embedding a PDF costs real Gemini API calls, and
most circulars never change once they are issued, so re-running this on
a schedule would just re-embed hundreds of files that have not moved.

What it does, for every row whose Link cell is a real Drive url:
  1. Reads that file's current modifiedTime from Drive.
  2. If pdf_index.json already has this link indexed at that same
     modifiedTime, skips it entirely, no download, no re-embedding.
  3. Otherwise downloads the PDF and extracts its text. Most circulars
     in this tracker turn out to be scanned pages with no real text
     layer, so a PDF that comes back empty from a direct read falls
     back to OCR automatically, actually reading the page images. Runs
     locally, no API call, so it does not touch any Gemini quota.
  4. Splits whatever text it got into overlapping chunks and embeds
     each with Gemini.

pdf_index.json is saved after every file that gets newly indexed, not
just once at the end, so killing this partway through, a quota wall, a
closed laptop lid, Ctrl-C, whatever, only loses the one file in
progress, not everything indexed so far. Running it again afterward
picks up where it left off, already indexed files are skipped by the
modifiedTime check above.

Needs Drive read access on top of the existing Sheets scope. If this
fails with an insufficient scope or permission error, run
python authorize.py again first, that opens a browser to re-consent with
both scopes.

pdf_index.json is meant to be committed to git afterward, same as any
other source file, see pdf_store.py for why.
"""

import embeddings
import pdf_index
import pdf_store
import store
from refresh import refresh_cache


def _looks_like_pdf(metadata):
    return metadata.get("mimeType") == "application/pdf"


def main():
    print("Refreshing the sheet cache first, so this indexes against the current rows.")
    row_count = refresh_cache()
    if row_count is None:
        print("Sheet refresh failed, indexing against whatever cache is already on disk.")

    data = store.load_rows()
    rows = data.get("rows", [])

    drive_rows = []
    for row in rows:
        link = (row.get("Link") or "").strip()
        if not link.lower().startswith(("http://", "https://")):
            continue
        file_id = pdf_index.extract_drive_file_id(link)
        if file_id:
            drive_rows.append((link, file_id, row))

    print(f"{len(drive_rows)} rows have a Drive link out of {len(rows)} total rows.")

    if not drive_rows:
        print("Nothing to index.")
        return

    service = pdf_index.get_drive_service()

    index = pdf_store.load_index()
    files = index.setdefault("files", {})

    indexed = 0
    skipped_unchanged = 0
    skipped_not_pdf = 0
    failed = 0
    ocr_used = 0

    try:
        for position, (link, file_id, row) in enumerate(drive_rows, start=1):
            title = row.get("Title", "") or file_id
            progress = f"[{position}/{len(drive_rows)}]"

            try:
                metadata = pdf_index.get_file_metadata(service, file_id)
            except Exception as error:
                print(f"{progress} Could not read Drive metadata for {title}: {error}")
                failed += 1
                continue

            if not _looks_like_pdf(metadata):
                skipped_not_pdf += 1
                continue

            modified_time = metadata.get("modifiedTime")
            existing = files.get(link)
            if existing and existing.get("modified_time") == modified_time:
                skipped_unchanged += 1
                continue

            try:
                pdf_bytes = pdf_index.download_pdf_bytes(service, file_id)
                text = pdf_index.extract_pdf_text(pdf_bytes)
            except Exception as error:
                print(f"{progress} Could not read the PDF for {title}: {error}")
                failed += 1
                continue

            if not text.strip():
                try:
                    text = pdf_index.ocr_pdf_text(pdf_bytes)
                except Exception as error:
                    print(f"{progress} Could not OCR the PDF for {title}: {error}")
                    failed += 1
                    continue
                if text.strip():
                    ocr_used += 1
                    print(f"{progress} {title}, no text layer, recovered {len(text)} characters with OCR.")

            if not text.strip():
                print(f"{progress} {title}, no extractable text even after OCR, likely a blank or unreadable scan, skipping.")
                failed += 1
                continue

            chunks = pdf_index.chunk_text(text)

            try:
                vectors = embeddings.embed_documents(chunks)
            except Exception as error:
                print(f"{progress} Could not embed {title}: {error}")
                failed += 1
                continue

            files[link] = {
                "title": title,
                "modified_time": modified_time,
                "chunks": [
                    {"text": chunk_text, "embedding": vector}
                    for chunk_text, vector in zip(chunks, vectors)
                ],
            }
            indexed += 1

            # Saved right away, not batched up for later, so a crash or
            # a quota wall on file 201 of 300 does not throw away the
            # 200 already embedded ahead of it.
            index["files"] = files
            pdf_store.save_index(index)
            print(f"{progress} Indexed {title}, {len(chunks)} chunks, saved.")

    except KeyboardInterrupt:
        print(
            f"\nStopped early. {indexed} newly indexed ({ocr_used} of those needed OCR) "
            f"and already saved to pdf_index.json, run this again later to pick up where "
            f"it left off."
        )
        return

    print(
        f"Done. {indexed} newly indexed ({ocr_used} of those needed OCR), "
        f"{skipped_unchanged} unchanged and skipped, {skipped_not_pdf} not a PDF, "
        f"{failed} failed. pdf_index.json now covers {len(files)} files, commit and push it."
    )


if __name__ == "__main__":
    main()
