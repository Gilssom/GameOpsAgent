"""Evidence-backed, local synthetic portfolio cases. No AI calls or player data."""

from gameops.scenarios.scenario_demo import analyze, fixtures

CASE_DETAILS = {
    "reconnect_frequency": {
        "title": "반복 접속",
        "threshold": "60초 이내 인증 성공 4회",
        "limit": "인증 빈도만 확인합니다. 연결 종료 원인과 실제 부정행위는 알 수 없습니다.",
        "check": "세션 종료 원인과 동일 시간대의 연결 상태를 확인합니다.",
        "kind": "session_authenticated",
    },
    "duplicate_reward": {
        "title": "퀘스트 중복 보상",
        "threshold": "같은 퀘스트 수락 건에 서로 다른 지급 2건",
        "limit": "가상 사고 주입입니다. 실제 서버는 DB 제약으로 중복 지급을 차단합니다.",
        "check": "지급 장부의 퀘스트 수락 ID와 각 지급 결과를 대조합니다.",
        "kind": "quest_reward_committed",
    },
    "pickup_frequency": {
        "title": "아이템 반복 획득",
        "threshold": "60초 이내 서로 다른 획득 100건",
        "limit": "가상 시험이며 기준값은 임시값입니다. 요청 실패는 획득에 포함하지 않습니다.",
        "check": "확정 획득과 재전송·중복 드랍 여부를 확인합니다.",
        "kind": "pickup_committed",
    },
}


def build_cases():
    rows = fixtures()
    analysis = analyze(rows)
    cases = []
    for alert in analysis["alerts"]:
        definition = CASE_DETAILS[alert["rule"]]
        event_rows = {
            row["event_id"]: row
            for row in rows
            if row["actor"] == alert["actor"] and row["kind"] == definition["kind"]
        }
        ordered = sorted(event_rows.values(), key=lambda row: row["second"])
        # Only the rows up to the detection threshold are included as evidence.
        evidence = ordered[: alert["count"]]
        cases.append(
            {
                "rule": alert["rule"],
                "title": definition["title"],
                "actor": alert["actor"],
                "source": "합성 시험",
                "threshold": definition["threshold"],
                "count": alert["count"],
                "start_seconds": evidence[0]["second"],
                "end_seconds": evidence[-1]["second"],
                "event_ids": [event["event_id"] for event in evidence],
                "grant_ids": [
                    event["grant_id"] for event in evidence if "grant_id" in event
                ],
                "limitations": definition["limit"],
                "next_check": definition["check"],
            }
        )
    return cases
