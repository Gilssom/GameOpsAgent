"""Compact local operations dashboard; all values come from the local API."""

import os
from html import escape

import pandas as pd
import streamlit as st

QUEUE_LABELS = {
    "collector_unavailable": "수집 중단",
    "insufficient_data": "판단 불가",
    "not_evaluated": "판단 불가",
    "alert_active": "지연 경보",
    "breach_pending": "추가 관측 중",
    "clear": "기준 미충족",
}


def _investigation_sections(report, *, summary=False):
    """Render generated text as escaped content, grouped by its actual meaning."""
    sections = (
        ("확인된 사실", "observed_facts"),
        ("원인 후보" if summary else "분석 의견", "hypotheses"),
        ("판단 한계", "limitations"),
        ("추가 확인", "recommended_checks"),
    )
    parts = []
    for title, key in sections:
        lines = report.get(key) or []
        if lines:
            items = "".join(f"<li>{escape(str(line))}</li>" for line in lines)
            parts.append(
                f'<div class="investigation-section"><div class="investigation-label">{title}</div><ul>{items}</ul></div>'
            )
    return "".join(parts)


def _show_case_overview(event_key):
    """Highlight stored image observations and local server comparison separately."""
    from gameops.scenarios.screen_evidence import list_images
    from gameops.scenarios.screen_incident_context import incident_context
    from gameops.scenarios.screen_vision import read_focused_analysis

    context = incident_context(event_key)
    images = list_images(event_key)
    for index, evidence in enumerate(images, 1):
        focused = read_focused_analysis(event_key, evidence["sha256"])
        if not focused or focused["status"] != "completed":
            continue
        unexpected = context["status"] == "unexpected"
        name = context.get("item_name") if unexpected else None
        observations = focused["report"].get("visible_observations", [])
        visual = next((line for line in observations if name and name in line), None)
        visual = (
            visual
            or "화면 AI가 서버 기록의 아이템 이름을 명확히 읽었다고 확인할 수 없습니다."
        )
        if unexpected:
            item = (
                f"{name} (ID {context['item_id']})"
                if name
                else f"아이템 ID {context['item_id']}"
            )
            server = f"{item} 획득 기록이 격리 Dusk 드랍 정의 v{context['drop_table_version']}의 허용 목록에 없습니다."
        else:
            server = "서버 드랍 정의 불일치를 확인할 수 없습니다."
        badge = "정의 외 획득 감지" if unexpected else "서버 판정 확인 필요"
        st.markdown(
            '<div class="case-overview"><div class="case-kicker">사건 해석 · 격리 시험</div>'
            f'<div class="case-heading">{escape(badge)}</div>'
            f'<div class="case-row"><span class="case-tag screen">화면 AI</span><span>{escape(visual)}</span></div>'
            f'<div class="case-row"><span class="case-tag server">서버 기록</span><span>{escape(server)}</span></div>'
            f'<div class="case-footer">화면 {index} · 화면과 사건의 시점·대상 일치 미검증 · 부정행위 확정 아님</div></div>',
            unsafe_allow_html=True,
        )


