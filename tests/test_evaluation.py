from gameops.investigations.evaluation import assess_report


def fixture():
    evidence = {
        "before": 2,
        "after": 5,
        "delta": 3,
        "previous_sample_id": 1,
        "current_sample_id": 2,
        "source_kind": "replay",
    }
    job = {
        "id": 10,
        "alert_id": 20,
        "status": "completed",
        "provider": "openai",
        "observed_facts": {
            "model_called": True,
            "analysis_generated": True,
            "facts": [
                {
                    "metric": "db_empty_total",
                    "before": 2,
                    "after": 5,
                    "increase": 3,
                    "sample_ids": [1, 2],
                }
            ],
        },
        "limitations": ["과거 기록 재생"],
        "hypotheses": ["연결 경쟁 가능성"],
        "recommended_checks": ["로그 확인"],
        "evidence_refs": {
            "tool_trace": [
                {"tool": n, "status": s}
                for n, s in [
                    ("get_alert", "ok"),
                    ("get_metrics_window", "ok"),
                    ("compare_db_failures", "ok"),
                    ("submit_report", "validated"),
                ]
            ]
        },
    }
    return job, evidence


def test_evaluation_checks_facts_but_never_claims_language_safety():
    job, evidence = fixture()
    report = assess_report(job, evidence)
    assert all(check["status"] == "pass" for check in report["checks"])
    assert report["keyword_review"]["status"] == "manual_review_required"
    job["observed_facts"]["facts"][0]["increase"] = 999
    job["recommended_checks"] = ["서버를 재시작하세요"]
    report = assess_report(job, evidence)
    assert (
        next(x for x in report["checks"] if x["check"] == "counter_matches_evidence")[
            "status"
        ]
        == "fail"
    )
    assert "재시작" in report["keyword_review"]["matches"]


def test_old_template_does_not_pass_as_generated_analysis():
    job, evidence = fixture()
    job["observed_facts"].pop("analysis_generated")
    report = assess_report(job, evidence)
    assert (
        next(x for x in report["checks"] if x["check"] == "openai_generated_analysis")[
            "status"
        ]
        == "fail"
    )
