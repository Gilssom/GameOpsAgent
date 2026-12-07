"""Local PDF catalog and deterministic retrieval; no external embedding service."""

import hashlib
import io
import math
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "data" / "rag_documents.sqlite3"
APPROVED_RULE_SHA256 = (
    "317454623e9b309ac58b0cbf6717f1f4d21187b8e7bb8818e9c87da9243c3fc9"
)
MAX_PDF_BYTES = 8 * 1024 * 1024
MAX_PAGES = 40
MAX_PAGE_CHARS = 12000
MAX_DOCUMENTS = 50


def _schema(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS documents (
      id TEXT PRIMARY KEY, name TEXT NOT NULL, pdf BLOB NOT NULL,
      page_count INTEGER NOT NULL, added_utc TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS document_pages (
      doc_id TEXT NOT NULL, page INTEGER NOT NULL, content TEXT NOT NULL,
      PRIMARY KEY(doc_id,page), FOREIGN KEY(doc_id) REFERENCES documents(id)
    );
    """)


def _extract(data):
    if (
        not isinstance(data, bytes)
        or not data.startswith(b"%PDF-")
        or len(data) > MAX_PDF_BYTES
    ):
        raise ValueError("PDF 파일 형식 또는 크기가 올바르지 않습니다")
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted or not 1 <= len(reader.pages) <= MAX_PAGES:
            raise ValueError("암호화되었거나 페이지 수가 제한을 초과했습니다")
        pages = [
            (page.extract_text() or "").strip()[:MAX_PAGE_CHARS]
            for page in reader.pages
        ]
    except Exception:  # noqa: BLE001 - hide parser content and paths
        raise ValueError("PDF 텍스트를 읽을 수 없습니다") from None
    if sum(sum(ch.isalnum() for ch in p) for p in pages) < 20:
        raise ValueError(
            "검색 가능한 텍스트가 부족합니다. 이미지 PDF는 OCR이 필요합니다"
        )
    return pages


def register_pdf(name, data):
    pages = _extract(data)
    digest = hashlib.sha256(data).hexdigest()
    name = Path(str(name).replace("\\", "/")).name[:120]
    if digest == APPROVED_RULE_SHA256:
        name = "S1-ITEM-RULE_v1.0.pdf"
    if not name.lower().endswith(".pdf"):
        raise ValueError("PDF 이름이 필요합니다")
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DB_PATH, timeout=10)) as db, db:
        _schema(db)
        exists = db.execute("SELECT 1 FROM documents WHERE id=?", (digest,)).fetchone()
        if exists:
            return digest, False
        if db.execute("SELECT COUNT(*) FROM documents").fetchone()[0] >= MAX_DOCUMENTS:
            raise ValueError("문서 보관 한도에 도달했습니다")
        db.execute(
            "INSERT INTO documents(id,name,pdf,page_count) VALUES(?,?,?,?)",
            (digest, name, data, len(pages)),
        )
        db.executemany(
            "INSERT INTO document_pages(doc_id,page,content) VALUES(?,?,?)",
            [(digest, i + 1, text) for i, text in enumerate(pages)],
        )
    return digest, True


def ensure_builtins():
    """Register only shipped, checked-in S1 reference PDFs; no network access."""
    for name in ("S1-ITEM-RULE_v1.0.pdf", "S1-ITEM-MANUAL_v1.0.pdf"):
        path = ROOT / "docs" / "rag" / name
        if path.is_file():
            register_pdf(name, path.read_bytes())


def documents():
    if not DB_PATH.is_file():
        return []
    with closing(sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(
            "SELECT id,name,page_count,added_utc FROM documents ORDER BY added_utc DESC,name"
        ).fetchall()
    return [
        {
            "id": d,
            "name": n,
            "pages": p,
            "added_utc": a,
            "approved": d == APPROVED_RULE_SHA256,
        }
        for d, n, p, a in rows
    ]


def get_pdf(doc_id):
    if not re.fullmatch(r"[0-9a-f]{64}", str(doc_id)) or not DB_PATH.is_file():
        return None
    with closing(sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT pdf FROM documents WHERE id=?", (doc_id,)).fetchone()
    return row[0] if row else None


def _terms(text):
    words = re.findall(r"[가-힣]+|[a-zA-Z]+|\d+", text.lower())
    terms = []
    for w in words:
        if len(w) >= 2:
            terms.append(w)
            if re.fullmatch(r"[가-힣]+", w):
                terms.extend(w[i : i + 2] for i in range(len(w) - 1))
    return terms


def search(query, *, approved_only=False, limit=3):
    if (
        not isinstance(query, str)
        or not query.strip()
        or len(query) > 200
        or not 1 <= limit <= 10
    ):
        return []
    tokens = set(_terms(query))
    if not tokens or not DB_PATH.is_file():
        return []
    with closing(sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True)) as db:
        if approved_only:
            trusted = db.execute(
                "SELECT pdf FROM documents WHERE id=?", (APPROVED_RULE_SHA256,)
            ).fetchone()
            if (
                not trusted
                or hashlib.sha256(trusted[0]).hexdigest() != APPROVED_RULE_SHA256
            ):
                return []
            candidates = [
                (APPROVED_RULE_SHA256, "S1-ITEM-RULE_v1.0.pdf", i + 1, text)
                for i, text in enumerate(_extract(trusted[0]))
            ]
        else:
            candidates = db.execute(
                "SELECT d.id,d.name,p.page,p.content FROM documents d JOIN document_pages p ON p.doc_id=d.id"
            ).fetchall()
    if not candidates:
        return []
    doc_tokens = [set(_terms(row[3])) for row in candidates]
    results = []
    for row, terms in zip(candidates, doc_tokens, strict=True):
        matches = tokens & terms
        if not matches:
            continue
        score = sum(
            math.log((len(candidates) + 1) / (1 + sum(t in x for x in doc_tokens))) + 1
            for t in matches
        )
        # Page-level source: preserve exact extracted text rather than fabricate a quote.
        results.append(
            {
                "id": row[0],
                "name": row[1],
                "page": row[2],
                "excerpt": row[3][:1800],
                "score": round(score, 3),
                "approved": row[0] == APPROVED_RULE_SHA256,
            }
        )
    return sorted(results, key=lambda x: (-x["score"], x["name"], x["page"]))[:limit]


def is_approved_excerpt(source):
    """Recheck exact bytes and page text before any model transmission."""
    if (
        not isinstance(source, dict)
        or source.get("document_id") != APPROVED_RULE_SHA256
    ):
        return False
    page = source.get("page")
    if type(page) is not int or page < 1:
        return False
    pdf = get_pdf(APPROVED_RULE_SHA256)
    if pdf is None or hashlib.sha256(pdf).hexdigest() != APPROVED_RULE_SHA256:
        return False
    pages = _extract(pdf)
    return page <= len(pages) and source.get("excerpt") == pages[page - 1][:1800]