@st.dialog("AI 조사 진행 상황", width="large")
def show_investigation_dialog(event_key, actor):
    from gameops.scenarios.drop_auto_investigation import get_agent_steps, get_report

    initial = get_report(event_key)
    @st.fragment(run_every=2 if not initial or initial.get("status") in ("pending", "running") else None)
    def progress():
        st.caption(
            f"격리 시험 · 플레이어 {actor[:8]} · 조사 과정은 실제 작업 상태입니다."
        )
        st.markdown(
            """<style>
        @keyframes s1spin {to {transform:rotate(360deg)}}
        .s1spin {display:inline-block;animation:s1spin 1s linear infinite}
        .investigation-card {background:#19263a;border:1px solid #425473;border-radius:10px;padding:16px 18px;margin:10px 0 14px;}
        .investigation-card.summary {background:#1b2b3b;border-color:#51758b;}
        .investigation-header {display:flex;align-items:center;justify-content:space-between;gap:12px;border-bottom:1px solid #40516b;padding-bottom:10px;margin-bottom:10px;}
        .investigation-title {color:#f3f6ff;font-size:1.05rem;font-weight:700;}
        .investigation-status {color:#b7d6ff;background:#304a6b;border-radius:20px;padding:3px 10px;font-size:.82rem;font-weight:600;white-space:nowrap;}
        .investigation-status.completed {color:#b5ebce;background:#254b42;}
        .investigation-status.failed, .investigation-status.skipped {color:#ffd0cb;background:#633c40;}
        .investigation-label {color:#9dc7ff;font-size:.84rem;font-weight:700;letter-spacing:.02em;margin-top:11px;}
        .investigation-section ul {margin:5px 0 0;padding-left:20px;color:#e4ebf6;line-height:1.65;}
        .investigation-section li {margin:4px 0;overflow-wrap:anywhere;}
        .investigation-note {color:#c7d4e4;font-size:.88rem;line-height:1.55;}
        .case-overview {background:linear-gradient(135deg,#252d3d,#1a2b3a);border:1px solid #b98a4b;border-left:5px solid #e2ae65;border-radius:12px;padding:20px 22px;margin:12px 0 22px;}
        .case-kicker {color:#f0c78a;font-size:.82rem;font-weight:700;letter-spacing:.03em;}
        .case-heading {color:#fff3dc;font-size:1.3rem;font-weight:800;margin:5px 0 14px;}
        .case-row {display:flex;align-items:flex-start;gap:12px;color:#edf2fa;line-height:1.65;margin:10px 0;}
        .case-tag {flex-shrink:0;border-radius:5px;font-size:.76rem;font-weight:700;padding:2px 8px;}
        .case-tag.screen {background:#354e73;color:#d3e6ff;}.case-tag.server {background:#645137;color:#ffe2ad;}
        .case-footer {border-top:1px solid #555862;padding-top:10px;margin-top:14px;color:#c6ceda;font-size:.8rem;}
        </style>""",
            unsafe_allow_html=True,
        )
        record = get_report(event_key)
        if (
            record
            and record["status"] == "completed"
            and record.get("report", {}).get("workflow")
            in {"langgraph_isolated_v1", "langgraph_isolated_v2"}
        ):
            st.caption("LangGraph 순차 조사 · 비식별 범주 전달 · 격리 시험")
        if record and record["status"] == "completed":
            try:
                _show_case_overview(event_key)
            except Exception:  # noqa: BLE001 - do not disclose local storage details
                st.warning("사건 해석을 불러오지 못했습니다.")
        st.markdown("**역할별 조사 과정**")
        steps = {step["role"]: step for step in get_agent_steps(event_key)}
        labels = {
            "pending": "대기 중",
            "running": "분석 중",
            "completed": "완료",
            "failed": "실패",
            "skipped": "중단",
            "unavailable": "단계 기록 없음",
        }
        for role, label in (
            ("evidence", "증거 분석"),
            ("cause", "원인 분석"),
            ("solution", "조치 제안"),
        ):
            step = steps.get(role)
            status = step["status"] if step else "unavailable"
            indicator = '<span class="s1spin">⚙</span> ' if status == "running" else ""
            body = (
                _investigation_sections(step["report"])
                if step and step["report"]
                else ""
            )
            header_icon = "⚙️ " if status == "running" else ""
            with st.expander(
                f"{header_icon}{label} · {labels.get(status, '확인 불가')}",
                expanded=status == "running",
            ):
                st.markdown(
                    f'<div class="investigation-card"><div class="investigation-header">'
                    f'<span class="investigation-title">{label}</span>'
                    f'<span class="investigation-status {escape(status)}">{indicator}{escape(labels.get(status, "확인 불가"))}</span>'
                    f"</div>{body}</div>",
                    unsafe_allow_html=True,
                )
                if role in ("evidence", "cause") and step and step.get("report"):
                    from gameops.scenarios.drop_investigation_graph import valid_handoff

                    handoff = step["report"].get("handoff")
                    if valid_handoff(handoff):
                        descriptions = {
                            "mapping_or_linkage": "연결·매핑",
                            "definition_version": "정의·버전",
                            "test_data": "시험 데이터",
                            "event_processing": "이벤트 처리",
                            "reproduction": "재현 확인",
                            "insufficient_evidence": "근거 부족",
                            "timing": "시간 정보",
                            "unexpected_drop": "정의 외 드랍",
                            "other": "기타",
                        }
                        st.caption(
                            "다음 역할에 전달할 비식별 요약 · 원문은 전송하지 않음"
                        )
                        for key, title in (
                            ("hypotheses", "가설"),
                            ("limitations", "한계"),
                            ("recommended_checks", "확인"),
                        ):
                            st.caption(
                                f"{title}: "
                                + (
                                    ", ".join(
                                        descriptions[code] for code in handoff[key]
                                    )
                                    or "선택 없음"
                                )
                            )
        record = get_report(event_key)
        if record and record["status"] == "completed":
            with st.expander("종합 보고서 · 사실과 원인 후보", expanded=False):
                body = _investigation_sections(record["report"], summary=True)
                st.markdown(
                    '<div class="investigation-card summary"><div class="investigation-header">'
                    '<span class="investigation-title">종합 보고서</span></div>'
                    '<div class="investigation-note">AI의 원인 후보는 확정 사실이 아닙니다.</div>'
                    f"{body}</div>",
                    unsafe_allow_html=True,
                )
                rag_sources = record["report"].get("rag_sources", [])
                if rag_sources:
                    st.markdown("**검색된 문서 근거**")
                    st.caption(
                        "각 역할에 전달된 승인 문서의 실제 발췌입니다. 문서와 서버 구현이 다를 수 있습니다."
                    )
                    for source in rag_sources:
                        st.write(f"{source['title']} · {source['page']}쪽")
                        st.caption(source["excerpt"])
                elif record["report"].get("rag_status") == "unavailable":
                    st.warning(
                        "승인된 참고 문서를 찾지 못해 문서 근거 없이 조사했습니다."
                    )
            st.markdown("**화면 증거 · 로컬 보관**")
            st.caption(
                "관리자가 선택한 이미지를 이 시험 사건에 연결합니다. 촬영 시각·플레이어는 자동 검증되지 않습니다. 저장 시 외부로 전송하지 않으며, 유료 AI 분석은 별도 확인 후 진행합니다."
            )
            try:
                from gameops.scenarios.screen_evidence import attach_image, list_images

                with st.expander("화면 증거 추가 · 로컬 보관", expanded=False):  # noqa: SIM117
                    with st.form("evidence_" + event_key, clear_on_submit=True):
                        uploaded = st.file_uploader(
                            "격리 PIE 화면 선택 (PNG/JPEG, 최대 8MB)",
                            type=["png", "jpg", "jpeg"],
                        )
                        save_evidence = st.form_submit_button("이 사건에 로컬 저장")
                        if save_evidence:
                            if uploaded is None:
                                st.warning("이미지를 선택해 주세요.")
                            else:
                                added = attach_image(event_key, uploaded.getvalue())
                                st.success(
                                    "로컬에 저장했습니다."
                                    if added
                                    else "이미 저장된 이미지입니다."
                                )
                evidence_images = list_images(event_key)
                if not evidence_images:
                    st.caption("연결된 이미지 없음 · 이미지 저장 후 AI 분석 가능")
                for index, evidence in enumerate(evidence_images, 1):
                    with st.expander(
                        f"화면 {index} · 이미지와 서버 근거", expanded=False
                    ):
                        st.image(
                            evidence["image"],
                            caption=f"화면 {index} · 로컬 첨부 시각(UTC) {evidence['attached_utc']} · 촬영 시각 미검증",
                        )
                        from gameops.scenarios.screen_incident_context import (
                            incident_context,
                        )
                        from gameops.scenarios.screen_vision import (
                            analyze_once,
                            read_analysis,
                            read_focused_analysis,
                        )

                        context = incident_context(event_key)
                        st.markdown("**서버 기록과 화면 비교**")
                        if context["status"] == "unexpected":
                            display = context.get("item_name")
                            item_label = (
                                f"{display} (ID {context['item_id']})"
                                if display
                                else f"아이템 ID {context['item_id']}"
                            )
                            st.info(
                                f"서버 기록: {item_label} 획득 1건이 격리 Dusk 드랍 정의 v{context['drop_table_version']}의 허용 목록과 일치하지 않습니다."
                            )
                            if display:
                                st.caption(
                                    "아이템 이름은 이 프로젝트의 표시 설정을 기준으로 합니다."
                                )
                        else:
                            st.warning(
                                "서버 정의를 확인할 수 없거나 정의 외 획득이 아닙니다. 화면만으로 판정하지 않습니다."
                            )
                        st.caption(
                            "첨부 화면이 해당 사건·시점과 일치하는지는 검증되지 않았습니다. 화면상 획득 안내는 실제 획득 성공의 증거가 아닙니다."
                        )
                    focused = read_focused_analysis(event_key, evidence["sha256"])
                    with st.expander(
                        f"화면 {index} · 아이템 안내 분석", expanded=False
                    ):
                        if focused and focused["status"] == "completed":
                            st.markdown("**화면의 아이템 안내 분석 · AI 의견**")
                            for line in focused["report"]["visible_observations"]:
                                st.write("• " + line)
                            for line in focused["report"]["limitations"]:
                                st.caption("한계: " + line)
                        elif focused:
                            st.warning(
                                "화면의 아이템 안내 분석이 실패했거나 진행 상태를 확인해야 합니다. 자동 재시도하지 않습니다."
                            )
                        else:
                            with st.form(
                                "vision_focus_" + event_key + evidence["sha256"]
                            ):
                                focus_safe = st.checkbox(
                                    "격리 PIE 게임 화면이며 계정 정보가 없음을 확인했습니다."
                                )
                                focus_submit = st.form_submit_button(
                                    "아이템 안내 자세히 분석 (OpenAI 유료 1회)"
                                )
                                if focus_submit and not focus_safe:
                                    st.warning("이미지의 전송 범위를 확인해 주세요.")
                                elif focus_submit:
                                    try:
                                        from gameops.investigations.openai_gateway import (
                                            OpenAIResponsesModel,
                                            build_openai_client,
                                        )
                                        from gameops.storage.database import (
                                            create_agent_engine,
                                        )

                                        engine = create_agent_engine()
                                        try:
                                            with st.spinner("아이템 안내 분석 중..."):
                                                ok = analyze_once(
                                                    event_key,
                                                    evidence["sha256"],
                                                    OpenAIResponsesModel(
                                                        engine,
                                                        build_openai_client(
                                                            timeout_seconds=45.0
                                                        ),
                                                    ),
                                                    focus=True,
                                                )
                                        finally:
                                            engine.dispose()
                                        if ok:
                                            st.success(
                                                "아이템 안내 분석이 완료됐습니다."
                                            )
                                        else:
                                            st.warning(
                                                "분석 실패 또는 이미 요청됐습니다. 자동 재시도하지 않습니다."
                                            )
                                    except Exception:  # noqa: BLE001 - no credentials, image or provider details
                                        st.warning(
                                            "분석을 시작하지 못했습니다. 예산과 설정을 확인하세요."
                                        )

                    with st.expander(f"화면 {index} · 전체 화면 분석", expanded=False):
                        analysis = read_analysis(event_key, evidence["sha256"])
                        if analysis and analysis["status"] == "completed":
                            report = analysis["report"]
                            st.markdown("**화면 분석 · AI 의견**")
                            for title, key in (
                                ("보이는 내용", "visible_observations"),
                                ("판단 한계", "limitations"),
                                ("추가 확인", "recommended_checks"),
                            ):
                                st.caption(title)
                                for text in report[key]:
                                    st.write("• " + text)
                        else:
                            retry = bool(analysis)
                            if analysis:
                                st.warning(
                                    "이전 호출의 처리·과금 여부가 불확실할 수 있습니다. 자동 재전송하지 않습니다."
                                )
                                if (
                                    analysis.get("error_code")
                                    == "provider_timeout_uncertain"
                                ):
                                    st.caption(
                                        "응답 시간 초과로 결과를 확인하지 못했습니다."
                                    )
                            if analysis and (
                                analysis["status"] != "failed"
                                or analysis.get("retry_used")
                            ):
                                st.caption("이 이미지의 추가 요청은 제한됩니다.")
                            else:
                                with st.form(
                                    "vision_" + event_key + evidence["sha256"]
                                ):
                                    safe = st.checkbox(
                                        "격리 PIE 화면이며 계정 정보가 없음을 확인했습니다."
                                    )
                                    label = (
                                        "동일 이미지 수동 재시도 1회 (추가 과금 가능)"
                                        if retry
                                        else "OpenAI 화면 분석 1회 (유료)"
                                    )
                                    run_vision = st.form_submit_button(label)
                                    if run_vision and not safe:
                                        st.warning("전송할 이미지를 확인해 주세요.")
                                    elif run_vision:
                                        try:
                                            from gameops.investigations.openai_gateway import (
                                                OpenAIResponsesModel,
                                                build_openai_client,
                                            )
                                            from gameops.storage.database import (
                                                create_agent_engine,
                                            )

                                            engine = create_agent_engine()
                                            try:
                                                with st.spinner("화면 분석 중..."):
                                                    completed = analyze_once(
                                                        event_key,
                                                        evidence["sha256"],
                                                        OpenAIResponsesModel(
                                                            engine,
                                                            build_openai_client(
                                                                timeout_seconds=45.0
                                                            ),
                                                        ),
                                                        retry=retry,
                                                    )
                                            finally:
                                                engine.dispose()
                                            if completed:
                                                st.success(
                                                    "화면 분석 완료. 잠시 후 결과가 표시됩니다."
                                                )
                                            else:
                                                st.warning(
                                                    "분석에 실패했거나 이미 요청됐습니다. 자동 재시도하지 않습니다."
                                                )
                                        except Exception:  # noqa: BLE001 - protect configuration and image contents
                                            st.warning(
                                                "화면 분석을 시작하지 못했습니다. 예산과 설정을 확인하세요."
                                            )
            except (ValueError, OSError):
                st.warning(
                    "화면을 저장하거나 읽지 못했습니다. PNG/JPEG와 파일 크기를 확인하세요."
                )
            except Exception:  # noqa: BLE001 - do not expose local paths or database details
                st.warning("화면 증거를 불러오지 못했습니다.")
            with st.expander("관리자 조치 · 격리 시험 전용", expanded=False):
                st.markdown("**관리자 조치 · 격리 시험 전용**")
                st.caption(
                    "계정 5분 차단을 서버에 요청합니다. AI가 자동으로 조치하지 않습니다."
                )
                try:
                    from gameops.scenarios.isolated_moderation import read_action

                    action = read_action(event_key)
                    if action and action["status"] == "applied":
                        st.success(
                            f"서버 차단 적용 · 만료(UTC): {action['expires_utc']}"
                        )
                    elif action and action["status"] == "pending":
                        st.info("요청 기록됨 · 서버 처리 대기")
                    elif action:
                        st.warning("요청 처리 상태: " + str(action["status"]))
                except Exception:  # noqa: BLE001 - avoid disclosing DB details
                    st.warning("조치 상태를 확인할 수 없습니다.")
                if os.environ.get("S1_TEST_MODERATION_AGENT") != "1":
                    st.info("격리 시험 조치 모드가 꺼져 있습니다.")
                with st.form("moderation_" + event_key):
                    confirmed = st.checkbox("조사 결과와 대상 플레이어를 확인했습니다.")
                    submit = st.form_submit_button(
                        "5분 차단 요청",
                        disabled=os.environ.get("S1_TEST_MODERATION_AGENT") != "1",
                    )
                    if submit and not confirmed:
                        st.warning("대상과 조사 결과를 확인해 주세요.")
                    elif submit:
                        try:
                            from gameops.scenarios.isolated_moderation import (
                                request_suspension,
                            )

                            st.info(request_suspension(event_key, actor))
                        except Exception:  # noqa: BLE001 - do not expose sensitive error contents
                            st.error(
                                "차단 요청을 기록하지 못했습니다. 격리 시험 설정과 서버 상태를 확인하세요."
                            )
        elif record and record["status"] == "running":
            st.caption("조사가 진행 중입니다. 자동 재시도는 하지 않습니다.")
        elif record and record["status"] == "failed":
            st.warning("조사가 중단됐습니다. 비용과 원인 확인 후 다시 진행해야 합니다.")
            detail = {
                "role_response_incomplete": "AI 응답이 완성되지 않았습니다. 출력 제한 또는 서비스 상태를 확인하세요.",
                "role_response_invalid": "AI 응답 형식이 올바르지 않았습니다.",
                "role_handoff_invalid": "역할 간 전달 형식이 올바르지 않았습니다.",
                "provider_timeout_uncertain": "응답 시간 초과로 호출 결과와 과금 여부가 불확실합니다.",
                "provider_request_uncertain": "호출 결과와 과금 여부가 불확실합니다.",
            }
            st.caption(
                detail.get(
                    record.get("error_code"),
                    "기존 오류에는 세부 원인이 저장되지 않았습니다.",
                )
            )
        else:
            st.info("아직 조사 작업이 시작되지 않았습니다.")

    progress()


