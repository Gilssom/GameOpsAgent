import io
import sqlite3
from contextlib import closing

import pytest
from PIL import Image

from gameops.scenarios import screen_evidence as evidence


def png(color):
    out = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(out, format="PNG")
    return out.getvalue()


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(evidence, "TEST_DIR", tmp_path)
    event = "a" * 64
    with closing(sqlite3.connect(tmp_path / "isolated_pickups.sqlite3")) as db:
        db.execute("CREATE TABLE test_pickups (event_key TEXT)")
        db.execute("CREATE TABLE test_drop_investigations (event_key TEXT,status TEXT)")
        db.execute("INSERT INTO test_pickups VALUES (?)", (event,))
        db.execute(
            "INSERT INTO test_drop_investigations VALUES (?,?)", (event, "completed")
        )
        db.commit()
    return event


def test_local_attachment_and_duplicate(isolated):
    image = png("red")
    assert evidence.list_images(isolated) == []
    assert evidence.attach_image(isolated, image)
    assert not evidence.attach_image(isolated, image)
    rows = evidence.list_images(isolated)
    assert len(rows) == 1 and rows[0]["image"] == image
    assert rows[0]["format"] == "PNG" and rows[0]["width"] == 8
    assert "capture_time" not in rows[0]


def test_rejects_unknown_invalid_and_limits(isolated, monkeypatch):
    with pytest.raises(ValueError):
        evidence.attach_image("b" * 64, png("red"))
    with pytest.raises(ValueError):
        evidence.attach_image(isolated, b"not an image")
    monkeypatch.setattr(evidence, "MAX_PER_EVENT", 1)
    evidence.attach_image(isolated, png("red"))
    with pytest.raises(ValueError):
        evidence.attach_image(isolated, png("blue"))


def test_vision_once_stores_result_and_never_retries(isolated):
    from types import SimpleNamespace

    from gameops.scenarios import screen_vision

    image = png("red")
    evidence.attach_image(isolated, image)
    digest = evidence.list_images(isolated)[0]["sha256"]

    class FakeModel:
        def __init__(self):
            self.calls = 0

        def _send(self, payload):
            import json

            self.calls += 1
            assert payload["store"] is False
            assert (
                "data:image/jpeg;base64,"
                in payload["input"][0]["content"][1]["image_url"]
            )
            assert isolated not in str(payload)
            return SimpleNamespace(
                status="completed",
                output_text=json.dumps(
                    {
                        "visible_observations": ["화면에 캐릭터가 있음"],
                        "limitations": ["시각은 확인 불가"],
                        "recommended_checks": ["사건 기록 대조"],
                    }
                ),
            )

    model = FakeModel()
    assert screen_vision.analyze_once(isolated, digest, model)
    assert not screen_vision.analyze_once(isolated, digest, model)
    assert model.calls == 1
    assert screen_vision.read_analysis(isolated, digest)["status"] == "completed"


def test_failed_vision_is_not_retried(isolated):
    from gameops.scenarios import screen_vision

    evidence.attach_image(isolated, png("blue"))
    digest = evidence.list_images(isolated)[0]["sha256"]

    class Failing:
        calls = 0

        def _send(self, _payload):
            self.calls += 1
            raise RuntimeError("sensitive error")

    model = Failing()
    assert not screen_vision.analyze_once(isolated, digest, model)
    assert not screen_vision.analyze_once(isolated, digest, model)
    assert model.calls == 1
    assert screen_vision.read_analysis(isolated, digest) == {
        "status": "failed",
        "report": None,
        "error_code": "invalid_response_or_internal",
        "retry_used": False,
    }
    # A second attempt is possible only when explicitly requested and is never repeated.
    assert not screen_vision.analyze_once(isolated, digest, model, retry=True)
    assert not screen_vision.analyze_once(isolated, digest, model, retry=True)
    assert model.calls == 2
    assert screen_vision.read_analysis(isolated, digest)["retry_used"] is True


def test_server_context_never_infers_drop_from_screenshot(isolated, monkeypatch):
    from gameops.scenarios.screen_incident_context import incident_context

    with closing(sqlite3.connect(evidence.TEST_DIR / "isolated_pickups.sqlite3")) as db:
        db.execute(
            "CREATE TABLE test_pickup_definitions (event_key TEXT, monster_id INTEGER, item_id INTEGER, drop_version INTEGER)"
        )
        db.execute("ALTER TABLE test_pickups ADD COLUMN occurred_utc TEXT")
        db.execute(
            "INSERT INTO test_pickup_definitions VALUES (?,1,20003,1)", (isolated,)
        )
        db.commit()
    result = incident_context(isolated)
    assert result["status"] == "unexpected"
    assert result["item_name"] == "최상급 회복 포션"
    with closing(sqlite3.connect(evidence.TEST_DIR / "isolated_pickups.sqlite3")) as db:
        db.execute("UPDATE test_pickup_definitions SET drop_version=99")
        db.commit()
    assert incident_context(isolated)["status"] == "unknown"


def test_focused_vision_uses_explicit_high_detail_and_separate_one_shot(isolated):
    import json
    from types import SimpleNamespace

    from gameops.scenarios import screen_vision

    evidence.attach_image(isolated, png("red"))
    digest = evidence.list_images(isolated)[0]["sha256"]

    class Fake:
        calls = 0

        def _send(self, payload):
            self.calls += 1
            assert payload["input"][0]["content"][1]["detail"] == "high"
            assert isolated not in str(payload)
            return SimpleNamespace(
                status="completed",
                output_text=json.dumps(
                    {
                        "visible_observations": ["아이템 이름 읽기 어려움"],
                        "limitations": ["촬영 시각 미확인"],
                        "recommended_checks": ["서버 기록 확인"],
                    }
                ),
            )

    model = Fake()
    assert screen_vision.analyze_once(isolated, digest, model, focus=True)
    assert not screen_vision.analyze_once(isolated, digest, model, focus=True)
    assert model.calls == 1
    assert (
        screen_vision.read_focused_analysis(isolated, digest)["status"] == "completed"
    )
