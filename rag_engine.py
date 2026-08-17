import json
import re
from pathlib import Path
from typing import List

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

BASE_DIR = Path(__file__).resolve().parent
KNOWLEDGE_DIR = BASE_DIR / "knowledge_base"
DOCS_DIR = KNOWLEDGE_DIR / "docs"
INDEX_FILE = KNOWLEDGE_DIR / "rag_index.json"
SUPPORTED_EXTENSIONS = {".txt", ".md", ".csv", ".json", ".pdf"}
CHUNK_SIZE = 1200
CHUNK_OVERLAP = 180


def ensure_directories():
    DOCS_DIR.mkdir(parents=True, exist_ok=True)


def load_text_from_file(path: Path):
    if path.suffix.lower() == ".pdf":
        return load_text_from_pdf(path)
    if path.suffix.lower() == ".json":
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return [{"content": json.dumps(payload, ensure_ascii=False, indent=2)}]
        except json.JSONDecodeError:
            return [{"content": path.read_text(encoding="utf-8", errors="ignore")}]
    return [{"content": path.read_text(encoding="utf-8", errors="ignore")}]


def load_text_from_pdf(path: Path) -> List[dict]:
    if PdfReader is None:
        raise RuntimeError(
            "PDF support requires the 'pypdf' package. Install it with: pip install pypdf"
        )

    reader = PdfReader(str(path))
    pages = []
    for page_number, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        text = text.strip()
        if text:
            pages.append({"content": text, "page": page_number})
    return pages


def normalize_text(text: str) -> str:
    text = text.lower()
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def chunk_text(text: str) -> List[str]:
    text = text.strip()
    if not text:
        return []

    chunks = []
    start = 0
    text_length = len(text)
    while start < text_length:
        end = min(text_length, start + CHUNK_SIZE)
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= text_length:
            break
        start = max(end - CHUNK_OVERLAP, start + 1)
    return chunks


def make_ngrams(text: str, n: int = 3) -> set:
    normalized = normalize_text(text)
    compact = normalized.replace(" ", "")
    if len(compact) < n:
        return {compact} if compact else set()
    return {compact[i:i + n] for i in range(len(compact) - n + 1)}


def score_chunk(query: str, chunk: str) -> float:
    query_ngrams = make_ngrams(query)
    chunk_ngrams = make_ngrams(chunk)
    if not query_ngrams or not chunk_ngrams:
        return 0.0

    overlap = len(query_ngrams & chunk_ngrams)
    base_score = overlap / max(len(query_ngrams), 1)

    query_terms = [term for term in re.split(r"\W+", normalize_text(query)) if len(term) > 1]
    keyword_hits = sum(1 for term in query_terms if term and term in normalize_text(chunk))
    return base_score + (keyword_hits * 0.05)


def build_index() -> dict:
    ensure_directories()
    chunks = []
    source_count = 0
    skipped_files = []

    for path in sorted(DOCS_DIR.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue

        try:
            sections = load_text_from_file(path)
        except Exception as exc:
            skipped_files.append(
                {
                    "source": str(path.relative_to(BASE_DIR)),
                    "reason": str(exc),
                }
            )
            continue

        valid_sections = [section for section in sections if section.get("content", "").strip()]
        if not valid_sections:
            continue

        source_count += 1
        chunk_counter = 0
        for section in valid_sections:
            for chunk in chunk_text(section["content"]):
                chunk_counter += 1
                chunk_record = {
                    "source": str(path.relative_to(BASE_DIR)),
                    "chunk_id": chunk_counter,
                    "content": chunk,
                }
                if "page" in section:
                    chunk_record["page"] = section["page"]
                chunks.append(chunk_record)

    index_data = {
        "source_count": source_count,
        "chunk_count": len(chunks),
        "chunks": chunks,
        "skipped_files": skipped_files,
        "pdf_support_enabled": PdfReader is not None,
    }
    INDEX_FILE.write_text(json.dumps(index_data, ensure_ascii=False, indent=2), encoding="utf-8")
    return index_data


def load_index() -> dict:
    ensure_directories()
    if not INDEX_FILE.exists():
        return build_index()

    try:
        return json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return build_index()


def get_status() -> dict:
    ensure_directories()
    index_data = load_index()
    return {
        "knowledge_dir": str(DOCS_DIR),
        "indexed_sources": index_data.get("source_count", 0),
        "indexed_chunks": index_data.get("chunk_count", 0),
        "supported_extensions": sorted(SUPPORTED_EXTENSIONS),
        "pdf_support_enabled": bool(index_data.get("pdf_support_enabled")) or (PdfReader is not None),
        "skipped_files": index_data.get("skipped_files", []),
    }


def retrieve_context(query: str, top_k: int = 4) -> List[dict]:
    if not query.strip():
        return []

    index_data = load_index()
    scored = []
    for chunk in index_data.get("chunks", []):
        score = score_chunk(query, chunk["content"])
        if score > 0:
            scored.append((score, chunk))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [
        {
            "source": chunk["source"],
            "chunk_id": chunk["chunk_id"],
            "content": chunk["content"],
            "score": round(score, 4),
            "page": chunk.get("page"),
        }
        for score, chunk in scored[:top_k]
    ]


def build_context_block(query: str, top_k: int = 4) -> str:
    results = retrieve_context(query, top_k=top_k)
    if not results:
        return ""

    parts = [
        "Use ONLY the following local knowledge base context to answer the question.",
        "Do not use outside knowledge or guesswork.",
        "If the context is insufficient, say that the answer was not found in the documents.",
        "",
    ]
    for item in results:
        source_line = f"[Source: {item['source']} | Chunk: {item['chunk_id']}"
        if item.get("page"):
            source_line += f" | Page: {item['page']}"
        source_line += "]"
        parts.append(source_line)
        parts.append(item["content"])
        parts.append("")
    return "\n".join(parts).strip()
