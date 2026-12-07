"""Local Streamlit view of replay alerts and mock reports; no direct DB access."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx
import pandas as pd
import streamlit as st

API = "http://127.0.0.1:18081"
KST = ZoneInfo("Asia/Seoul")
LABELS = {
    "db_empty_total": "DB 연결 획득 실패",
    "invalid_frames_total": "비정상 프레임 차단",
}


def request(method, path, body=None):
    try:
        with httpx.Client(
            timeout=20.0 if path == "/synthetic-case-investigation" else 5.0,
            trust_env=False,
        ) as client:
            response = client.request(method, API + path, json=body)
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as exc:
        try:
            detail = exc.response.json().get("detail")
        except ValueError:
            detail = None
        if detail == "openai_not_enabled":
            st.error(
                "OpenAI 호출이 비활성화돼 있습니다. API 실행 설정을 확인해 주세요."
            )
        elif detail == "openai_key_not_configured":
            st.error("API 프로세스에 OpenAI 키가 설정되지 않았습니다.")
        elif path == "/synthetic-case-investigation":
            st.error(
                "AI 조사 또는 결과 저장에 실패했습니다. 비용이 발생했을 수 있으므로 재요청 전에 예산과 저장 상태를 확인하세요."
            )
        else:
            st.error(
                f"요청을 처리하지 못했습니다. 상태 코드: {exc.response.status_code}"
            )
    except (httpx.RequestError, ValueError):
        if path == "/synthetic-case-investigation":
            st.error(
                "요청 결과를 확인하지 못했습니다. 비용이 발생했을 수 있으므로 예산 상태를 확인하고 재요청 여부를 결정하세요."
            )
        else:
            st.error(
                "로컬 API에 연결할 수 없습니다. API와 Agent DB 실행 상태를 확인해 주세요."
            )
    return None


def time_label(ms):
    if ms is None:
        return "시간 정보 없음"
    return (
        datetime.fromtimestamp(ms / 1000, UTC)
        .astimezone(KST)
        .strftime("%Y-%m-%d %H:%M:%S KST")
    )


def alert_label(alert):
    label = (
        "작업 큐 지연"
        if alert["rule"].startswith("queue_v1_")
        else LABELS.get(alert["rule"], "기타 경보")
    )
    return f"#{alert['id']}  {label}  ·  {time_label(alert['utc_ms'])}"


def show_report(job):
    status = job["status"]
    names = {
        "pending": "대기",
        "running": "실행 중",
        "completed": "완료",
        "failed": "실패",
    }
    st.subheader(f"조사 #{job['id']} · {names.get(status, status)}")
    if status == "failed":
        if job.get("error_code") == "interrupted":
            st.error(
                "오래 멈춘 작업으로 확인되어 중단 처리됐습니다. 자동 재실행하지 않습니다."
            )
        elif job.get("error_code") in (
            "provider_request_uncertain",
            "provider_usage_unknown",
        ):
            st.error(
                "API 요청 또는 사용량 확인이 불확실해 비용 예약을 유지했습니다. 자동 재시도하지 않습니다."
            )
        elif job.get("error_code") == "budget_exhausted":
            st.error(
                "로컬 OpenAI 예산 예약 한도에 도달했습니다. 추가 호출을 차단했습니다."
            )
        else:
            st.error("조사에 실패했습니다. 세부 원문은 보안상 표시하지 않습니다.")
        return
    if status != "completed":
        st.info("처리 결과를 기다리고 있습니다. 잠시 후 새로고침해 주세요.")
        if status == "running":
            st.caption(
                "작업이 장시간 멈췄다면 실행기 상태를 확인한 후 수동 중단 처리가 필요합니다."
            )
        return
    facts = job.get("observed_facts") or {}
    if (
        facts.get("report_type") == "mock_rule_based"
        and facts.get("model_called") is False
    ):
        st.warning("모의 규칙 보고서 · AI 모델을 호출하지 않았습니다.")
    elif (
        facts.get("report_type") == "mock_tool_agent"
        and facts.get("model_called") is False
    ):
        st.warning("모의 도구 호출 보고서 · 실제 AI 모델을 호출하지 않았습니다.")
    elif (
        facts.get("report_type") == "openai_tool_agent"
        and facts.get("model_called") is True
    ):
        st.info("OpenAI 도구 호출 보고서 · 실제 유료 API를 사용했습니다.")
        if facts.get("analysis_generated"):
            st.warning(
                "원인 후보와 권장 확인은 AI가 생성한 의견입니다. 사실이나 실행 지시로 확정하지 마세요."
            )
        else:
            st.caption("이 버전의 가설과 권고는 고정 템플릿입니다.")
        for usage in job.get("provider_usage") or []:
            estimate = usage.get("estimated_microusd")
            st.caption(
                f"호출 상태 {usage['status']} · {usage['count']}회 · "
                f"로컬 보수적 추정 ${estimate / 1_000_000:.6f}"
                if estimate is not None
                else f"호출 상태 {usage['status']} · {usage['count']}회 · 비용 미확정"
            )
    else:
        st.warning("보고서 생성 방식을 확인할 수 없습니다.")
    for fact in facts.get("facts", []):
        if fact.get("metric") == "queue_wait_over_100ms":
            windows = fact.get("windows") or []
            for index, window in enumerate(windows, 1):
                st.write(
                    f"**관측:** {index}구간 100ms 초과 {window.get('slow')}건 / 전체 {window.get('total')}건"
                )
        else:
            st.write(
                f"**관측:** DB 연결 획득 실패가 {fact.get('before')}회에서 {fact.get('after')}회로 {fact.get('increase')}회 증가"
            )
        st.caption(f"근거 표본: {fact.get('sample_ids')}")
    for title, key in [
        ("원인 후보", "hypotheses"),
        ("판단 한계", "limitations"),
        ("권장 확인", "recommended_checks"),
    ]:
        st.markdown(f"**{title}**")
        for item in job.get(key) or []:
            st.write("- " + str(item))
    with st.expander("조회한 근거와 지표 범위"):
        evidence = job.get("evidence_refs") or {}
        st.caption(
            f"출처: {evidence.get('source_kind', '미상')} · 표본 {evidence.get('sample_count', 0)}개 · 잘림: {evidence.get('truncated', '미상')}"
        )
        st.json(evidence)
    trace = (job.get("evidence_refs") or {}).get("tool_trace", [])
    if trace:
        st.markdown("**도구 조회 순서**")
        for item in trace:
            st.write(f"{item['step']}. {item['tool']} · {item['status']}")


def show_evidence(evidence):
    samples = evidence.get("samples") or []
    if not samples:
        st.info("조회할 수 있는 지표 표본이 없습니다. 정상 상태로 판단하지 않습니다.")
        return
    st.subheader("경보 전후 지표")
    data = []
    for sample in samples:
        m = sample["metrics"]
        data.append(
            {
                "시각 (KST)": time_label(sample["utc_ms"]),
                "표본 ID": sample["sample_id"],
                "접속 수": m.get("sessions"),
                "DB 전체": m.get("db_capacity"),
                "DB 가용": m.get("db_available"),
                "DB 획득 실패 누적": m.get("db_empty_total"),
                "계정 조회 단계 실패 누적": m.get("login_account_db_empty_total"),
                "캐릭터 조회 단계 실패 누적": m.get("login_character_db_empty_total"),
            }
        )
    st.caption(
        "저장된 표본이며, 빈 값은 0이 아닌 미확인입니다. 출처와 수집 시각을 함께 확인하세요."
    )
    st.dataframe(pd.DataFrame(data), hide_index=True, width="stretch")


def main():
    from gameops.web.dashboard_ui import render_dashboard

    render_dashboard(request, alert_label, show_report, show_evidence, time_label)


if __name__ == "__main__":
    main()
