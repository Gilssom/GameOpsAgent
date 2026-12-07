"""Export only the isolated pickup event subset for the local Airflow demo."""
import argparse
import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from gameops.scenarios.isolated_outbox_store import TEST_DIR

EXPORT_DIR = Path(__file__).resolve().parents[2] / 'data' / 'airflow' / 'input'


def export_once(source=None, directory=EXPORT_DIR):
    source = source or TEST_DIR / 'isolated_pickups.sqlite3'
    if not source.is_file():
        raise FileNotFoundError('isolated event store unavailable')
    with sqlite3.connect(source.as_uri() + '?mode=ro', uri=True) as conn:
        conn.execute('BEGIN')
        rows = conn.execute(
            'SELECT p.event_key,p.occurred_utc,d.monster_id,d.item_id,d.drop_version '
            'FROM test_pickups p LEFT JOIN test_pickup_definitions d ON d.event_key=p.event_key '
            'ORDER BY p.event_key LIMIT 100001'
        ).fetchall()
    if len(rows) > 100000:
        raise ValueError('isolated export limit exceeded')
    payload = {'schema': 1, 'source': 'isolated_pie', 'exported_utc': datetime.now(timezone.utc).isoformat(),
               'events': [{'event_key': key, 'occurred_utc': occurred, 'monster_id': monster,
                           'item_id': item, 'drop_version': version} for key, occurred, monster, item, version in rows]}
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / 'isolated_pickups.tmp'
    target = directory / 'isolated_pickups.json'
    with temporary.open('w', encoding='utf-8') as output:
        json.dump(payload, output, ensure_ascii=True, separators=(',', ':'))
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, target)
    return len(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--watch', action='store_true')
    args = parser.parse_args()
    while True:
        try:
            export_once()
        except (OSError, sqlite3.Error, ValueError):
            # A failed export does not refresh the previous snapshot's timestamp.
            print('Isolated export unavailable.', flush=True)
        if not args.watch:
            break
        time.sleep(10)


if __name__ == '__main__':
    main()
