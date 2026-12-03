"""ClipAble's yt-dlp process boundary and live Firefox cookie snapshot.

The installed Python owns yt-dlp; a scheduled worker need not have its Scripts
directory on PATH. Firefox's WAL is included without changing the browser or
keeping a cookie export on disk after the download.
"""
import contextlib
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys


def firefox_snapshot(database_path, tmpdir):
    """Read the live SQLite database, including committed pages in its WAL."""
    uri = Path(database_path).resolve().as_uri() + "?mode=ro"
    target = sqlite3.connect(str(Path(tmpdir) / "temporary.sqlite"))
    try:
        with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=10)) as source:
            source.backup(target)
    except BaseException:
        target.close()
        raise
    return target.cursor()


def run(args, timeout):
    """Bound the whole downloader tree, including a stalled FFmpeg child."""
    cmd = [sys.executable, str(Path(__file__).resolve()), *args]
    kwargs = {} if os.name == "nt" else {"start_new_session": True}
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace", **kwargs)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, timeout=15)
        else:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)
        proc.kill()
        stdout, stderr = proc.communicate(timeout=15)
        raise subprocess.TimeoutExpired(cmd, timeout, output=stdout, stderr=stderr)
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def error_summary(text):
    """Keep the cause, without signed CDN URLs or hundreds of FFmpeg lines."""
    lines = str(text or "").splitlines()
    useful = [line for line in lines if any(word in line.lower() for word in
              ("error", "forbidden", "failed", "timed out", "sign in", "unavailable"))]
    return re.sub(r"https?://\S+", "[media URL]", "\n".join(useful[-5:] or lines[-3:]))[-1400:]


class DownloadFailures(list):
    def __init__(self):
        super().__init__()
        self.sections = {}


@contextlib.contextmanager
def clipinn_transport(youtube):
    """Keep ClipInn's source authentication/format policy; bound its subprocesses."""
    original = youtube._ytdlp
    original_section = youtube.download_section
    failures = DownloadFailures()

    def section(url, start_ms, end_ms, out_path, *args, **kwargs):
        try:
            result = original_section(url, start_ms, end_ms, out_path, *args, **kwargs)
        except youtube.YouTubeError as exc:
            failures.sections[str(out_path)] = error_summary(str(exc))
            raise
        failures.sections.pop(str(out_path), None)
        return result

    def invoke(args):
        url = youtube._url_from_args(args)
        command = ["--no-warnings", *youtube._auth_args(url), "--socket-timeout", "30",
                   "--retries", "3", "--fragment-retries", "3", "--extractor-retries", "2",
                   # Input-side timeout; output-side FFmpeg args cannot bound an open.
                   "--downloader-args", "ffmpeg_i:-rw_timeout 30000000", *args]
        timeout = 120 if "--skip-download" in args else 600
        try:
            result = run(command, timeout)
        except subprocess.TimeoutExpired as exc:
            message = f"Download timed out after {timeout}s; the downloader was stopped."
            failures.append(message)
            raise subprocess.CalledProcessError(1, exc.cmd, stderr=message) from exc
        if result.returncode:
            message = error_summary(result.stderr)
            failures.append(message)
            raise subprocess.CalledProcessError(result.returncode, result.args,
                                                output=result.stdout, stderr=message)
        return result.stdout

    youtube._ytdlp = invoke
    youtube.download_section = section
    try:
        yield failures
    finally:
        youtube._ytdlp = original
        youtube.download_section = original_section


def main():
    import yt_dlp
    from yt_dlp import cookies
    original = cookies._open_database_copy

    def snapshot(database_path, tmpdir):
        if Path(database_path).name == "cookies.sqlite":
            return firefox_snapshot(database_path, tmpdir)
        return original(database_path, tmpdir)

    cookies._open_database_copy = snapshot
    yt_dlp.main()


if __name__ == "__main__":
    main()
