from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
)

metadata = MetaData()

sources = Table(
    "metric_sources",
    metadata,
    Column("source_id", String(64), primary_key=True),
    Column("source_kind", String(16), nullable=False),
    Column("source_path", Text, nullable=False),
    Column("content_bytes", BigInteger, nullable=False),
    Column("line_count", Integer, nullable=False),
    Column("valid_lines", Integer, nullable=False),
    Column("invalid_lines", Integer, nullable=False),
    Column(
        "created_at", DateTime, nullable=False, server_default=func.current_timestamp()
    ),
)
collections = Table(
    "collection_runs",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column(
        "source_id", String(64), ForeignKey("metric_sources.source_id"), nullable=False
    ),
    Column("status", String(24), nullable=False),
    Column("samples_added", Integer, nullable=False),
    Column("alerts_added", Integer, nullable=False),
    Column(
        "created_at", DateTime, nullable=False, server_default=func.current_timestamp()
    ),
)
live_streams = Table(
    "live_streams",
    metadata,
    Column("name", String(64), primary_key=True),
    Column("path", Text, nullable=False),
    Column("source_id", String(64), ForeignKey("metric_sources.source_id")),
    Column("device", BigInteger),
    Column("inode", BigInteger),
    Column("byte_offset", BigInteger, nullable=False, server_default="0"),
    Column("line_number", BigInteger, nullable=False, server_default="0"),
    Column("checkpoint", String(64), nullable=False, server_default=""),
    Column("last_poll_utc", DateTime),
    Column("last_sample_utc_ms", BigInteger),
    Column("status", String(24), nullable=False, server_default="not_started"),
)
issues = Table(
    "collection_issues",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column(
        "source_id", String(64), ForeignKey("metric_sources.source_id"), nullable=False
    ),
    Column("line_number", Integer, nullable=False),
    Column("code", String(32), nullable=False),
    UniqueConstraint("source_id", "line_number", name="uq_issue_source_line"),
)
runs = Table(
    "server_runs",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column(
        "source_id", String(64), ForeignKey("metric_sources.source_id"), nullable=False
    ),
    Column("pid", BigInteger, nullable=False),
    Column("boot_utc_ms", BigInteger, nullable=False),
    UniqueConstraint("source_id", "pid", "boot_utc_ms", name="uq_source_run"),
)
samples = Table(
    "metric_samples",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column(
        "source_id", String(64), ForeignKey("metric_sources.source_id"), nullable=False
    ),
    Column("run_id", BigInteger, ForeignKey("server_runs.id"), nullable=False),
    Column("line_number", Integer, nullable=False),
    Column("utc_ms", BigInteger, nullable=False),
    Column("metrics", JSON, nullable=False),
    UniqueConstraint("source_id", "line_number", name="uq_source_line"),
    Index("ix_run_time", "run_id", "utc_ms"),
)
alerts = Table(
    "alerts",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("run_id", BigInteger, ForeignKey("server_runs.id"), nullable=False),
    Column(
        "previous_sample_id",
        BigInteger,
        ForeignKey("metric_samples.id"),
        nullable=False,
    ),
    Column(
        "current_sample_id", BigInteger, ForeignKey("metric_samples.id"), nullable=False
    ),
    Column("rule", String(48), nullable=False),
    Column("observed_delta", BigInteger, nullable=False),
    Column("status", String(16), nullable=False, server_default="open"),
    UniqueConstraint("current_sample_id", "rule", name="uq_alert_sample_rule"),
)
queue_evidence = Table(
    "queue_alert_evidence",
    metadata,
    Column("alert_id", BigInteger, ForeignKey("alerts.id"), primary_key=True),
    Column(
        "first_sample_id", BigInteger, ForeignKey("metric_samples.id"), nullable=False
    ),
    Column("first_slow", BigInteger, nullable=False),
    Column("first_total", BigInteger, nullable=False),
    Column("second_slow", BigInteger, nullable=False),
    Column("second_total", BigInteger, nullable=False),
    Column("min_samples", Integer, nullable=False),
    Column("slow_percent", Integer, nullable=False),
    Column("max_gap_ms", Integer, nullable=False),
)
queue_live_state = Table(
    "queue_live_state",
    metadata,
    Column("run_id", BigInteger, ForeignKey("server_runs.id"), primary_key=True),
    Column("rule", String(48), primary_key=True),
    Column(
        "last_sample_id", BigInteger, ForeignKey("metric_samples.id"), nullable=False
    ),
    Column("first_sample_id", BigInteger, ForeignKey("metric_samples.id")),
    Column("first_slow", BigInteger),
    Column("first_total", BigInteger),
    Column("active", Integer, nullable=False, server_default="0"),
)
jobs = Table(
    "investigation_jobs",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("alert_id", BigInteger, ForeignKey("alerts.id"), nullable=False),
    Column("request_key", String(64), nullable=False, unique=True),
    Column("status", String(16), nullable=False),
    Column(
        "created_at", DateTime, nullable=False, server_default=func.current_timestamp()
    ),
    Column("started_at", DateTime),
    Column("finished_at", DateTime),
    Column("error_code", String(64)),
    CheckConstraint(
        "status IN ('pending','running','completed','failed')", name="ck_job_status"
    ),
)
reports = Table(
    "investigation_reports",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column(
        "job_id",
        BigInteger,
        ForeignKey("investigation_jobs.id"),
        nullable=False,
        unique=True,
    ),
    Column("observed_facts", JSON, nullable=False),
    Column("hypotheses", JSON, nullable=False),
    Column("limitations", JSON, nullable=False),
    Column("recommended_checks", JSON, nullable=False),
    Column("evidence_refs", JSON, nullable=False),
    Column(
        "created_at", DateTime, nullable=False, server_default=func.current_timestamp()
    ),
)
job_modes = Table(
    "investigation_job_modes",
    metadata,
    Column("job_id", BigInteger, ForeignKey("investigation_jobs.id"), primary_key=True),
    Column("provider", String(16), nullable=False),
    CheckConstraint("provider IN ('mock','openai')", name="ck_job_provider"),
)

