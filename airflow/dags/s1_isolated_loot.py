"""Local-only isolated PIE pickup aggregation. Never reads GameDB or calls AI."""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from airflow.decorators import dag, task
from s1_pipeline import aggregate

INPUT = Path('/opt/s1/input/isolated_pickups.json')
STATUS = Path('/opt/s1/status/last_run.json')


def write_status(state, context):
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    data = {'source': 'isolated_pie', 'state': state, 'completed_utc': datetime.now(timezone.utc).isoformat(),
            'run_id': context['dag_run'].run_id}
    tmp = STATUS.with_suffix('.tmp')
    tmp.write_text(json.dumps(data), encoding='utf-8')
    os.replace(tmp, STATUS)


def succeeded(context):
    write_status('success', context)


def failed(context):
    write_status('failed', context)


@dag(dag_id='s1_isolated_loot_daily', schedule='*/5 * * * *', start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
     catchup=False, max_active_runs=1, default_args={'retries': 0},
     on_success_callback=succeeded, on_failure_callback=failed,
     tags=['isolated-test', 'pickup'])
def isolated_loot():
    @task
    def read_and_validate():
        from airflow.operators.python import get_current_context
        context = get_current_context()
        if context['dag_run'].conf.get('simulate_failure') is True:
            raise ValueError('isolated validation failure test')
        if INPUT.stat().st_size > 20 * 1024 * 1024:
            raise ValueError('isolated snapshot too large')
        data = json.loads(INPUT.read_text(encoding='utf-8'))
        # Validate freshness/source first; XCom contains no player identity or raw events.
        return aggregate(data)

    @task
    def publish(rows):
        import pymysql
        conn = pymysql.connect(host='host.docker.internal', port=3307, user='gameops_agent',
                               password=os.environ['GAMEOPS_DB_PASSWORD'], database='gameops_agent',
                               connect_timeout=5, read_timeout=10, write_timeout=10, autocommit=False)
        try:
            with conn.cursor() as cursor:
                cursor.execute('SELECT DATABASE()')
                if cursor.fetchone()[0] != 'gameops_agent':
                    raise ValueError('unexpected target database')
                cursor.execute('DELETE FROM airflow_isolated_loot_daily')
                if rows:
                    cursor.executemany('INSERT INTO airflow_isolated_loot_daily (event_date,pickup_count,unexpected_count,processed_utc) VALUES (%s,%s,%s,UTC_TIMESTAMP(6))',
                                       [(r['date'], r['pickups'], r['unexpected']) for r in rows])
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return {'days': len(rows), 'pickups': sum(r['pickups'] for r in rows)}

    publish(read_and_validate())


isolated_loot()
