"""Read the local Airflow result and the isolated-only aggregate table."""
import json
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import text

STATUS = Path(__file__).resolve().parents[2] / 'data' / 'airflow' / 'status' / 'last_run.json'


def read_status(path=STATUS, now=None):
    now = now or datetime.now(timezone.utc)
    try:
        if path.stat().st_size > 4096:
            raise ValueError('status too large')
        data = json.loads(path.read_text(encoding='utf-8'))
        if set(data) != {'source', 'state', 'completed_utc', 'run_id'} or data['source'] != 'isolated_pie' or data['state'] not in ('success', 'failed'):
            raise ValueError('invalid status')
        stamp = datetime.fromisoformat(data['completed_utc'])
        if stamp.tzinfo is None or not -10 <= (now - stamp).total_seconds() <= 1200:
            return {'status': 'stale'}
        return {'status': data['state'], 'completed_utc': stamp.isoformat(), 'run_id': data['run_id']}
    except (OSError, ValueError, TypeError):
        return {'status': 'unavailable'}


def read_daily(engine):
    with engine.connect() as conn:
        rows = conn.execute(text('SELECT event_date,pickup_count,unexpected_count,processed_utc FROM airflow_isolated_loot_daily ORDER BY event_date DESC LIMIT 30')).mappings()
        return [dict(row) for row in rows]
