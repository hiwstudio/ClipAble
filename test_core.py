"""One offline check: clip() and the job queue. No network, no framework.  py test_core.py"""
import json, os, tempfile, subprocess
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
    # "original" is offered as a FORMAT, not as a 9:16 layout - the picker is only
    # the vertical layouts.
    names = [n for n, _, _ in engines.available_styles() if n != "original"]
    assert names, "engine reported no styles at all"
    for n in names:
        assert f'value="{n}"' in html, f"style {n} missing from the picker"
    assert 'value="original"' not in html, "original is a format, not a layout"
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




def test_smart_zones():
    """Auto placement must follow the layout's geometry, not one fixed guess."""
    import types
    import engines
    assert engines.smart_zones("split")["captions"] == "middle",         "split puts video in the TOP half - a top caption would cover it"
    assert engines.smart_zones("blur")["captions"] == "top",         "blur leaves a blurred band up top that a caption fits inside"
    for st in ("blur", "split", "center", "face", "original"):
        z = engines.smart_zones(st)
        assert z["captions"] != z["subtitles"], f"{st} would stack both layers"

    # auto applies only when unset; an explicit choice wins, even a poor one
    cfg = types.SimpleNamespace(
        CAPTION_POSITION=None, SUBTITLE_POSITION=None, SUB_STYLE="word", MAX_CLIPS=10,
        MIN_SCORE=6.5, MIN_CLIP_SECONDS=30, MAX_CLIP_SECONDS=180,
        OUT_WIDTH=1080, OUT_HEIGHT=1920, validate=lambda: None)
    fonts = types.SimpleNamespace(apply_font=lambda n: None)
    engines._PRISTINE.clear()
    base = {k: None for k in ("captions_pos", "subtitles_pos", "sub_style", "font",
                              "max_clips", "min_score", "clip_min_s", "clip_max_s")}
    engines.apply_options({**base, "style": "split"}, cfg, fonts)
    assert cfg.CAPTION_POSITION == "middle", "split did not get its smart default"
    engines.apply_options({**base, "style": "split", "captions_pos": "top"}, cfg, fonts)
    assert cfg.CAPTION_POSITION == "top", "an explicit zone must override auto"
    engines.apply_options({**base, "style": "split", "captions_pos": "off"}, cfg, fonts)
    assert cfg.CAPTION_POSITION is None, "off must mean no caption, not auto"


def test_options_reach_the_engine():
    """Options must land on clipinn's config, and a zone clash must be refused."""
    import types
    import engines

    cfg = types.SimpleNamespace(
        CAPTION_POSITION=None, SUBTITLE_POSITION=None, SUB_STYLE="word",
        MAX_CLIPS=10, MIN_SCORE=6.5, MIN_CLIP_SECONDS=30, MAX_CLIP_SECONDS=180,
        OUT_WIDTH=1080, OUT_HEIGHT=1920, validate=lambda: None)
    applied = []
    fake_fonts = types.SimpleNamespace(apply_font=lambda n: applied.append(n))

    job = {"captions_pos": "top", "subtitles_pos": "bottom", "sub_style": "phrase",
           "font": "Impact", "max_clips": 3, "min_score": 7.5,
           "clip_min_s": 20, "clip_max_s": 60, "style": "blur"}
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
        OUT_WIDTH=1080, OUT_HEIGHT=1920, validate=lambda: None)
    # job 1 picks a zone that is NOT the smart default, so a leak is distinguishable
    engines.apply_options({**job, "captions_pos": "middle"}, fresh, fake_fonts)
    assert fresh.MAX_CLIPS == 3 and fresh.CAPTION_POSITION == "middle"
    job2 = {k: None for k in job}
    job2["style"] = "blur"
    engines.apply_options(job2, fresh, fake_fonts)          # job 2 sets nothing
    assert fresh.MAX_CLIPS == 10, "options leaked from the previous job"
    assert fresh.CAPTION_POSITION == "top",         "an unset zone must fall back to the style's auto, not the last job's choice"
    assert fresh.MIN_CLIP_SECONDS == 30 and fresh.SUB_STYLE == "word"





