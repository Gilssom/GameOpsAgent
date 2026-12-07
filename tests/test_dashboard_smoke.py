import os
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest


@pytest.mark.skipif(
    os.getenv("GAMEOPS_DASHBOARD_INTEGRATION") != "1",
    reason="requires running local API and previously imported replay alerts",
)
def test_dashboard_renders_and_reuses_mock_report():
    app = AppTest.from_file(
        Path(__file__).resolve().parents[1] / "dashboard.py", default_timeout=25
    ).run()
    assert not app.exception
    assert any(item.value == "GameOps 운영 조사" for item in app.title)
    assert len(app.selectbox) == 1 and len(app.dataframe) >= 1
    button = next(item for item in app.button if item.label == "모의 조사 실행")
    button.click().run()
    assert not app.exception
    assert any("모의" in item.value and "모델" in item.value for item in app.warning)