@st.fragment(run_every=5)
def show_isolated_drop_signals():
    from gameops.scenarios.drop_auto_investigation import get_report, recent_reports
    from gameops.scenarios.isolated_outbox_store import unexpected_drop_candidates
    from gameops.scenarios.worker_visibility import worker_detected
    from gameops.scenarios.worker_control import start_worker, request_stop, stop_requested

    result = unexpected_drop_candidates()
    st.caption("격리 시험 전용 · Dusk 드랍 정의 v1 비교 · 최근 5분")
    worker = worker_detected()
    if worker is True:
        if stop_requested():
            st.caption("자동 조사: 종료 요청됨 · 진행 중인 사건을 마친 뒤 종료")
        else:
            st.caption("자동 조사: 켜짐 · 설정한 호출 한도에 도달하면 종료")
            if st.button("자동 조사 끄기", key="drop_worker_stop"):
                if request_stop():
                    st.rerun(scope="fragment")
    elif worker is False:
        st.caption("자동 조사: 꺼짐 · 새 사건은 자동 분석되지 않음")
        with st.expander("자동 조사 켜기"):
            st.caption("격리 아이템 텍스트 조사 전용 · OpenAI 유료 호출 · 실패 시 자동 재시도 없음. 화면 캡처·VLM 작업자는 별도입니다.")
            with st.form("start_drop_worker"):
                cases = st.selectbox("최대 조사 사건 수", [1, 3], format_func=lambda n: f"{n}건 · 최대 {n * 3}회 호출")
                approved = st.checkbox("선택한 한도 내 유료 호출을 허용합니다.")
                start = st.form_submit_button("자동 조사 시작")
                if start:
                    if not approved:
                        st.error("유료 호출 허용을 먼저 확인해 주세요.")
                    else:
                        try:
                            start_worker(cases * 3)
                            st.success("작업자를 시작했습니다. 잠시 후 상태가 갱신됩니다.")
                        except (OSError, RuntimeError, ValueError):
                            st.error("작업자를 시작할 수 없습니다. 기존 작업자와 격리 환경을 확인해 주세요.")
    else:
        st.caption("자동 조사: 상태 확인 불가 · 시작 및 정지 기능 잠김")
    for item in result["items"]:
        st.warning(f"시험 플레이어 {item['actor'][:8]} · 드랍 정의 외 아이템 획득 감지")
        st.caption(
            f"몬스터 {item['monster_id']} · 아이템 {item['item_id']} · 정의 버전 {item['drop_table_version']} · {item['occurred_utc']}"
        )
        investigation = get_report(item["event_key"])
        if st.button("조사 과정 보기", key="investigation_" + item["event_key"]):
            show_investigation_dialog(item["event_key"], item["actor"])
        if investigation and investigation["status"] == "completed":
            with st.expander("AI 조사 결과"):
                st.caption("격리 시험 · AI의 원인 후보는 확정 사실이 아닙니다.")
                report = investigation["report"]
                for title, key in (
                    ("원인 후보", "hypotheses"),
                    ("판단 한계", "limitations"),
                    ("추가 확인", "recommended_checks"),
                ):
                    st.markdown(f"**{title}**")
                    for line in report[key]:
                        st.write("• " + line)
        elif investigation:
            st.caption("AI 조사 상태: " + investigation["status"])
        else:
            st.caption("AI 조사 작업 없음 · 자동 조사 작업자 실행 필요")
    if result["status"] != "polling":
        st.info("수집 또는 정의 근거 불완전 · 전체 징후 판단 불가")
    elif not result["items"]:
        st.info("현재 기준에서 확인된 이상 징후 없음")
    st.caption("가명 표시 · 부정행위 확정 아님 · 5초마다 갱신")
    with st.expander("이전 AI 조사 결과"):
        records = recent_reports()
        if not records:
            st.info("저장된 격리 조사 결과 없음")
        for entry in records:
            st.markdown(
                f"**시험 플레이어 {entry['actor'][:8]} · {entry['occurred_utc']}**"
            )
            if st.button("역할별 조사 내역 보기", key="history_" + entry["event_key"]):
                show_investigation_dialog(entry["event_key"], entry["actor"])
            for title, key in (
                ("원인 후보", "hypotheses"),
                ("판단 한계", "limitations"),
                ("추가 확인", "recommended_checks"),
            ):
                st.caption(title)
                for line in entry["report"][key]:
                    st.write("• " + line)


