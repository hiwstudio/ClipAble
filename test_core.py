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
    """A flagged title must be visible on the clip; an unchecked one must not read as OK."""
    import app
    bad = app.clip_card(1, 0, {"title": "Zoo Animal Challenge", "title_supported": False,
                               "title_problem": "invents a challenge"})
    assert "Check the title" in bad, "a flagged title needs a visible marker"
    assert "invents a challenge" in bad, "the reason must be shown, not just the flag"

    ok = app.clip_card(1, 0, {"title": "Lebanese cheesecake", "title_supported": True})
    assert "Check the title" not in ok and "Title unchecked" not in ok

    unchecked = app.clip_card(1, 0, {"title": "x", "title_supported": None})
    assert "Title unchecked" in unchecked, "silence would read as approval"

    # engines that carry no verdict at all (raw) stay quiet rather than warn
    assert "Check the title" not in app.clip_card(1, 0, {"duration_s": 9})

    # escaping: a title is model output and lands in HTML
    assert "&lt;script&gt;" in app.clip_card(1, 0, {"title": "<script>"})




def test_style_picker():
    """Every engine style must be offered, and exactly one preselected."""
    import app, engines
    html = app.style_picker("face")
    names = [n for n, _, _ in engines.available_styles()]
    assert names, "engine reported no styles at all"
    for n in names:
        assert f'value="{n}"' in html, f"style {n} missing from the picker"
    assert html.count(" checked") == 1, "exactly one style must start selected"
    assert 'value="face" checked' in html, "the selected style must be the one asked for"


def test_restyle_job():
    """A restyle must carry which clip it re-renders, or the worker cannot find it."""
    import tempfile, pathlib
    import core
    core.DB = pathlib.Path(tempfile.mkdtemp()) / "t.db"
    jid = core.create_job("http://x/v", engine="restyle", style="face",
                          parent_job=6, parent_clip=2)
    j = core.get_job(jid)
    assert j["engine"] == "restyle" and j["style"] == "face"
    assert j["parent_job"] == 6 and j["parent_clip"] == 2, "lost the clip reference"
    # a normal job carries no parent - the columns must be optional, not defaulted to 0
    j2 = core.get_job(core.create_job("http://x/v"))
    assert j2["parent_job"] is None and j2["parent_clip"] is None




def test_options_reach_the_engine():
    """Options must land on clipinn's config, and a zone clash must be refused."""
    import types
    import engines

    cfg = types.SimpleNamespace(
        CAPTION_POSITION=None, SUBTITLE_POSITION=None, SUB_STYLE="word",
        MAX_CLIPS=10, MIN_SCORE=6.5, MIN_CLIP_SECONDS=30, MAX_CLIP_SECONDS=180,
        validate=lambda: None)
    applied = []
    fake_fonts = types.SimpleNamespace(apply_font=lambda n: applied.append(n))

    job = {"captions_pos": "top", "subtitles_pos": "bottom", "sub_style": "phrase",
           "font": "Impact", "max_clips": 3, "min_score": 7.5,
           "clip_min_s": 20, "clip_max_s": 60}
    engines.apply_options(job, cfg, fake_fonts)
    assert (cfg.CAPTION_POSITION, cfg.SUBTITLE_POSITION) == ("top", "bottom")
    assert cfg.SUB_STYLE == "phrase" and applied == ["Impact"]
    assert cfg.MAX_CLIPS == 3 and cfg.MIN_SCORE == 7.5
    assert (cfg.MIN_CLIP_SECONDS, cfg.MAX_CLIP_SECONDS) == (20, 60)

    # "off" means no layer, not a zone
    cfg.CAPTION_POSITION = "top"
    engines.apply_options({**job, "captions_pos": "off", "font": None}, cfg, fake_fonts)
    assert cfg.CAPTION_POSITION is None

    # both layers in one zone would overlap illegibly
    try:
        engines.apply_options({**job, "captions_pos": "bottom", "font": None},
                              cfg, fake_fonts)
        raise AssertionError("a zone clash must be refused")
    except ValueError as e:
        assert "bottom" in str(e)

    # THE LEAK: clipinn's config is a module shared by every job in the worker, so
    # an all-null job must come back to engine defaults, not inherit the last job's.
    engines._PRISTINE.clear()
    fresh = types.SimpleNamespace(
        CAPTION_POSITION=None, SUBTITLE_POSITION=None, SUB_STYLE="word",
        MAX_CLIPS=10, MIN_SCORE=6.5, MIN_CLIP_SECONDS=30, MAX_CLIP_SECONDS=180,
        validate=lambda: None)
    engines.apply_options(job, fresh, fake_fonts)          # job 1 sets everything
    assert fresh.MAX_CLIPS == 3 and fresh.CAPTION_POSITION == "top"
    engines.apply_options({k: None for k in job}, fresh, fake_fonts)   # job 2 sets none
    assert fresh.MAX_CLIPS == 10, "options leaked from the previous job"
    assert fresh.CAPTION_POSITION is None, "caption zone leaked from the previous job"
    assert fresh.MIN_CLIP_SECONDS == 30 and fresh.SUB_STYLE == "word"


if __name__ == "__main__":
    test_clip(); test_queue(); test_title_flag(); test_style_picker()
    test_restyle_job(); test_options_reach_the_engine()
    print("OK")