# Dedicated local accounting, not an authoritative OpenAI billing ledger.
provider_budget = Table(
    "provider_budget",
    metadata,
    Column("name", String(32), primary_key=True),
    Column("limit_microusd", BigInteger, nullable=False),
    Column("spent_microusd", BigInteger, nullable=False, server_default="0"),
    Column("reserved_microusd", BigInteger, nullable=False, server_default="0"),
)
provider_calls = Table(
    "provider_calls",
    metadata,
    Column("id", String(36), primary_key=True),
    Column(
        "budget_name", String(32), ForeignKey("provider_budget.name"), nullable=False
    ),
    Column("model", String(64), nullable=False),
    Column("status", String(16), nullable=False),
    Column("reserved_microusd", BigInteger, nullable=False),
    Column("charged_microusd", BigInteger),
    Column("input_tokens", BigInteger),
    Column("output_tokens", BigInteger),
    Column(
        "created_at", DateTime, nullable=False, server_default=func.current_timestamp()
    ),
)
provider_call_jobs = Table(
    "provider_call_jobs",
    metadata,
    Column("call_id", String(36), ForeignKey("provider_calls.id"), primary_key=True),
    Column("job_id", BigInteger, ForeignKey("investigation_jobs.id"), nullable=False),
    Index("ix_provider_call_job", "job_id"),
)

analytics_demo_events = Table(
    "analytics_demo_events",
    metadata,
    Column("dataset", String(40), primary_key=True),
    Column("event_id", String(64), primary_key=True),
    Column("kind", String(32), nullable=False),
    Column("unit_id", String(64), nullable=False),
    Column("definition_id", Integer, nullable=False),
    Column("occurred_utc", DateTime, nullable=False),
    Index("ix_demo_kind_time", "dataset", "kind", "occurred_utc"),
)

scenario_reports = Table(
    "synthetic_scenario_reports",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("rule", String(32), nullable=False),
    Column("source", String(16), nullable=False),
    Column("provider", String(16), nullable=False),
    Column("model", String(64), nullable=False),
    Column("context", JSON, nullable=False),
    Column("report", JSON, nullable=False),
    Column(
        "created_at", DateTime, nullable=False, server_default=func.current_timestamp()
    ),
    CheckConstraint("source = 'synthetic'", name="ck_scenario_report_source"),
    CheckConstraint("provider = 'openai'", name="ck_scenario_report_provider"),
    Index("ix_scenario_report_rule_time", "rule", "created_at"),
)
