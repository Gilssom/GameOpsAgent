import pytest
from gameops.scenarios import worker_control as control


def test_start_requires_explicit_limit_and_rejects_existing_worker(tmp_path, monkeypatch):
    monkeypatch.setattr(control, 'TEST_DIR', tmp_path)
    monkeypatch.setattr(control, 'STOP_FILE', tmp_path / 'stop')
    (tmp_path / 'isolated_pickups.sqlite3').touch()
    monkeypatch.setattr(control, 'worker_detected', lambda: True)
    with pytest.raises(RuntimeError): control.start_worker(3)
    with pytest.raises(ValueError): control.start_worker(300)
    monkeypatch.setattr(control, 'worker_detected', lambda: None)
    with pytest.raises(RuntimeError): control.start_worker(3)


def test_start_and_safe_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(control, 'TEST_DIR', tmp_path)
    monkeypatch.setattr(control, 'STOP_FILE', tmp_path / 'stop')
    (tmp_path / 'isolated_pickups.sqlite3').touch()
    (tmp_path / 'stop').touch()
    monkeypatch.setattr(control, 'worker_detected', lambda: False)
    calls = []
    monkeypatch.setattr(control.subprocess, 'Popen', lambda args, **kw: calls.append((args, kw)))
    control.start_worker(3)
    assert not control.stop_requested()
    assert calls[0][0][-2:] == ['--max-calls', '3']
    assert control.request_stop() is False
    monkeypatch.setattr(control, 'worker_detected', lambda: True)
    assert control.request_stop() is True
    assert control.stop_requested()


def test_lock_prevents_two_workers(tmp_path, monkeypatch):
    monkeypatch.setattr(control, 'LOCK_FILE', tmp_path / 'lock')
    first = control.acquire_worker_lock()
    try:
        with pytest.raises(RuntimeError): control.acquire_worker_lock()
    finally:
        first.close()
    second = control.acquire_worker_lock()
    second.close()
