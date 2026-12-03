"""Regressions for the October download failures. No network or live accounts."""
import sqlite3
import subprocess
import time

import core
import downloader
import worker


def test_scoring_resumes_do_not_spend_download_retries(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "DB", tmp_path / "queue.db")
    jid = core.create_job("https://youtu.be/example", engine="clipinn")
    c = core.db()
    # Three successful claims: probe, select resume, visual resume.
    for _ in range(3):
        assert worker.claim(c)["id"] == jid
        c.execute("UPDATE jobs SET status='paused' WHERE id=?", (jid,))
        assert core.requeue_job(jid)
    assert worker.claim(c)["id"] == jid
    assert worker.record_failure(c, jid, RuntimeError("HTTP 403"))
    row = core.get_job(jid)
    assert row["status"] == "queued" and row["failure_count"] == 1
    assert row["retry_at"] > time.time()
    assert row["finished_at"] is None

    # Waiting for one job's retry must not hold up a fresh job.
    other = core.create_job("https://youtu.be/other")
    assert worker.claim(c)["id"] == other
    c.execute("UPDATE jobs SET retry_at=0 WHERE id=?", (jid,))
    assert worker.claim(c)["id"] == jid
    assert not worker.record_failure(c, jid, RuntimeError("still unavailable"))
    assert core.get_job(jid)["status"] == "failed"
    assert core.get_job(jid)["stage"] == "failed"


def test_success_clears_previous_download_error(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "DB", tmp_path / "queue.db")
    monkeypatch.setattr(worker, "MEDIA", tmp_path / "media")
    monkeypatch.setitem(worker.ENGINES, "fake", lambda job, work: {"clips": []})
    monkeypatch.setattr(worker.notify, "send", lambda *a, **kw: True)
    jid = core.create_job("https://youtu.be/example", engine="fake")
    c = core.db()
    c.execute("UPDATE jobs SET status='running', error='old failure',retry_at=1 WHERE id=?", (jid,))
    worker.process(c, core.get_job(jid))
    row = core.get_job(jid)
    assert row["status"] == "done" and row["error"] is None and row["retry_at"] is None


def test_partial_download_retries_then_keeps_available_clips(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "DB", tmp_path / "queue.db")
    monkeypatch.setattr(worker, "MEDIA", tmp_path / "media")
    clip = {"file": "available.mp4", "duration_s": 10}
    monkeypatch.setitem(worker.ENGINES, "partial", lambda job, work:
                        {"clips": [clip], "retry_downloads": True, "warning": "1 selected moment failed"})
    notifications = []
    monkeypatch.setattr(worker.notify, "send", lambda *a, **kw: notifications.append(1) or True)
    monkeypatch.setattr(worker.notify, "job_message", lambda *a, **kw: "done")
    jid = core.create_job("https://youtu.be/example", engine="partial")
    c = core.db()
    worker.process(c, core.get_job(jid))
    row = core.get_job(jid)
    assert row["status"] == "queued" and row["retry_at"] > time.time()
    assert "available.mp4" in row["clips_json"] and not notifications
    worker.process(c, row)
    row = core.get_job(jid)
    assert row["status"] == "done" and row["failure_count"] == 2
    assert row["error"] == "1 selected moment failed"
    assert "available.mp4" in row["clips_json"] and len(notifications) == 1


def test_live_firefox_snapshot_includes_wal(tmp_path):
    source_path = tmp_path / "cookies.sqlite"
    source = sqlite3.connect(source_path)
    try:
        source.execute("PRAGMA journal_mode=WAL")
        source.execute("PRAGMA wal_autocheckpoint=0")
        source.execute("CREATE TABLE moz_cookies(name TEXT,value TEXT)")
        source.execute("INSERT INTO moz_cookies VALUES('session','latest')")
        source.commit()
        dest = tmp_path / "snapshot"
        dest.mkdir()
        cursor = downloader.firefox_snapshot(source_path, dest)
        try:
            assert cursor.execute("SELECT value FROM moz_cookies").fetchone()[0] == "latest"
        finally:
            cursor.connection.close()
    finally:
        source.close()


def test_acquire_auth_and_partial_file_integrity(tmp_path, monkeypatch):
    seen = []

    def fake_run(args, timeout):
        seen.append(args)
        (tmp_path / "src.mp4.part").write_bytes(b"x" * 4096)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(downloader, "run", fake_run)
    monkeypatch.setattr(core, "COOKIES_BROWSER", "firefox")
    try:
        core.acquire("https://youtu.be/example", tmp_path)
    except RuntimeError as exc:
        assert "without a usable video" in str(exc)
    else:
        raise AssertionError("A partial file is not a successful download")
    assert "--cookies-from-browser" in seen[0]
    assert "--impersonate" not in seen[0]
    seen.clear()
    try:
        core.acquire("https://www.tiktok.com/@user/video/1", tmp_path, source="tiktok")
    except RuntimeError:
        pass
    assert "--impersonate" in seen[0]
    assert "--cookies-from-browser" not in seen[0]


def test_downloader_runs_without_console_program_on_path(monkeypatch):
    monkeypatch.setenv("PATH", "")
    result = downloader.run(["--version"], 30)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip(), "yt-dlp must run even without its CLI on PATH"


def test_clipinn_transport_restores_original_and_keeps_root_cause(monkeypatch):
    from types import SimpleNamespace
    original = lambda args: "original"
    youtube = SimpleNamespace(_ytdlp=original, _url_from_args=lambda args: args[0],
                              _auth_args=lambda url: ["--cookies-from-browser", "firefox"],
                              download_section=lambda *a, **kw: None, YouTubeError=RuntimeError)
    monkeypatch.setattr(downloader, "run", lambda args, timeout:
                        subprocess.CompletedProcess(args, 1, "", "HTTP error 403 Forbidden https://secret.example/token"))
    with downloader.clipinn_transport(youtube) as failures:
        try:
            youtube._ytdlp(["https://youtu.be/example"])
        except subprocess.CalledProcessError:
            pass
        assert "403 Forbidden" in failures[-1]
        assert "secret.example" not in failures[-1]
    assert youtube._ytdlp is original


def test_brain_process_probe_does_not_terminate_the_process():
    import brain
    import sys
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=flags)
    try:
        assert brain._pid_running(child.pid)
        assert child.poll() is None, "A liveness check must not terminate the scoring brain"
    finally:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=5)
    assert not brain._pid_running(child.pid)


def test_timeout_stops_the_downloader_and_its_child(tmp_path, monkeypatch):
    import brain
    import os
    import pytest
    script = tmp_path / "hung_download.py"
    pidfile = tmp_path / "child.pid"
    script.write_text(
        "import subprocess,sys,time\nfrom pathlib import Path\n"
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'])\n"
        "Path(sys.argv[1]).write_text(str(child.pid))\ntime.sleep(30)\n",
        encoding="utf-8")
    monkeypatch.setattr(downloader, "__file__", str(script))
    child_pid = None
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            downloader.run([str(pidfile)], 2)
        child_pid = int(pidfile.read_text())
        assert not brain._pid_running(child_pid), "Timeout left a downloader child running"
    finally:
        if child_pid is None and pidfile.exists():
            child_pid = int(pidfile.read_text())
        if child_pid and brain._pid_running(child_pid):
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(child_pid), "/T", "/F"],
                               capture_output=True, timeout=10)
            else:
                import signal
                os.kill(child_pid, signal.SIGKILL)
