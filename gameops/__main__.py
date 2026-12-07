import argparse
import json
import sys
import time
from pathlib import Path

from gameops.collection.replay import import_snapshot, list_alerts, list_summary
from gameops.investigations.investigation import (
    process_investigation,
    read_investigation,
    recover_interrupted,
    request_investigation,
)
from gameops.investigations.provider_budget import status as provider_budget_status
from gameops.rules.queue_rules import QueuePolicy, evaluate_queue, list_queue_alerts
from gameops.storage.database import create_agent_engine
from gameops.storage.schema import metadata


def main():
    parser = argparse.ArgumentParser(
        description="GameOpsAgent replay; uses only the dedicated local agent DB"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init-db", help="Create agent-owned tables if absent")
    replay = commands.add_parser("replay", help="Replay a bounded JSONL file snapshot")
    replay.add_argument("path", type=Path)
    live = commands.add_parser(
        "collect-live", help="Poll an explicit local metrics file until interrupted"
    )
    live.add_argument("path", type=Path)
    live.add_argument("--interval", type=int, default=5, choices=range(1, 11))
    live.add_argument(
        "--stream",
        choices=("game_server_local", "isolated_test", "isolated_queue_test", "isolated_pie"),
        default="game_server_local",
    )
    live.add_argument("--once", action="store_true", help="Poll just once")
    status_parser = commands.add_parser(
        "live-status", help="Show collector freshness, not game-server health"
    )
    status_parser.add_argument(
        "--stream",
        choices=("game_server_local", "isolated_test", "isolated_queue_test", "isolated_pie"),
        default="game_server_local",
    )
    commands.add_parser("sources", help="List imported sources")
    commands.add_parser(
        "analytics-demo-ingest", help="Load only built-in synthetic analytics fixtures"
    )
    commands.add_parser(
        "analytics-demo-report", help="Show synthetic quest and potion analytics"
    )
    commands.add_parser("alerts", help="List detected alerts and evidence sample IDs")
    commands.add_parser(
        "queue-alerts", help="List queue delay alerts with two-window evidence"
    )
    investigate = commands.add_parser(
        "investigate", help="Create and run a mock DB-pool investigation"
    )
    investigate.add_argument("alert_id", type=int)
    investigate.add_argument("--request-key", help="Optional stable idempotency key")
    investigate.add_argument(
        "--provider",
        choices=("mock", "openai"),
        default="mock",
        help="openai sends approved anonymized aggregates and may incur charges",
    )
    show_job = commands.add_parser(
        "investigation", help="Show a job and its mock report"
    )
    show_job.add_argument("job_id", type=int)
    evaluate = commands.add_parser(
        "evaluate-job", help="Check a stored report without calling a model"
    )
    evaluate.add_argument("job_id", type=int)
    commands.add_parser(
        "openai-budget", help="Show local conservative OpenAI budget accounting"
    )
    recover = commands.add_parser(
        "recover-job", help="Mark one stale running job interrupted"
    )
    recover.add_argument("job_id", type=int)
    recover.add_argument("--older-than-seconds", type=int, default=300)
    queue = commands.add_parser(
        "evaluate-queue",
        help="Evaluate stored replay snapshots for sustained queue delay",
    )
    queue.add_argument("--source", help="Optional source SHA-256")
    queue.add_argument("--min-samples", type=int, default=100)
    queue.add_argument("--slow-percent", type=int, default=10)
    queue.add_argument("--max-gap-ms", type=int, default=15000)
    args = parser.parse_args()
    engine = None
    exit_code = 0
    try:
        engine = create_agent_engine()
        if args.command == "init-db":
            metadata.create_all(engine)
            result = {
                "status": "ready",
                "database": "gameops_agent",
                "tables": sorted(metadata.tables),
            }
        elif args.command == "replay":
            result = import_snapshot(engine, args.path)
        elif args.command == "collect-live":
            from gameops.collection.live import collect_once

            while True:
                result = collect_once(engine, args.path, name=args.stream)
                print(json.dumps(result, ensure_ascii=False), flush=True)
                if args.once:
                    return 0
                time.sleep(args.interval)
        elif args.command == "live-status":
            from gameops.collection.live import live_status

            result = live_status(engine, name=args.stream)
        elif args.command == "sources":
            result = list_summary(engine)
        elif args.command == "analytics-demo-ingest":
            from gameops.scenarios.analytics_demo import ingest_synthetic

            result = ingest_synthetic(engine)
        elif args.command == "analytics-demo-report":
            from gameops.scenarios.analytics_demo import report_synthetic

            result = report_synthetic(engine)
        elif args.command == "evaluate-queue":
            if args.source and (
                len(args.source) != 64
                or any(c not in "0123456789abcdef" for c in args.source)
            ):
                raise ValueError("Invalid source ID")
            result = evaluate_queue(
                engine,
                QueuePolicy(args.min_samples, args.slow_percent, args.max_gap_ms),
                args.source,
            )
        elif args.command == "queue-alerts":
            result = list_queue_alerts(engine)
        elif args.command == "investigate":
            from gameops.storage.secrets import openai_api_key

            if args.provider == "openai" and not openai_api_key():
                raise ValueError("OpenAI API key is not configured")
            request = request_investigation(
                engine, args.alert_id, args.request_key, provider=args.provider
            )
            result = {
                "request": request,
                "execution": process_investigation(engine, request["job_id"]),
                "investigation": read_investigation(engine, request["job_id"]),
            }
            if result["execution"]["status"] == "failed":
                exit_code = 1
        elif args.command == "investigation":
            result = read_investigation(engine, args.job_id)
        elif args.command == "evaluate-job":
            from gameops.investigations.evaluation import evaluate_job

            result = evaluate_job(engine, args.job_id)
        elif args.command == "openai-budget":
            result = provider_budget_status(engine)
        elif args.command == "recover-job":
            result = recover_interrupted(
                engine, args.job_id, older_than_seconds=args.older_than_seconds
            )
        else:
            result = list_alerts(engine)
        # ASCII-escaped JSON remains valid in Windows terminals with legacy code pages.
        print(json.dumps(result, ensure_ascii=True, default=str, indent=2))
    except KeyboardInterrupt:
        return 0
    except Exception as exc:  # noqa: BLE001 - avoid leaking secrets from any driver traceback
        # DB driver exceptions can contain credentials or SQL parameters.
        print(
            f"Operation failed ({type(exc).__name__}); inspect local configuration and DB availability.",
            file=sys.stderr,
        )
        return 1
    finally:
        if engine is not None:
            engine.dispose()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
