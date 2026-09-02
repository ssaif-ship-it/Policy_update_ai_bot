"""
Everything to do with turning one Drive hosted PDF into plain text and
then into overlapping chunks. This module only touches Drive and PDF
bytes, it never talks to Gemini, embeddings.py owns that half, and
build_pdf_index.py is the only thing that calls this module directly.
"""

import io
import re

import pypdfium2 as pdfium
import pytesseract
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from pypdf import PdfReader

import sheets_client

# A sheet's Link cell can be any of a few different Drive url shapes,
# depending on how the file was originally shared, this covers the ones
# actually seen in the tracker: /file/d/<id>/view, /open?id=<id>, and a
# bare ?id=<id> query param.
DRIVE_ID_PATTERNS = [
    re.compile(r"/file/d/([a-zA-Z0-9_-]{10,})"),
    re.compile(r"/open\?id=([a-zA-Z0-9_-]{10,})"),
    re.compile(r"[?&]id=([a-zA-Z0-9_-]{10,})"),
]

# Character based, not token based, on purpose, this only needs to be
# roughly the right size so a chunk stays focused on one part of a
# circular rather than the whole document, it does not need to line up
# with the embedding model's own tokenizer.
CHUNK_SIZE = 1400
CHUNK_OVERLAP = 200

# Most circulars in this tracker turn out to be scanned pages, a picture
# of text, not a real text layer pypdf can read directly. OCR_SCALE is
# how much pypdfium2 upsamples a page before handing it to Tesseract,
# 2.0 roughly doubles a typical page's resolution, accuracy on a scanned
# document drops off fast below that. OCR_MAX_PAGES caps how many pages
# of a single PDF get OCR'd, a handful of stray hundred page documents
# should not be able to make one PDF take forever.
OCR_SCALE = 2.0
OCR_MAX_PAGES = 30


def extract_drive_file_id(url):
    """
    Pulls the Drive file id out of a Link cell's url, or returns None for
    anything that is not a recognizable Drive link, a plain filename with
    no working url, for instance.
    """
    if not url:
        return None
    for pattern in DRIVE_ID_PATTERNS:
        match = pattern.search(url)
        if match:
            return match.group(1)
    return None


def get_drive_service():
    creds = sheets_client.get_credentials()
    return build("drive", "v3", credentials=creds)


def get_file_metadata(service, file_id):
    return (
        service.files()
        .get(fileId=file_id, fields="id, name, mimeType, modifiedTime", supportsAllDrives=True)
        .execute()
    )


def download_pdf_bytes(service, file_id):
    request = service.files().get_media(fileId=file_id, supportsAllDrives=True)
    buffer = io.BytesIO()
    downloader = MediaIoBaseDownload(buffer, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    buffer.seek(0)
    return buffer.read()


def extract_pdf_text(pdf_bytes):
    """
    Plain text extraction, page by page, joined with blank lines between
    pages. Reads only a PDF's actual text layer, so a scanned image PDF
    with no text layer at all comes back empty, that is what
    ocr_pdf_text below is for.
    """
    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages = []
    for page in reader.pages:
        text = (page.extract_text() or "").strip()
        if text:
            pages.append(text)
    return "\n\n".join(pages)


def ocr_pdf_text(pdf_bytes):
    """
    Falls back to actually reading the page images when extract_pdf_text
    above comes back empty, most of the circulars in this tracker turn
    out to be scanned pages rather than PDFs with a real text layer.
    Renders each page to an image with pypdfium2 (bundles its own PDF
    renderer, no system library like poppler needed beyond the pip
    install) and runs Tesseract on it. Runs entirely on this machine, no
    API call, no effect on any Gemini quota, only the render and OCR
    step itself costs time, roughly a second or two per page.
    """
    pdf = pdfium.PdfDocument(pdf_bytes)
    page_count = min(len(pdf), OCR_MAX_PAGES)
    pages = []
    for index in range(page_count):
        page = pdf[index]
        bitmap = page.render(scale=OCR_SCALE)
        image = bitmap.to_pil()
        text = pytesseract.image_to_string(image).strip()
        if text:
            pages.append(text)
    return "\n\n".join(pages)


def chunk_text(text, chunk_size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    """
    Splits text into overlapping, roughly chunk_size character pieces,
    breaking on a nearby space instead of mid word where it can. The
    overlap means a sentence that straddles a chunk boundary still shows
    up whole in at least one chunk, instead of getting cut in half and
    losing the specific number or clause it depended on.
    """
    text = re.sub(r"\n{3,}", "\n\n", text.strip())
    if not text:
        return []
    if len(text) <= chunk_size:
        return [text]

    chunks = []
    start = 0
    length = len(text)
    while start < length:
        end = min(start + chunk_size, length)
        if end < length:
            boundary = text.rfind(" ", start, end)
            if boundary > start:
                end = boundary
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= length:
            break
        start = max(end - overlap, start + 1)
    return chunks
