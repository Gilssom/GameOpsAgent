import json
from gameops.scenarios import isolated_online_players as online, isolated_outbox_store as store


def test_live_snapshot_pseudonym_matches_incident_and_rejects_stale(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'TEST_DIR', tmp_path)
    (tmp_path / 'Logs').mkdir()
    (tmp_path / 'local_test_key.bin').write_bytes(b'x' * 32)
    snapshot = tmp_path / 'Logs' / 'IsolatedOnlinePlayers.json'
    snapshot.write_text(json.dumps({'schema': 1, 'utc_ms': 1000000, 'pid': 17, 'characters': [42, 43]}))
    result = online.read_online(now=1001, process_check=lambda pid: pid == 17)
    assert result['status'] == 'live'
    assert store._digest(b'x' * 32, 'actor', 42) in result['players']
    assert set(result) == {'status', 'players', 'utc_ms'}
    assert online.read_online(now=1013, process_check=lambda _: True)['status'] == 'stale'
    assert online.read_online(now=1001, process_check=lambda _: False)['status'] == 'stale'
    snapshot.write_text(json.dumps({'schema': 1, 'utc_ms': 1000000, 'pid': 17, 'characters': [True]}))
    assert online.read_online(now=1001, process_check=lambda _: True)['status'] == 'unavailable'


def test_reports_are_filtered_by_full_pseudonym():
    a, b = 'abc' + '1' * 61, 'abc' + '2' * 61
    data = [{'actor': a, 'report': 'one'}, {'actor': b, 'report': 'two'}]
    assert online.filter_reports(data, a) == [data[0]]