def latest_run_points(points):
    if not points:
        return []
    run_id = points[-1].get("run_id")
    return [point for point in points if point.get("run_id") == run_id]


def packet_rate(points):
    points = latest_run_points(points)
    if len(points) < 2:
        return None
    before, after = points[-2:]
    span_ms = after.get("utc_ms", 0) - before.get("utc_ms", 0)
    old = before.get("metrics", {}).get("recv_packets_total")
    new = after.get("metrics", {}).get("recv_packets_total")
    if (
        type(old) is not int
        or type(new) is not int
        or not 0 < span_ms <= 15000
        or new < old
    ):
        return None
    return (new - old) * 1000 / span_ms


def live_frame(points):
    records = []
    for point in latest_run_points(points):
        values = point.get("metrics", {})
        records.append(
            {
                "시각": pd.to_datetime(point["utc_ms"], unit="ms", utc=True).tz_convert(
                    "Asia/Seoul"
                ),
                "연결 세션": values.get("sessions"),
                "DB 가용": values.get("db_available"),
                "DB 용량": values.get("db_capacity"),
            }
        )
    return pd.DataFrame(records)


@st.fragment(run_every=5)
def show_online_players():
    from gameops.scenarios.isolated_online_players import read_online
    result = read_online()
    st.subheader("현재 접속 플레이어")
    st.caption("격리 PIE 시험 서버 · 캐릭터 가명 · 5초 갱신")
    if result["status"] != "live":
        st.info("접속 목록을 확인할 수 없습니다 · 서버 또는 수집 상태 확인")
    elif not result["players"]:
        st.caption("현재 접속한 플레이어 없음")
    else:
        st.metric("접속 플레이어", len(result["players"]))
        for actor in result["players"]:
            st.write("● 시험 플레이어 " + actor[:8])


