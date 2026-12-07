from pathlib import Path

from gameops.scenarios import worker_visibility


def test_worker_detection_restricts_module_openai_and_project(monkeypatch, tmp_path):
    root = Path(worker_visibility.__file__).resolve().parents[2]

    class Proc:
        def __init__(self, args, cwd):
            self.info = {"cmdline": args}
            self._cwd = cwd

        def cwd(self):
            return str(self._cwd)

    args = ["python", "-m", worker_visibility.MODULE, "--openai", "--max-calls", "9"]
    monkeypatch.setattr(
        worker_visibility.psutil, "process_iter", lambda _: [Proc(args, tmp_path)]
    )
    assert worker_visibility.worker_detected() is False
    monkeypatch.setattr(
        worker_visibility.psutil, "process_iter", lambda _: [Proc(args, root)]
    )
    assert worker_visibility.worker_detected() is True
    monkeypatch.setattr(
        worker_visibility.psutil, "process_iter", lambda _: [Proc(args[:3], root)]
    )
    assert worker_visibility.worker_detected() is False
