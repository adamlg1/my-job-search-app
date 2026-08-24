from __future__ import annotations

import io
import json
import re
import zipfile
from html import unescape
from pathlib import Path
from typing import Any
from xml.etree import ElementTree


TEXT_EXTENSIONS = {".txt", ".md", ".rtf", ".csv", ".json"}


def _clean_text(value: str) -> str:
    value = unescape(value)
    value = re.sub(r"\r\n?", "\n", value)
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8", "utf-16", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore")


def _extract_docx(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        xml_bytes = archive.read("word/document.xml")
    root = ElementTree.fromstring(xml_bytes)
    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    chunks: list[str] = []
    for paragraph in root.iter(f"{namespace}p"):
        text_parts = [node.text or "" for node in paragraph.iter(f"{namespace}t")]
        paragraph_text = "".join(text_parts).strip()
        if paragraph_text:
            chunks.append(paragraph_text)
    return "\n".join(chunks)


def _extract_pdf(data: bytes) -> tuple[str, str | None]:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError:
        return "", "PDF text extraction needs the optional pypdf package. Add it if most resumes are PDFs."

    reader = PdfReader(io.BytesIO(data))
    pages = [(page.extract_text() or "") for page in reader.pages]
    return "\n\n".join(page for page in pages if page.strip()), None


def extract_resume_text(filename: str, content_type: str, data: bytes) -> dict[str, Any]:
    warnings: list[str] = []
    suffix = Path(filename).suffix.lower()
    text = ""

    try:
        if suffix in TEXT_EXTENSIONS or content_type.startswith("text/"):
            text = _decode_text(data)
        elif suffix == ".docx":
            text = _extract_docx(data)
        elif suffix == ".pdf":
            text, warning = _extract_pdf(data)
            if warning:
                warnings.append(warning)
        else:
            text = _decode_text(data)
            warnings.append("Unknown resume format; attempted plain text extraction.")
    except Exception as exc:  # pragma: no cover - defensive parser boundary
        warnings.append(f"Could not extract clean text from this file: {exc}")
        text = ""

    text = _clean_text(text)
    if not text:
        warnings.append("No readable resume text was extracted. Try a .txt, .md, or .docx resume.")

    return {
        "text": text,
        "warnings": warnings,
        "warnings_json": json.dumps(warnings),
    }