@st.fragment(run_every=30)
def show_airflow_pipeline():
    from gameops.scenarios.airflow_status import read_daily, read_status
    st.subheader("격리 데이터 파이프라인")
    status = read_status()
    labels = {"success": "최근 실행 성공", "failed": "최근 실행 실패", "stale": "실행 기록 오래됨", "unavailable": "실행 기록 없음"}
    st.caption("Airflow · 격리 시험 · UTC 날짜 기준 · 30초 갱신")
    st.write(labels.get(status["status"], "확인 불가"))
    if status.get("completed_utc"):
        st.caption("완료 시각(UTC): " + status["completed_utc"])
    try:
        rows = read_daily(dashboard_metrics_engine())
        if rows:
            st.dataframe(pd.DataFrame([{"날짜(UTC)": str(r['event_date']), "확정 획득": r['pickup_count'], "정의 외 획득": r['unexpected_count']} for r in rows]), hide_index=True, width="stretch")
        else:
            st.caption("집계 데이터 없음")
    except Exception:
        st.caption("집계 데이터 확인 불가")
    if status['status'] != 'success':
        st.caption("이전 집계가 남아 있을 수 있으며 현재 실행 성공을 의미하지 않습니다.")


def source_label(alert):
    if alert.get("synthetic"):
        return "합성"
    if alert.get("isolated_test"):
        return "격리 시험"
    return {"live": "실시간 수집", "replay": "과거 재생"}.get(
        alert.get("source_kind"), "미확인"
    )


