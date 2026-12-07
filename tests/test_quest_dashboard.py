from streamlit.testing.v1 import AppTest


def show_game_page(report):
    source = f"""
import streamlit as st
from gameops.web.dashboard_ui import render_dashboard
st.session_state.dashboard_page = "게임 분석"
def request(method, path, body=None):
    return {report!r} if path == "/synthetic-quest-analytics" else {{}}
render_dashboard(request, str, lambda *_: None, lambda *_: None, str)
"""
    return AppTest.from_string(source, default_timeout=10).run()


def test_game_page_distinguishes_empty_from_zero():
    empty = show_game_page({"quest_data_available": False})
    assert not empty.exception
    assert any("데이터 없음" in item.value for item in empty.info)
    assert len(empty.metric) == 0
    zero = show_game_page(
        {
            "quest_data_available": True,
            "quest": {
                "accepted_mature": 0,
                "rewarded_within_24h": 0,
                "reward_rate": None,
                "not_rewarded_within_24h": 0,
                "immature": 0,
                "orphan_rewards": 0,
            },
            "cohort_start_utc": "start",
            "cohort_end_exclusive_utc": "end",
            "as_of_utc": "as-of",
        }
    )
    assert not zero.exception
    assert [metric.value for metric in zero.metric] == ["0건", "0건", "산출 불가"]
