import json
import sqlite3
from types import SimpleNamespace

import pytest

from gameops.rag import catalog
from gameops.rag.context import retrieve_for_investigation
from gameops.scenarios.drop_auto_investigation import (
    build_request,
    enqueue,
    process_one,
)


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog, "DB_PATH", tmp_path / "docs.sqlite3")
    catalog.ensure_builtins()
    return tmp_path


def test_registration_local_search_and_external_allowlist(registry):
    docs = catalog.documents()
    assert len(docs) == 2
    approved = [d for d in docs if d["approved"]]
    assert len(approved) == 1 and approved[0]["name"] == "S1-ITEM-RULE_v1.0.pdf"
    matches = catalog.search("Dusk 20003 20001 드랍", approved_only=True)
    assert matches and matches[0]["page"] == 2 and "20003" in matches[0]["excerpt"]
    source = retrieve_for_investigation()
    assert source["status"] == "used" and all(
        catalog.is_approved_excerpt(x) for x in source["sources"]
    )
    with pytest.raises(ValueError):
        build_request(sources=[{**source["sources"][0], "excerpt": "forged secret"}])


def test_uploaded_pdf_is_local_only_and_not_transmitted(registry):
    original = catalog.ROOT / "docs" / "rag" / "S1-ITEM-RULE_v1.0.pdf"
    altered = original.read_bytes() + b"\n% local test copy\n"
    doc_id, added = catalog.register_pdf("new.pdf", altered)
    assert added and doc_id != catalog.APPROVED_RULE_SHA256
    assert any(x["id"] == doc_id for x in catalog.search("20003 Dusk 드랍", limit=10))
    assert all(
        x["id"] != doc_id
        for x in catalog.search("20003 Dusk 드랍", approved_only=True, limit=10)
    )
    with pytest.raises(ValueError):
        build_request(
            sources=[{"document_id": doc_id, "page": 2, "excerpt": "not approved"}]
        )
    with pytest.raises(ValueError):
        catalog.register_pdf("bad.pdf", b"not a pdf")


def test_approved_retrieval_rechecks_original_bytes(registry):
    with sqlite3.connect(catalog.DB_PATH) as db:
        db.execute(
            "UPDATE document_pages SET content='forged secret' WHERE doc_id=?",
            (catalog.APPROVED_RULE_SHA256,),
        )
    sources = retrieve_for_investigation()["sources"]
    assert sources and all("forged secret" not in x["excerpt"] for x in sources)
    with sqlite3.connect(catalog.DB_PATH) as db:
        db.execute(
            "UPDATE documents SET pdf=? WHERE id=?",
            (b"tampered", catalog.APPROVED_RULE_SHA256),
        )
    assert catalog.search("Dusk 20003", approved_only=True) == []


def test_graph_uses_approved_sources_and_persists_real_citations(registry):
    captured = []

    class Model:
        def _send(self, payload):
            data = json.loads(payload["input"])
            captured.append(data)
            assert all(
                x["document"] == "S1-ITEM-RULE_v1.0"
                for x in data["reference_documents"]
            )
            return SimpleNamespace(
                status="completed",
                output_text=json.dumps(
                    {
                        "hypotheses": ["정의 대조 필요"],
                        "limitations": ["격리 시험"],
                        "recommended_checks": ["정의 확인"],
                        "handoff": {
                            "hypotheses": ["definition_version"],
                            "limitations": ["insufficient_evidence"],
                            "recommended_checks": ["reproduction"],
                        },
                    }
                ),
            )

    conn = sqlite3.connect(":memory:")
    enqueue(conn, [{"event_key": "a" * 64}])
    assert (
        process_one(conn, Model(), retrieve=retrieve_for_investigation) == "completed"
    )
    report = json.loads(
        conn.execute("SELECT report FROM test_drop_investigations").fetchone()[0]
    )
    assert len(captured) == 3 and report["rag_status"] == "used"
    assert report["rag_sources"] and all(
        catalog.is_approved_excerpt(x) for x in report["rag_sources"]
    )
    assert "20003" in captured[0]["reference_documents"][0]["excerpt"]