def show_alerts(entries, time_label):
    st.subheader("최근 경보")
    if not entries:
        st.info("경보 데이터 없음")
        return
    labels = {"db_empty_total": "DB 연결 부족", "invalid_frames_total": "비정상 프레임"}
    rows = []
    for alert in entries[:8]:
        rule = alert.get("rule", "")
        rows.append(
            {
                "시각": time_label(alert.get("utc_ms")),
                "유형": "작업 큐 지연"
                if rule.startswith("queue_v1_")
                else labels.get(rule, "기타"),
                "출처": source_label(alert),
                "상태": "기록됨"
                if alert.get("status") == "open"
                else alert.get("status", "미확인"),
            }
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption("최근 100개 기록 중 8개 · 과거·합성·격리 시험 포함")


def show_investigation(request, alert_label, show_report, show_evidence, entries):
    st.subheader("경보 조사")
    if not entries:
        st.info("조사할 경보가 없습니다.")
        return
    default = next(
        (i for i, row in enumerate(entries) if row.get("rule") == "db_empty_total"), 0
    )
    chosen = st.selectbox("경보 선택", entries, index=default, format_func=alert_label)
    st.caption("출처: " + source_label(chosen))
    detail = request("GET", f"/alerts/{chosen['id']}")
    if not detail:
        return
    if (
        chosen.get("synthetic")
        or chosen.get("isolated_test")
        or chosen.get("source_kind") == "replay"
    ):
        st.warning("실제 운영 상태와 구분해야 하는 기록입니다: " + source_label(chosen))
    if not detail.get("investigation_supported"):
        st.info("이 유형의 AI 조사는 구현 예정입니다.")
        return
    with st.expander("경보 근거"):
        if detail.get("queue_evidence"):
            st.json(detail["queue_evidence"])
        elif detail.get("evidence"):
            show_evidence(detail["evidence"])
    provider_label = st.radio(
        "조사 방식", ["모의 조사", "OpenAI 조사 (유료)"], horizontal=True
    )
    provider = "openai" if provider_label.startswith("OpenAI") else "mock"
    if provider == "openai":
        st.warning("익명 집계 지표를 OpenAI에 전송하며 비용이 발생할 수 있습니다.")
        budget = request("GET", "/openai-budget")
        if budget and budget.get("status") != "not_initialized":
            st.caption(
                f"로컬 비용 추정 ${budget['spent_microusd'] / 1_000_000:.4f} / ${budget['limit_microusd'] / 1_000_000:.2f} · 실제 청구액과 다를 수 있음"
            )
    label = "모의 조사 실행" if provider == "mock" else "OpenAI 조사 실행 (유료)"
    if st.button(label, type="primary"):
        created = request(
            "POST", "/investigations", {"alert_id": chosen["id"], "provider": provider}
        )
        if created is not None:
            st.session_state[f"job_{chosen['id']}_{provider}"] = created["job_id"]
            st.success("조사 요청을 처리했습니다. 동일 요청은 기존 결과를 사용합니다.")
    last = (
        (detail.get("latest_jobs") or {}).get(provider)
        or detail.get("latest_job")
        or {}
    )
    fallback = last.get("id") if (last.get("provider") or "mock") == provider else None
    job_id = st.session_state.get(f"job_{chosen['id']}_{provider}", fallback)
    if job_id:
        job = request("GET", f"/investigations/{job_id}")
        if job:
            show_report(job)
    else:
        st.info("조사 결과가 없습니다.")


@st.cache_resource
def dashboard_metrics_engine():
    from gameops.storage.database import create_agent_engine
    return create_agent_engine()


@st.fragment(run_every=5)
def show_realtime_metrics(stream, time_label):
    from gameops.collection.live import live_status
    from gameops.rules.queue_rules import live_queue_status
    from gameops.web.dashboard_data import recent_live_metrics

    try:
        engine = dashboard_metrics_engine()
        live = live_status(engine, name=stream)
        queue = live_queue_status(engine, stream=stream)
        points = recent_live_metrics(engine, name=stream).get("items", [])
    except Exception:
        st.error("지표 저장소에 연결할 수 없습니다. 현재 상태를 확인할 수 없습니다.")
        return
    current = bool(live.get("status") == "polling" and points)
    st.caption("5초 자동 갱신 · " + ("격리 PIE 시험 서버" if stream == "isolated_pie" else "로컬 게임 서버"))
    st.caption("실시간 수집" if current else "수집 지연 또는 데이터 없음 · 현재 상태 미확인")
    latest = points[-1]["metrics"] if current else {}
    rate = packet_rate(points) if current else None
    second = queue.get("second") if current else None
    ratio = 100 * second["slow"] / second["total"] if second and second.get("total") else None
    cards = st.columns(4)
    cards[0].metric("연결 세션", str(latest.get("sessions", "—")), border=True)
    cards[1].metric("수신 패킷 / 초", f"{rate:.1f}" if rate is not None else "—", border=True)
    cards[2].metric("큐 대기 > 100ms", f"{ratio:.1f}%" if ratio is not None else "판단 불가", help=QUEUE_LABELS.get(queue.get("status"), "판단 불가"), border=True)
    cards[3].metric("DB 가용 / 전체", f"{latest.get('db_available', '—')} / {latest.get('db_capacity', '—')}", border=True)
    st.caption(f"수집: {live.get('status', '미확인')} · 마지막 표본: {time_label(points[-1]['utc_ms']) if points else '데이터 없음'}")
    if points and not current:
        st.warning("그래프는 마지막 저장값입니다. 현재 서버 상태가 아닙니다.")
    frame = live_frame(points)
    left, right = st.columns(2)
    with left.container(border=True):
        st.subheader("연결 세션 추이")
        if not frame.empty and frame["연결 세션"].notna().any():
            st.line_chart(frame.set_index("시각")[["연결 세션"]], height=210)
        else: st.info("데이터 없음")
    with right.container(border=True):
        st.subheader("DB 연결 현황")
        if not frame.empty and frame[["DB 가용", "DB 용량"]].notna().any().any():
            st.line_chart(frame.set_index("시각")[["DB 가용", "DB 용량"]], height=210)
        else: st.info("데이터 없음")


def render_dashboard(request, alert_label, show_report, show_evidence, time_label):
    st.set_page_config(page_title="S1 GameOps", layout="wide")
    st.markdown(
        """
        <style>
        [data-stale="true"] {opacity: 1 !important;}
        /* Keep refreshes legible instead of dimming stale fragment content. */
        [data-stale="true"] {opacity: 1 !important;}
        [data-testid="stSidebar"] {background: #151e32; border-right: 1px solid #2b3851;}
        [data-testid="stSidebar"] [data-testid="stButton"] button {
            justify-content: flex-start; border-radius: 6px; padding: 10px 14px;
        }
        [data-testid="stSidebar"] [data-testid="stButton"] button[kind="secondary"] {
            background: transparent; border-color: transparent; color: #c3cfe2;
        }
        [data-testid="stVerticalBlockBorderWrapper"] {
            background: #1b2742; border-radius: 10px;
        }
        [data-testid="stVerticalBlockBorderWrapper"] > div {
            border-color: #425576; border-radius: 10px;
        }
        [class*="st-key-stat_"] {background: #263652 !important; border-radius: 10px;}
        [class*="st-key-panel_"] {background: #263652 !important; border-radius: 10px;}
        [data-testid="stMetricLabel"] p {white-space: normal;}
        @media (max-width: 1100px) {
            [data-testid="stMetricValue"] {font-size: 1.35rem;}
            [data-testid="stMetricLabel"] {font-size: .78rem;}
            [data-testid="stHorizontalBlock"]:has([class*="st-key-stat_"]) {flex-wrap: wrap;}
            [data-testid="stHorizontalBlock"]:has([class*="st-key-stat_"]) > div {
                min-width: 45%; flex: 1 1 45%;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    with st.sidebar:
        st.markdown("## S1 · GAMEOPS")
        pages = [
            "통합 현황",
            "이상 탐지",
            "AI 조사",
            "게임 분석",
            "화면 분석",
            "문서 관리",
        ]
        page = st.session_state.get("dashboard_page", pages[0])
        for item in pages:
            if st.button(
                item,
                key=f"menu_{item}",
                type="primary" if page == item else "secondary",
                width="stretch",
            ):
                st.session_state.dashboard_page = item
                st.rerun()
        st.caption("LOCAL · 운영 보조")
    st.title("GameOps 운영 조사")
    st.caption("서버 지표와 경보를 확인합니다 · 지표 5초 자동 갱신")
    _top_left, top_right = st.columns([8, 1])
    with top_right:
        if st.button("새로고침"):
            st.rerun()
    live = request("GET", "/live-status")
    queue = request("GET", "/live-queue-status")
    series = request("GET", "/live-metrics")
    response = request("GET", "/alerts")
    entries = response.get("items", []) if response else []
    points = series.get("items", []) if series else []
    current = bool(live and live.get("status") == "polling" and points)
    if page == "통합 현황":
        selected = st.radio("지표 출처", ["격리 PIE 시험", "로컬 게임 서버"], horizontal=True)
        show_realtime_metrics("isolated_pie" if selected == "격리 PIE 시험" else "game_server_local", time_label)
        with st.container(border=True, key="panel_online"):
            show_online_players()
        with st.container(border=True, key="panel_airflow"):
            show_airflow_pipeline()
        lower_left, lower_right = st.columns([3, 2])
        with lower_left.container(border=True, key="panel_alerts"):
            show_alerts(entries, time_label)
        with lower_right.container(border=True, key="panel_players"):
            st.subheader("플레이어 이상 징후")
            show_isolated_drop_signals()
            st.caption("반복 접속 · 중복 보상: 구현 예정")
        with st.expander("경보 자세히 보기 및 조사"):
            show_investigation(
                request, alert_label, show_report, show_evidence, entries
            )
    elif page == "AI 조사":
        show_investigation(request, alert_label, show_report, show_evidence, entries)
    elif page == "이상 탐지":
        st.subheader("플레이어 이상 탐지")
        st.caption("시나리오별 시험 근거와 조사 결과를 확인합니다.")
        with st.container(border=True, key="panel_casebook"):
            from gameops.scenarios.casebook import build_cases

            cases = build_cases()
            for case in cases:
                cached = st.session_state.get(f"case_ai_{case['rule']}")
                recovery_key = f"case_recovered_{case['rule']}"
                if (
                    cached
                    and not cached.get("id")
                    and cached.get("source") == "synthetic"
                    and cached.get("provider") == "openai"
                    and not st.session_state.get(recovery_key)
                ):
                    recovered = request(
                        "POST",
                        "/synthetic-case-recover",
                        {"rule": case["rule"], "report": cached["report"]},
                    )
                    if recovered:
                        st.session_state[recovery_key] = True
                        cached["id"] = recovered["id"]
            chosen = st.selectbox(
                "시연 시나리오", cases, format_func=lambda case: case["title"]
            )
            st.warning("합성 시험 · 아래 결과는 실제 이용자나 실제 사고가 아닙니다.")
            left, right = st.columns(2)
            left.metric("관측 건수", str(chosen["count"]))
            right.metric(
                "관측 구간", f"{chosen['start_seconds']} ~ {chosen['end_seconds']}초"
            )
            st.write(
                f"**시험 대상:** {chosen['actor']} · **임시 기준:** {chosen['threshold']}"
            )
            with st.expander("근거와 조사 결과", expanded=True):
                st.write(f"**관측:** {chosen['count']}건이 시험 기준에 도달했습니다.")
                if chosen["grant_ids"]:
                    st.write("**지급 구분:** " + ", ".join(chosen["grant_ids"]))
                st.write(f"**판단 한계:** {chosen['limitations']}")
                st.write(f"**권장 확인:** {chosen['next_check']}")
                st.caption(
                    f"고유 근거 이벤트 {len(chosen['event_ids'])}건 · 중복 전송 제외"
                )
            st.caption(
                "이 조사 결과는 고정 규칙 설명입니다. AI 호출 및 자동 제재는 실행하지 않습니다."
            )
            st.caption(
                "OpenAI에는 합성 시나리오 유형, 집계 건수와 상대 구간만 전송합니다. 유료 호출 결과는 Agent DB에 저장됩니다."
            )
            if st.button("선택한 합성 사례 AI 조사 (유료)"):
                with st.spinner("합성 사례를 조사하고 있습니다…"):
                    result = request(
                        "POST",
                        "/synthetic-case-investigation",
                        {"rule": chosen["rule"]},
                    )
                if result:
                    st.session_state[f"case_ai_{chosen['rule']}"] = result
            saved = request("GET", f"/synthetic-case-reports?rule={chosen['rule']}")
            reports = saved.get("items", []) if saved else []
            result = st.session_state.get(f"case_ai_{chosen['rule']}")
            if reports:
                current_id = result.get("id") if result else None
                selected_index = next(
                    (i for i, row in enumerate(reports) if row["id"] == current_id), 0
                )
                result = st.selectbox(
                    "저장된 합성 조사 결과",
                    reports,
                    index=selected_index,
                    format_func=lambda report: (
                        f"{report['created_at']} UTC · {report['model']} · {report['id'][:8]}"
                    ),
                )
            elif saved is not None and not result:
                st.caption("이 시나리오의 저장된 조사 결과가 없습니다.")
            if result:
                st.subheader("OpenAI 조사 결과 · 합성 시험")
                if (
                    result.get("context", {}).get("storage_origin")
                    == "session_recovered_unverified"
                ):
                    st.caption(
                        "이전 브라우저 세션에서 복구한 결과 · 원본 호출 기록 별도 검증 불가"
                    )
                st.warning(
                    "AI의 분석은 가설입니다. 자동 제재나 서버 조치는 실행하지 않습니다."
                )
                if chosen["rule"] == "reconnect_frequency":
                    st.info(
                        "근거는 인증 성공 4건입니다. 연결 종료와 재연결 여부까지 확인된 것은 아닙니다. AI가 재연결로 표현했다면 위 근거를 우선하세요."
                    )
                elif chosen["rule"] == "duplicate_reward":
                    st.info(
                        "근거는 서로 다른 지급 ID 2건인 합성 사건입니다. AI가 요청 2건으로 표현했다면 위 근거를 우선하세요."
                    )
                for label, field in (
                    ("원인 후보", "hypotheses"),
                    ("판단 한계", "limitations"),
                    ("추가 확인", "recommended_checks"),
                ):
                    st.write(f"**{label}**")
                    for item in result["report"][field]:
                        st.write("- " + item)
        cards = st.columns(3)
        for card, title in zip(
            cards, ["반복 재접속", "퀘스트 중복 보상", "반복 아이템 획득"]
        ):
            with card.container(border=True):
                st.metric(title, "데이터 없음")
        with st.expander("격리 서버 시험 근거 보기", expanded=True):
            import sqlite3

            from gameops.scenarios.isolated_outbox_store import (
                collector_status,
                stored_count,
                stored_pickup_candidates,
            )
            from gameops.scenarios.isolated_scenario_evidence import load_evidence

            try:
                evidence = load_evidence()
            except (OSError, ValueError, TypeError):
                evidence = None
                st.error(
                    "격리 시험 기록을 읽을 수 없습니다. 정상 상태로 판단하지 않습니다."
                )
            if evidence:
                st.warning("격리 시험 전용 · 전체 이용자 실시간 탐지가 아닙니다.")
                st.write(f"시험 상태: {evidence['probe_status']}")
                st.write(
                    f"인증 성공 응답: {evidence['auth_count']}회 · 출처: 시험 클라이언트"
                )
                st.write(
                    f"획득 성공 응답: {evidence['pickup_responses']}회 · 서버 확정 기록 대조: {evidence['pickup_outbox_matches']}건"
                )
                try:
                    saved = stored_count()
                    st.write(
                        f"격리 시험 저장소의 고유 획득: {saved if saved is not None else '데이터 없음'}건"
                    )
                    state = collector_status()
                    st.write(
                        f"격리 수집기: {state['status']} · 마지막 확인: {state.get('updated_utc', '없음')}"
                    )
                    st.caption("수집기 상태는 서버 정상 여부를 뜻하지 않습니다.")
                    candidates = stored_pickup_candidates()
                    if candidates is not None:
                        st.write(
                            f"과거 시험 획득 빈도 후보: {len(candidates)}건 · 기준 60초 100건"
                        )
                        for candidate in candidates:
                            st.caption(
                                f"시험 가명 {candidate['actor'][:8]} · {candidate['count']}건 · {candidate['start']} ~ {candidate['end']}"
                            )
                except (OSError, ValueError, sqlite3.Error):
                    st.warning("격리 시험 저장소를 읽을 수 없습니다.")
                st.caption(
                    "관측 시각(UTC): "
                    + ", ".join(evidence["auth_times"] + evidence["pickup_times"])
                )
                st.caption("보상 중복은 합성 사고 시험만 준비됨 · 자동 제재 없음")
            else:
                st.info("격리 시험 데이터 없음")
        with st.expander("합성 시나리오 시험 보기"):
            from gameops.scenarios.scenario_demo import analyze, fixtures

            demo = analyze(fixtures())
            st.warning("합성 시험 데이터 · 실제 이용자나 실제 사고가 아닙니다.")
            names = {
                "reconnect_frequency": "인증 반복",
                "duplicate_reward": "보상 중복 가상 사고",
                "pickup_frequency": "아이템 획득 반복",
            }
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "시나리오": names[item["rule"]],
                            "시험 대상": item["actor"],
                            "확인 건수": item["count"],
                        }
                        for item in demo["alerts"]
                    ]
                ),
                hide_index=True,
                width="stretch",
            )
            st.caption(
                "예시 기준: 60초 인증 4회 · 서로 다른 보상 2건 · 60초 획득 100건"
            )
        show_alerts(entries, time_label)
    elif page == "게임 분석":
        st.subheader("퀘스트 분석 · 합성 데이터")
        st.warning("합성 시험 데이터입니다. 실제 이용자 성과나 이탈률이 아닙니다.")
        analysis = request("GET", "/synthetic-quest-analytics")
        if analysis is None:
            st.error(
                "합성 데이터 집계에 접근할 수 없습니다. 정상 0건으로 판단하지 않습니다."
            )
        elif not analysis.get("quest_data_available"):
            st.info("합성 퀘스트 데이터 없음 · 적재 후 새로고침하세요.")
        else:
            quest = analysis["quest"]
            columns = st.columns(3)
            with columns[0].container(border=True):
                st.metric("24시간 경과한 수락", f"{quest['accepted_mature']}건")
            with columns[1].container(border=True):
                st.metric("24시간 이내 보상", f"{quest['rewarded_within_24h']}건")
            with columns[2].container(border=True):
                rate = quest["reward_rate"]
                st.metric(
                    "24시간 이내 보상 비율",
                    f"{rate * 100:.1f}%" if rate is not None else "산출 불가",
                )
            st.caption(
                f"수락 기간(UTC): {analysis['cohort_start_utc']} 이상 ~ {analysis['cohort_end_exclusive_utc']} 미만 · 관측 기준: {analysis['as_of_utc']}"
            )
            st.caption(
                "보상 시각은 수락 이상, 수락 후 24시간 미만. 분모는 24시간이 경과한 고유 수락 건입니다. 분모 0건은 산출 불가입니다."
            )
            st.caption(
                "동일 이벤트 ID의 재전송은 적재 시 중복 제거합니다. 24시간 후 보상은 이 비율에 포함되지 않으며 영구 미완료를 뜻하지 않습니다."
            )
            st.write(
                f"24시간 내 미보상: {quest['not_rewarded_within_24h']}건 · 관측 기간 미경과: {quest['immature']}건 · 수락 없는 보상: {quest['orphan_rewards']}건"
            )
        st.caption("아이템 획득 분석: 구현 예정")
    elif page == "문서 관리":
        from gameops.rag import catalog

        st.subheader("문서 관리 · 로컬 RAG")
        st.caption(
            "등록 문서는 이 PC에만 저장됩니다. 승인된 S1 규칙 문서만 AI 조사에 전달됩니다."
        )
        try:
            catalog.ensure_builtins()
            with st.form("register_pdf", clear_on_submit=True):
                uploaded = st.file_uploader(
                    "검색할 PDF 추가 (최대 8MB, 40쪽)", type=["pdf"]
                )
                add_pdf = st.form_submit_button("로컬 등록")
                if add_pdf:
                    if uploaded is None:
                        st.warning("PDF를 선택해 주세요.")
                    else:
                        _, added = catalog.register_pdf(
                            uploaded.name, uploaded.getvalue()
                        )
                        st.success(
                            "등록했습니다. 새 문서는 로컬 검색 전용입니다."
                            if added
                            else "이미 등록된 문서입니다."
                        )
            for doc in catalog.documents():
                with st.container(border=True):
                    st.markdown("**" + escape(doc["name"]) + "**")
                    st.caption(
                        f"{doc['pages']}쪽 · "
                        + (
                            "AI 전달 승인된 S1 규칙"
                            if doc["approved"]
                            else "로컬 검색 전용"
                        )
                    )
                    st.download_button(
                        "PDF 보기 / 다운로드",
                        data=catalog.get_pdf(doc["id"]),
                        file_name=doc["name"],
                        mime="application/pdf",
                        key="doc_download_" + doc["id"],
                    )
            with st.form("document_search"):
                query = st.text_input(
                    "문서 내용 검색",
                    max_chars=200,
                    placeholder="예: Dusk 20003 드랍 규칙",
                )
                submit = st.form_submit_button("검색")
            if submit:
                results = catalog.search(query, limit=5)
                if not results:
                    st.info("검색 결과가 없습니다.")
                for row in results:
                    with st.container(border=True):
                        st.markdown(f"**{escape(row['name'])} · {row['page']}쪽**")
                        st.caption(
                            "AI 전달 승인" if row["approved"] else "로컬 검색 전용"
                        )
                        st.write(row["excerpt"])
        except ValueError as exc:
            st.warning(str(exc))
        except Exception:  # noqa: BLE001 - protect local paths and document content
            st.error("문서를 읽거나 저장할 수 없습니다.")
    else:
        st.subheader("플레이어 화면 분석")
        st.caption("격리 시험 사건에 연결한 화면과 분석 결과를 확인합니다.")
        st.info("격리 PIE 화면 자동 캡처는 시험 설정을 켠 경우에만 동작합니다. 자동 분석은 별도 유료 작업자 실행이 필요합니다.")
        from gameops.scenarios.drop_auto_investigation import recent_reports, history_actors
        from gameops.scenarios.screen_evidence import list_images
        from gameops.scenarios.screen_vision import read_analysis, read_focused_analysis
        from gameops.scenarios.isolated_online_players import read_online

        online = read_online()
        mode = st.radio("플레이어 범위", ["현재 접속", "이전 기록"], horizontal=True)
        if mode == "현재 접속":
            if online["status"] != "live":
                st.info("현재 접속 목록을 확인할 수 없습니다. 새로고침 또는 격리 서버 상태를 확인해 주세요.")
            actors = online["players"] if online["status"] == "live" else []
        else:
            actors = history_actors()
        actor = st.selectbox("플레이어 선택", actors, index=None, placeholder="플레이어를 선택하세요", format_func=lambda x: "시험 플레이어 " + x[:8]) if actors else None
        if not actors:
            st.info("선택할 플레이어가 없습니다.")
        elif actor is None:
            st.caption("선택한 플레이어의 화면 기록만 표시합니다.")
        selected_cases = recent_reports(limit=20, actor=actor) if actor else []
        if actor:
            st.caption("선택한 플레이어의 최근 완료 사건 최대 20건")
        if actor and not selected_cases:
            st.info("선택한 플레이어의 화면 분석 사건이 없습니다.")
        for case in selected_cases:
            with st.container(border=True):
                st.markdown(f"**시험 플레이어 {case['actor'][:8]}**")
                st.caption("사건 시각(UTC): " + case["occurred_utc"])
                images = list_images(case["event_key"])
                if not images:
                    st.caption("연결된 화면 없음")
                for index, evidence in enumerate(images, 1):
                    captured = evidence.get("auto_captured_utc")
                    st.image(evidence["image"], caption=f"{'자동 캡처' if captured else '수동 첨부'} {index} · 저장 시각 {evidence['attached_utc']}")
                    if captured:
                        st.caption("획득 확정 후 파일 기록 시각(UTC): " + captured + " · 화면은 획득 요청 직전에 캡처. 드랍·플레이어·시각 기준으로 연결하며 화면 진위는 별도 검증되지 않음")
                    report = read_focused_analysis(case["event_key"], evidence["sha256"]) or read_analysis(case["event_key"], evidence["sha256"])
                    if report and report.get("report"):
                        with st.expander("화면 분석 결과"):
                            for heading, field in (("보이는 내용", "visible_observations"), ("판단 한계", "limitations"), ("추가 확인", "recommended_checks")):
                                st.markdown("**" + heading + "**")
                                for text in report["report"].get(field, []):
                                    st.write("• " + text)
                    else:
                        st.caption("완료된 화면 분석 없음")
                if st.button("사건 열기 · 화면 첨부 및 분석", key="screen_case_" + case["event_key"]):
                    show_investigation_dialog(case["event_key"], case["actor"])
        st.caption("첨부 화면과 사건의 촬영 시각·플레이어 일치는 자동 검증되지 않습니다.")
