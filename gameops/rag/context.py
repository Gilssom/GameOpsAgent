"""Approved-document-only context for isolated multi-role investigations."""

from gameops.rag import catalog

QUERY = "Dusk 몬스터 20003 20001 드랍 획득 정의 버전 허용 격리"


def retrieve_for_investigation():
    try:
        catalog.ensure_builtins()
        rows = catalog.search(QUERY, approved_only=True, limit=2)
        if not rows:
            return {"status": "unavailable", "sources": []}
        return {
            "status": "used",
            "sources": [
                {
                    "document_id": row["id"],
                    "title": row["name"],
                    "page": row["page"],
                    "excerpt": row["excerpt"],
                }
                for row in rows
            ],
        }
    except Exception:  # noqa: BLE001 - fail closed; never expose source paths or contents in errors
        return {"status": "unavailable", "sources": []}