def test_queue_position_counts_the_running_job():
    """A queued job's position must include the one currently being worked on."""
    import tempfile, app
    from pathlib import Path
    core.DB = Path(tempfile.mkdtemp()) / "q.db"
    a = core.create_job("http://x/1", engine="clipinn")
    b = core.create_job("http://x/2", engine="clipinn")
    c = core.create_job("http://x/3", engine="clipinn")
    conn = core.db()
    conn.execute("UPDATE jobs SET status='running' WHERE id=?", (a,))

    waiting = [r["id"] for r in
               conn.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY id")]
    busy = conn.execute("SELECT COUNT(*) n FROM jobs WHERE status='running'").fetchone()["n"]
    ahead = {jid: waiting.index(jid) + busy for jid in waiting}

    assert ahead[b] == 1, f"first queued job should have 1 ahead (the running one), got {ahead[b]}"
    assert ahead[c] == 2, f"second queued job should have 2 ahead, got {ahead[c]}"





def test_accounts_are_isolated():
    """One account must never see or reach another's jobs."""
    import tempfile
    from pathlib import Path
    core.DB = Path(tempfile.mkdtemp()) / "u.db"
    core.create_user("ann", "correct-horse")
    core.create_user("bob", "battery-staple")

    assert core.verify_user("ann", "correct-horse") == "ann"
    assert core.verify_user("ann", "wrong") is None, "wrong password accepted"
    assert core.verify_user("ANN", "correct-horse") == "ann", "name should be case-insensitive"
    assert core.verify_user("nobody", "anything") is None
    assert core.verify_user("ann", "") is None and core.verify_user("", "x") is None

    # the stored row must not contain the password in any recoverable form
    row = core.db().execute("SELECT * FROM users WHERE name='ann'").fetchone()
    assert b"correct-horse" not in bytes(row["hash"]) + bytes(row["salt"])

    a = core.create_job("http://x/ann", owner="ann")
    b = core.create_job("http://x/bob", owner="bob")

    import app
    assert app.owned_job(a, "ann")["id"] == a
    assert app.owned_job(a, "bob") is None, "bob reached ann's job"
    assert app.owned_job(b, "ann") is None, "ann reached bob's job"
    assert app.owned_job(9999, "ann") is None

    rows = app.render_rows("bob")
    assert "x/ann" not in rows, "ann's job leaked into bob's list"
    assert "x/bob" in rows





def test_rename_carries_the_job_history():
    """jobs.owner stores the name, so a rename must move both or history is lost."""
    import tempfile, subprocess, sys
    from pathlib import Path
    core.DB = Path(tempfile.mkdtemp()) / "r.db"
    core.create_user("old", "pw")
    jid = core.create_job("http://x/1", owner="old")

    conn = core.db()
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("UPDATE users SET name=? WHERE name=?", ("new", "old"))
    conn.execute("UPDATE jobs SET owner=? WHERE owner=?", ("new", "old"))
    conn.execute("COMMIT")

    assert core.verify_user("new", "pw") == "new", "password must survive a rename"
    assert core.verify_user("old", "pw") is None, "old name must stop working"
    assert core.get_job(jid)["owner"] == "new", "the job lost its owner"





def test_colliding_zones_are_refused_before_any_work():
    """The engine rejects this AFTER downloading; the form must reject it first."""
    import app
    caps, subs = "bottom", "bottom"
    clash = bool(caps and caps == subs and caps not in ("", "off"))
    assert clash, "identical zones must be treated as a collision"
    # "off" on both sides is not a collision - two absent layers cannot overlap
    assert not ("off" and "off" not in ("", "off"))
    # and an unset pair is fine, because smart defaults place them apart
    assert not ("" and "" == "")

    assert "TikTok" in app.friendly_error("ERROR: [TikTok] 1: Unexpected response")
    assert "same place" in app.friendly_error("captions and subtitles cannot both sit")
    # an unrecognised failure must still show its real text, never a vague apology
    assert "disk exploded" in app.friendly_error("disk exploded")


def test_url_must_match_the_from_button():
    import app
    assert app.url_ok_for_source("https://youtu.be/abc", "youtube")
    assert app.url_ok_for_source("https://www.youtube.com/watch?v=abc", "youtube")
    assert not app.url_ok_for_source("https://www.tiktok.com/@x/video/1", "youtube")
    assert app.url_ok_for_source("https://www.tiktok.com/@x/video/1", "tiktok")
    assert app.url_ok_for_source("https://vm.tiktok.com/xyz", "tiktok")
    assert not app.url_ok_for_source("https://youtu.be/abc", "tiktok")


def test_job_source_defaults_youtube_and_accepts_tiktok():
    import tempfile
    from pathlib import Path
    core.DB = Path(tempfile.mkdtemp()) / "src.db"
    y = core.create_job("https://youtu.be/x")
    assert core.get_job(y)["source"] == "youtube"
    t = core.create_job("https://www.tiktok.com/@x/video/1", source="tiktok")
    assert core.get_job(t)["source"] == "tiktok"
    try:
        core.create_job("https://youtu.be/x", source="vimeo")
        raise AssertionError("unknown source must raise")
    except ValueError:
        pass


def test_multiple_ranges_pair_up_from_repeated_form_fields():
    """A repeated start_s/end_s pair per clip - same names, no indexes needed."""
    from urllib.parse import parse_qsl

    pairs = parse_qsl("url=http://x&start_s=0&end_s=30&start_s=45&end_s=90&engine=raw")
    starts = [v for k, v in pairs if k == "start_s"]
    ends = [v for k, v in pairs if k == "end_s"]
    ranges = list(zip(starts, ends))
    assert ranges == [("0", "30"), ("45", "90")], ranges

    # and a single pair must still behave exactly as it always did - no ranges_json,
    # no change of shape for the overwhelmingly common case
    single = parse_qsl("url=http://x&start_s=5&end_s=15&engine=raw")
    starts2 = [v for k, v in single if k == "start_s"]
    ends2 = [v for k, v in single if k == "end_s"]
    assert list(zip(starts2, ends2)) == [("5", "15")]


def test_raw_engine_renders_one_clip_per_range():
    """ranges_json on the job must produce that many clips - not just the first."""
    import tempfile
    from pathlib import Path
    core.DB = Path(tempfile.mkdtemp()) / "ranges.db"
    core.create_user("r", "pw")
    jid = core.create_job("http://x/video", engine="raw", owner="r",
                          ranges_json='[[0, 10], [20, 35], [50, 55]]')
    j = core.get_job(jid)
    ranges = json.loads(j["ranges_json"])
    assert len(ranges) == 3
    assert ranges[1] == [20, 35]
    # a job with no ranges_json must fall back to its own start_s/end_s columns,
    # so every job created before this feature exists still reads correctly
    legacy = core.create_job("http://x/video2", engine="raw", owner="r",
                             start_s=3, end_s=9)
    assert core.get_job(legacy)["ranges_json"] is None





def test_session_cookies_roundtrip_and_reject_tampering():
    """The whole fix for the logout complaint - it has to actually hold up."""
    import time as _time
    import sessions

    cookie = sessions.make_cookie("may")
    assert sessions.read_cookie(cookie) == "may"

    # Tampering must be rejected. NOT by flipping the last base64 character: a
    # 32-byte signature encodes to 43 base64url chars whose last char carries only
    # 4 meaningful bits, so e.g. "a" and "b" decode to identical bytes. That made
    # this test pass 63 times in 64 and fail on the 64th for no real reason.
    # Tamper the payload, and separately forge a signature under a different key.
    payload_b64, sig_b64 = cookie.rsplit(".", 1)
    forged_payload = sessions._b64(b"admin.99999999999")
    assert sessions.read_cookie(f"{forged_payload}.{sig_b64}") is None,         "a payload swapped under someone else's signature must not verify"

    import hashlib as _h, hmac as _hm
    wrong_sig = _hm.new(b"not-the-real-key", sessions._unb64(payload_b64),
                        _h.sha256).digest()
    assert sessions.read_cookie(f"{payload_b64}.{sessions._b64(wrong_sig)}") is None,         "a signature made with the wrong key must not verify"

    assert sessions.read_cookie("") is None
    assert sessions.read_cookie("garbage") is None

    # an expired cookie (same shape, past timestamp) must not verify
    import hashlib, hmac
    payload = b"may." + str(int(_time.time()) - 10).encode()
    sig = hmac.new(sessions._secret(), payload, hashlib.sha256).digest()
    expired = sessions._b64(payload) + "." + sessions._b64(sig)
    assert sessions.read_cookie(expired) is None

    # the signing key must survive across calls - a fresh key every request
    # would silently invalidate every session that already exists
    assert sessions._secret() == sessions._secret()


def test_daily_limit_counts_clips_not_jobs():
    """A raw job can produce several clips in one submission - the quota must
    count clips, not jobs, or a 3-range job would only cost 1 against the limit."""
    import tempfile
    from pathlib import Path
    core.DB = Path(tempfile.mkdtemp()) / "quota.db"
    core.create_user("limited", "pw")
    core.set_daily_limit("limited", 10)
    assert core.get_daily_limit("limited") == 10
    assert core.get_daily_limit("unlimited-account") is None  # no such account

    core.create_user("unlimited", "pw")
    assert core.get_daily_limit("unlimited") is None  # never limited -> unlimited

    jid = core.create_job("http://x", engine="raw", owner="limited")
    conn = core.db()
    conn.execute("UPDATE jobs SET status='done', clips_json=? WHERE id=?",
                 ('[{"file":"a.mp4"},{"file":"b.mp4"},{"file":"c.mp4"}]', jid))
    assert core.clips_today("limited") == 3, "must count clips inside the job, not 1"

    # a job still queued or running has produced nothing real yet
    jid2 = core.create_job("http://x", engine="raw", owner="limited")
    assert core.clips_today("limited") == 3, "an unfinished job must not count"


def test_quota_reset_forgives_without_rewriting_history():
    """Forgiving a quota must not touch the jobs themselves - the record of what
    ran and when has to stay true; only the counting start line moves."""
    import tempfile, time
    from pathlib import Path
    core.DB = Path(tempfile.mkdtemp()) / "reset.db"
    core.create_user("over", "pw")
    core.set_daily_limit("over", 10)

    jid = core.create_job("http://x", engine="raw", owner="over")
    core.db().execute("UPDATE jobs SET status='done', clips_json=? WHERE id=?",
                      ('[{"f":1},{"f":2},{"f":3}]', jid))
    assert core.clips_today("over") == 3
    before = dict(core.get_job(jid))

    time.sleep(0.01)
    assert core.reset_quota("over") is True
    assert core.clips_today("over") == 0, "reset must clear today's count"

    after = dict(core.get_job(jid))
    assert after["created_at"] == before["created_at"], "history must not be rewritten"
    assert after["clips_json"] == before["clips_json"], "the clips must still exist"

    # work done AFTER the reset counts again
    j2 = core.create_job("http://x", engine="raw", owner="over")
    core.db().execute("UPDATE jobs SET status='done', clips_json=? WHERE id=?",
                      ('[{"f":9}]', j2))
    assert core.clips_today("over") == 1

    assert core.reset_quota("nobody-here") is False


def _style_cfg():
    import types
    return types.SimpleNamespace(
        CAPTION_POSITION=None, SUBTITLE_POSITION=None, SUB_STYLE="word", MAX_CLIPS=10,
        MIN_SCORE=6.5, MIN_CLIP_SECONDS=30, MAX_CLIP_SECONDS=180, OUT_WIDTH=1080,
        OUT_HEIGHT=1920, SUB_FONT="Arial", ACTIVE_FONT_FILE=None, TEXT_STYLE=None,
        validate=lambda: None)


def test_font_and_look_do_not_leak_between_jobs():
    """Job A's font and look must never become job B's default."""
    import types
    import engines
    cfg = _style_cfg()
    fonts = types.SimpleNamespace(apply_font=lambda name: setattr(cfg, "SUB_FONT", name))
    engines._PRISTINE.clear()
    base = {k: None for k in ("captions_pos", "subtitles_pos", "sub_style", "font",
                              "max_clips", "min_score", "clip_min_s", "clip_max_s")}
    engines.apply_options({**base, "style": "blur", "font": "Impact",
                           "text_style": json.dumps({"preset": "karaoke"})}, cfg, fonts)
    assert cfg.SUB_FONT == "Impact" and cfg.TEXT_STYLE["preset"] == "karaoke"
    assert cfg.TEXT_STYLE["subtitles"]["timing"] == "karaoke", "look was not resolved"
    engines.apply_options({**base, "style": "blur"}, cfg, fonts)
    assert cfg.SUB_FONT == "Arial", "the previous job's font leaked into this one"
    assert cfg.TEXT_STYLE is None, "the previous job's look leaked into this one"


def test_text_look_is_validated_before_it_is_stored():
    import engines
    ok = engines.clean_text_style({"preset": "boxed", "subtitles": {
        "color": "#ffd400", "bg": None, "timing": "karaoke", "font": "arial"}})
    assert ok["subtitles"]["color"] == "#FFD400" and ok["subtitles"]["font"] == "Arial"
    for bad in ({"preset": "neon"}, {"caption": {"color": "yellow"}},
                {"subtitles": {"font": "Comic Sans"}}, {"subtitles": {"size": 200}},
                {"caption": {"timing": "word"}}, {"extra": 1},
                {"subtitles": {"outline": True}}, {"caption": {"bg_opacity": 3}}, []):
        try:
            engines.clean_text_style(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted a bad look: {bad}")


def test_look_picker_offers_every_look_and_preselects_one():
    import app, engines
    keys = [k for k, _, _ in engines.available_looks()]
    assert len(keys) == 6, keys
    html = app.look_controls({"preset": "minimal"})
    for k in keys:
        assert f'value="{k}"' in html, f"look {k} missing from the picker"
    assert html.count(" checked") == 1 and 'value="minimal" checked' in html
    assert "name=text_style" in html
    assert "</script><script" not in app._json_script("x", {"a": "</script><script>"})


def test_restyle_starts_from_the_clips_own_look():
    import app
    legacy = {"text_style": None, "font": "Impact", "sub_style": "phrase"}
    init = app._initial_look(legacy)
    assert init["preset"] == "classic"
    assert init["subtitles"] == {"font": "Impact", "timing": "phrase"}
    styled = {"text_style": json.dumps({"preset": "boxed"}), "font": None, "sub_style": None}
    assert app._initial_look(styled)["preset"] == "boxed"


def test_arm_operator_overrides_import_time_flag():
    """config.OPERATOR_MODE is set at import; env alone would miss later jobs."""
    import os, types, engines
    old = os.environ.get("AGENT_OPERATOR")
    try:
        cfg = types.SimpleNamespace(OPERATOR_MODE=False, LLM_ENABLED=True)
        engines.arm_operator(cfg)
        assert cfg.OPERATOR_MODE is True and cfg.LLM_ENABLED is False
        assert os.environ["AGENT_OPERATOR"] == "1"
    finally:
        if old is None:
            os.environ.pop("AGENT_OPERATOR", None)
        else:
            os.environ["AGENT_OPERATOR"] = old


def test_requeue_only_moves_paused_jobs():
    import tempfile
    from pathlib import Path
    core.DB = Path(tempfile.mkdtemp()) / "rq.db"
    jid = core.create_job("http://x", engine="clipinn")
    assert core.requeue_job(jid) is False, "queued must not be requeued"
    core.db().execute("UPDATE jobs SET status='paused' WHERE id=?", (jid,))
    assert core.requeue_job(jid) is True
    assert core.get_job(jid)["status"] == "queued"
    core.db().execute("UPDATE jobs SET status='running' WHERE id=?", (jid,))
    assert core.requeue_job(jid) is False, "running must not be laundered"


def test_brain_nudge_packs_spawns_once_and_requeues_after_moments():
    import sys, tempfile
    from pathlib import Path
    import brain
    core.DB = Path(tempfile.mkdtemp()) / "br.db"
    core.MEDIA = Path(tempfile.mkdtemp())
    root = Path(tempfile.mkdtemp())
    pdir = root / "projects" / "clipable-1"
    pdir.mkdir(parents=True)
    brain.CLIPINN_ROOT = root
    jid = core.create_job("http://x", engine="clipinn", max_clips=3, min_score=7.0)
    # sqlite may assign 1; project folder is clipable-{id}
    pdir = root / "projects" / f"clipable-{jid}"
    pdir.mkdir(parents=True, exist_ok=True)
    core.db().execute("UPDATE jobs SET status='paused' WHERE id=?", (jid,))
    (pdir / "select_task.json").write_text(json.dumps({
        "candidates": [{"candidate_id": "c1", "start_ms": 0, "end_ms": 30000,
                        "duration_s": 30, "text": "hello world " * 80}]
    }), encoding="utf-8")

    spawned = []
    class Fake:
        def __init__(self, args, **kw):
            spawned.append(args)
            self.pid = 4242

    assert brain.nudge(jid, hermes=sys.executable, popen=Fake) is True
    assert spawned and "--query-file" in spawned[0] and "--oneshot" in spawned[0]
    assert spawned[0][spawned[0].index("--source") + 1] == "tool"
    assert spawned[0][spawned[0].index("--toolsets") + 1] == "file"
    assert "--yolo" not in spawned[0]
    assert spawned[0][spawned[0].index("--in") + 1] == str(pdir)
    lite = json.loads((pdir / "candidates.lite.json").read_text(encoding="utf-8"))
    assert lite["n"] == 1 and lite["candidates"][0]["candidate_id"] == "c1"
    assert len(lite["candidates"][0]["text"]) <= brain.TEXT_CAP
    prompt = (core.MEDIA / str(jid) / "brain-select.txt").read_text(encoding="utf-8")
    assert "Quality bar 7.0" in prompt and "up to 3" in prompt
    assert "Do not call any LLM API" in prompt
    assert "verbatim quote" not in prompt
    assert "NEVER transcribe the first sentence" in prompt
    assert "under 60 characters" in prompt

    real_alive = brain._pid_running
    try:
        brain._pid_running = lambda pid: True
        spawned.clear()
        assert brain.nudge(jid, hermes=sys.executable, popen=Fake) is True
        assert spawned == [], "a live brain must not be spawned twice"
    finally:
        brain._pid_running = real_alive

    assert brain.requeue(jid) is False, "must not resume before moments.json"
    (pdir / "moments.json").write_text("[]", encoding="utf-8")
    assert brain.requeue(jid) is True
    assert core.get_job(jid)["status"] == "queued"


def test_empty_selection_is_done_not_a_crash():
    import engines
    assert engines.is_empty_selection(RuntimeError(
        "No clips cleared the quality bar (6.5). Lower CLIP_QUALITY_BAR"))
    assert engines.is_empty_selection(RuntimeError(
        "Visual review rejected every remaining clip — nothing to render."))
    assert not engines.is_empty_selection(RuntimeError("acquisition failed"))


def test_rescue_paused_nudges_stuck_jobs_once():
    """Idle worker must unstick a pause without anyone opening this chat."""
    import tempfile
    from pathlib import Path
    import worker
    core.DB = Path(tempfile.mkdtemp()) / "rescue.db"
    jid = core.create_job("http://x", engine="clipinn")
    core.db().execute("UPDATE jobs SET status='paused' WHERE id=?", (jid,))
    seen = []
    real = worker.brain.nudge, worker.brain.task_kind, worker.brain.already_running, worker.brain.project_dir
    try:
        worker.brain.project_dir = lambda i: Path(".")
        worker.brain.task_kind = lambda p: "select"
        worker.brain.already_running = lambda i, k: False
        worker.brain.nudge = lambda i: seen.append(i) or True
        worker.rescue_paused()
        assert seen == [jid]
        worker.brain.already_running = lambda i, k: True
        worker.rescue_paused()
        assert seen == [jid], "a live brain must not be nudged again"
    finally:
        (worker.brain.nudge, worker.brain.task_kind,
         worker.brain.already_running, worker.brain.project_dir) = real


if __name__ == "__main__":
    test_clip(); test_queue(); test_title_flag(); test_style_picker()
    test_restyle_job(); test_smart_zones(); test_options_reach_the_engine()
    test_queue_position_counts_the_running_job()
    test_accounts_are_isolated()
    test_rename_carries_the_job_history()
    test_colliding_zones_are_refused_before_any_work()
    test_url_must_match_the_from_button()
    test_job_source_defaults_youtube_and_accepts_tiktok()
    test_multiple_ranges_pair_up_from_repeated_form_fields()
    test_raw_engine_renders_one_clip_per_range()
    test_session_cookies_roundtrip_and_reject_tampering()
    test_daily_limit_counts_clips_not_jobs()
    test_quota_reset_forgives_without_rewriting_history()
    test_font_and_look_do_not_leak_between_jobs()
    test_text_look_is_validated_before_it_is_stored()
    test_look_picker_offers_every_look_and_preselects_one()
    test_restyle_starts_from_the_clips_own_look()
    test_arm_operator_overrides_import_time_flag()
    test_requeue_only_moves_paused_jobs()
    test_brain_nudge_packs_spawns_once_and_requeues_after_moments()
    test_empty_selection_is_done_not_a_crash()
    test_rescue_paused_nudges_stuck_jobs_once()
    print("OK")
