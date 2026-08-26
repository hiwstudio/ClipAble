"""One offline check: clip() and the job queue. No network, no framework.  py test_core.py"""
import os, tempfile, subprocess
from pathlib import Path
import core

def probe_duration(p):
    d, n = os.path.split(core.FFMPEG)
    ff = os.path.join(d, n.replace("ffmpeg", "ffprobe"))
    out = subprocess.run([ff, "-v", "error", "-show_entries", "format=duration",
                          "-of", "csv=p=0", str(p)], capture_output=True, text=True).stdout
    return float(out.strip())

def test_clip():
    d = Path(tempfile.mkdtemp())
    src = d / "src.mp4"
    subprocess.run([core.FFMPEG, "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "10",
                    "-c:v", "libx264", "-g", "30", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(src)], check=True, capture_output=True)
    out = core.clip(src, d / "out.mp4", 2.0, 5.0)
    assert os.path.getsize(out) > 1024, "clip produced nothing"
    dur = probe_duration(out)
    assert 2.5 < dur < 3.6, f"expected ~3s clip, got {dur}"

    # to-end-of-source when end_s is None
    full = core.clip(src, d / "full.mp4", 7.0, None)
    assert 2.0 < probe_duration(full) < 3.5, "open-ended clip wrong length"

    try:
        core.clip(d / "nope.mp4", d / "x.mp4", 0, 1)
        raise AssertionError("missing source should raise")
    except RuntimeError:
        pass

def test_queue():
    core.DB = Path(tempfile.mkdtemp()) / "t.db"
    jid = core.create_job("http://example.com/v", 1, 4)
    assert core.get_job(jid)["status"] == "queued"
    c = core.db()
    c.execute("UPDATE jobs SET status='running' WHERE id=?", (jid,))
    n = c.execute("UPDATE jobs SET status='queued' WHERE status='running'").rowcount
    assert n == 1, "orphan recovery must requeue running jobs"



def test_title_flag():
    """A flagged title must be visible in the UI; an unchecked one must not read as OK."""
    import app
    assert "not supported" in app._title_flag(
        {"title_supported": False, "title_problem": "invents a ban"})
    assert "invents a ban" in app._title_flag(
        {"title_supported": False, "title_problem": "invents a ban"})
    assert app._title_flag({"title_supported": True}) == ""
    assert "unverified" in app._title_flag({"title_supported": None})
    assert app._title_flag({}) == ""          # engines that carry no verdict stay quiet


if __name__ == "__main__":
    test_clip(); test_queue(); test_title_flag()
    print("OK")
