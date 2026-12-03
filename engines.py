"""Clip engines. An engine takes a job and returns clips; how it gets the media is
its own business. clipinn downloads only the segments it selected, so it owns
acquisition; raw pulls the whole source first.

ponytail: a dict, not a plugin system. Two engines is exactly when the shape becomes
visible and not one line before.
"""
import importlib, json, os, sys
from pathlib import Path

from core import acquire, clip, probe
import downloader

# ponytail: owner's layout first, then the copy bundled in a CutLab clone; env wins.
CLIPINN_ROOT = Path(os.environ.get("CLIPINN_ROOT") or next(
    (p for p in [Path.home() / "content" / "creathor" / "clipinn",
                 Path.home() / "content" / "CutLab" / "engines" / "clipinn"]
     if p.exists()), Path.home() / "content" / "CutLab" / "engines" / "clipinn"))


# Scoring brain is Hermes (operator mode), not OpenRouter. CLIPABLE_LLM_MODEL is
# leftover for a solo API run if someone forces AGENT_OPERATOR=0.
LLM_MODEL = os.environ.get("CLIPABLE_LLM_MODEL", "deepseek/deepseek-v4-flash")


def raw(job, workdir):
    """Cut one or more chosen time ranges — same layouts as clipinn, no scoring.

    You already know what you want, so nothing is scored. Everything AFTER the
    choice is the same machinery: each range is fetched as its own section (not
    the whole video), transcribed for that window only, and rendered in the
    chosen layout. Several ranges from one video become several clips on one job,
    the same shape clipinn already returns.

    Subtitles are earned, not assumed: if a window has no speech worth showing,
    the transcript comes back empty and the clip is rendered clean rather than
    stamped with nothing.
    """
    os.environ["AGENT_OPERATOR"] = "0"
    if str(CLIPINN_ROOT) not in sys.path:
        sys.path.insert(0, str(CLIPINN_ROOT))
    from clipinn import config, fonts, render, styles, youtube

    style = (job["style"] or "blur").strip().lower()
    if style not in styles.STYLES:
        raise ValueError(f"unknown style {style!r}; have {', '.join(styles.STYLES)}")
    config.STYLE = style
    apply_options(job, config, fonts)

    is_tiktok = (job["source"] or "youtube") == "tiktok"
    if job["ranges_json"]:
        ranges = json.loads(job["ranges_json"])
    else:
        ranges = [[job["start_s"] or 0, job["end_s"]]]
    if not ranges:
        raise ValueError("no time range given")

    workdir.mkdir(parents=True, exist_ok=True)
    split_image = Path(job["split_image"]) if job["split_image"] else None
    clips, total_bytes = [], 0
    tiktok_source = None
    if is_tiktok:
        tiktok_source, _method = acquire(job["url"], workdir, source="tiktok")
        total_bytes = os.path.getsize(tiktok_source)
    for i, (start_s, end_s) in enumerate(ranges, 1):
        start_s = float(start_s or 0)
        end_s = float(end_s) if end_s else start_s + 30
        if end_s <= start_s:
            raise ValueError(f"clip {i}: end ({end_s}s) must be after start ({start_s}s)")

        segdir = workdir if len(ranges) == 1 else workdir / f"range_{i}"
        segdir.mkdir(parents=True, exist_ok=True)
        segment = segdir / "section.mp4"
        if (not is_tiktok and segment.exists()
                and not youtube.media_covers(
                    segment, int((end_s - start_s + min(config.SEGMENT_PAD_S, start_s)
                                  + config.SEGMENT_PAD_S) * 1000), require_audio=True)):
            segment.unlink()
        if not segment.exists():
            if is_tiktok:
                clip(tiktok_source, segment, start_s, end_s)
            else:
                with downloader.clipinn_transport(youtube):
                    youtube.download_section(job["url"], int(start_s * 1000),
                                             int(end_s * 1000), segment)
        if not is_tiktok:
            total_bytes += os.path.getsize(segment)

        if is_tiktok:
            _height, segment_duration = probe(segment)
            clip_row = {
                "clip_id": f"clip_{i:02d}",
                "candidate_id": f"range_{int(start_s)}_{int(end_s)}",
                "start_ms": 0, "end_ms": int(segment_duration * 1000),
                "suggested_title": "", "hook_text": "",
                "download_offset_s": 0,
            }
        else:
            clip_row = {
                "clip_id": f"clip_{i:02d}",
                "candidate_id": f"range_{int(start_s)}_{int(end_s)}",
                "start_ms": int(start_s * 1000), "end_ms": int(end_s * 1000),
                "suggested_title": "", "hook_text": "",
                # download_section pads by SEGMENT_PAD_S, clamped at the start of the video
                "download_offset_s": min(config.SEGMENT_PAD_S, start_s),
            }
        out = render.render_clip(clip_row, segment, workdir / "clips" / style,
                                 split_image=split_image)
        h, dur = probe(out)
        clips.append({"file": str(Path(out).resolve()), "duration_s": round(dur, 1),
                      "height": h})

    acq = f"range:full:impersonate:chrome:{style}" if is_tiktok else f"range:{style}"
    return {"acq_method": acq, "src_bytes": total_bytes,
            "paused": False, "clips": clips}


def full_video(job, workdir):
    """Render the complete source through the normal ClipAble edit pipeline.

    Unlike the scored engine, this intentionally does no moment selection. Unlike
    the range engine, it acquires the whole source and uses its measured duration
    so an empty end field means the actual end of the video, not a 30 second default.
    """
    os.environ["AGENT_OPERATOR"] = "0"
    if str(CLIPINN_ROOT) not in sys.path:
        sys.path.insert(0, str(CLIPINN_ROOT))
    from clipinn import config, fonts, render, styles

    style = (job["style"] or "blur").strip().lower()
    if style not in styles.STYLES:
        raise ValueError(f"unknown style {style!r}; have {', '.join(styles.STYLES)}")
    config.STYLE = style
    apply_options(job, config, fonts)

    workdir.mkdir(parents=True, exist_ok=True)
    source, method = acquire(job["url"], workdir,
                             source=job["source"] or "youtube")
    _height, duration_s = probe(source)
    if duration_s <= 0:
        raise ValueError("could not determine the source video duration")

    clip_row = {
        "clip_id": "full_video",
        "candidate_id": "full_video",
        "start_ms": 0,
        "end_ms": int(duration_s * 1000),
        "suggested_title": "",
        "hook_text": "",
        "download_offset_s": 0,
    }
    out = render.render_clip(clip_row, Path(source), workdir / "clips" / style,
                             split_image=Path(job["split_image"]) if job["split_image"] else None)
    out_height, out_duration = probe(out)
    return {"acq_method": f"full:{method}:{style}",
            "src_bytes": os.path.getsize(source), "paused": False,
            "clips": [{"file": str(Path(out).resolve()),
                       "duration_s": round(out_duration, 1),
                       "height": out_height}]}


def is_empty_selection(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "quality bar" in msg or "nothing to render" in msg


def arm_operator(config):
    """Hermes is the brain. Must be written onto the module every job: clipinn.config
    is imported once and OPERATOR_MODE is computed at import time, so env alone
    would only win for the first job in this worker."""
    os.environ["AGENT_OPERATOR"] = "1"
    config.OPERATOR_MODE = True
    config.LLM_ENABLED = False


def clipinn(job, workdir):
    """Rubric-scored viral clips, 9:16, subtitles burned in.

    Returns paused=True when selection (or visual review) needs the brain.
    The worker pings Hermes; Hermes writes the task file and requeues.
    """
    os.environ.setdefault("LLM_MODEL", LLM_MODEL)

    if str(CLIPINN_ROOT) not in sys.path:
        sys.path.insert(0, str(CLIPINN_ROOT))
    from clipinn import pipeline, config, fonts, styles, youtube
    arm_operator(config)

    # clipinn's CLI sets these module globals before running; the web tier is just
    # another front end, so it does the same. STYLES is the authority on valid names -
    # never hardcode the list here, or a new engine style silently stops being offered.
    style = (job["style"] or "blur").strip().lower()
    if style not in styles.STYLES:
        raise ValueError(f"unknown style {style!r}; have {', '.join(styles.STYLES)}")
    config.STYLE = style
    apply_options(job, config, fonts)

    # A normal Shorts URL can be shorter than the default 30-second minimum.
    # Shrink only that job's window band to its source duration so the existing
    # candidate/scoring/render pipeline can still find a complete short moment.
    if ((job["source"] or "youtube") == "youtube"
            and "/shorts/" in (job["url"] or "").lower()):
        with downloader.clipinn_transport(youtube):
            duration_s = float(youtube.video_info(job["url"]).get("duration_s") or 0)
        if 0 < duration_s < config.MIN_CLIP_SECONDS:
            upper = max(2, min(config.MAX_CLIP_SECONDS, int(duration_s)))
            lower = max(1, min(config.MIN_CLIP_SECONDS, int(duration_s * 0.5)))
            if lower >= upper:
                lower = upper - 1
            config.MIN_CLIP_SECONDS = lower
            config.MAX_CLIP_SECONDS = upper
            config.validate()

    project = f"clipable-{job['id']}"
    split_image = Path(job["split_image"]) if job["split_image"] else None
    # clipinn is URL-only by construction: it probes YouTube metadata and prefers
    # captions over transcription. A local file needs a different front half, so
    # uploads route to a different engine rather than being faked here.
    original_download_section = youtube.download_section
    if (job["source"] or "youtube") == "tiktok":
        tiktok_source = {}

        def download_tiktok_section(url, start_ms, end_ms, out_path,
                                    max_res=None, _attempt=1):
            if "path" not in tiktok_source:
                tiktok_source_dir = workdir / "tiktok_source"
                tiktok_source["path"], _method = acquire(
                    url, tiktok_source_dir, source="tiktok")
                _height, tiktok_source["duration"] = probe(tiktok_source["path"])
            pad = config.SEGMENT_PAD_S
            start = max(0.0, start_ms / 1000 - pad)
            end = min(tiktok_source["duration"], end_ms / 1000 + pad)
            if end <= start:
                raise ValueError("the selected TikTok section is outside the video")
            clip(tiktok_source["path"], out_path, start, end)
            return Path(out_path)

        # yt-dlp's TikTok section selector can reject available formats. Fetch the
        # small source once with Chrome impersonation, then cut each chosen range locally.
        youtube.download_section = download_tiktok_section
    download_failures = []
    try:
        with downloader.clipinn_transport(youtube) as download_failures:
            completed = pipeline.run(project, job["url"], split_image=split_image)
    except RuntimeError as e:
        # Empty is a finished job, not a crash. The UI already has "no clips passed
        # the bar". Raising made May wait two hours then see failed.
        if is_empty_selection(e):
            return {"acq_method": "clipinn", "src_bytes": None, "paused": False,
                    "project_dir": str(Path(config.PROJECTS_DIR) / project), "clips": []}
        if "every segment download failed" in str(e).lower() and download_failures:
            raise RuntimeError("All selected sections failed to download. "
                               + download_failures[-1]) from e
        raise
    finally:
        youtube.download_section = original_download_section

    pdir = Path(config.PROJECTS_DIR) / project
    manifest = pdir / "clips.json"
    clips = []
    if manifest.exists():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        # clipinn writes file paths relative to its project dir; ClipAble serves them
        # from anywhere, so resolve them here rather than at every read site.
        clips = [{"file": str((pdir / c["file"]).resolve()) if c.get("file") else None,
                  "duration_s": c.get("duration_s"),
                  "score": c.get("score"), "title": c.get("suggested_title", ""),
                  "hook": c.get("hook_text", ""), "caption": c.get("caption", ""),
                  "hashtags": c.get("hashtags", []),
                  "title_supported": c.get("title_supported"),
                  "title_problem": c.get("title_problem", "")}
                 for c in data.get("clips", [])]
    result = {"acq_method": "clipinn", "src_bytes": None,
              "paused": not completed, "project_dir": str(pdir), "clips": clips}
    if completed and clips and download_failures.sections:
        result["retry_downloads"] = True
        result["warning"] = (f"{len(download_failures.sections)} selected moment(s) could not be "
                             "downloaded. Available clips are below. "
                             + next(iter(download_failures.sections.values())))
    return result


ZONES = ("top", "middle", "bottom")


# clipinn's config is a MODULE, imported once and shared by every job the worker
# runs. Options are therefore sticky: without this snapshot, job A's caption zone
# silently governs job B, and a job with no options set would inherit whatever the
# last one chose. Captured on first use, before anything has been written to it.
_PRISTINE = {}
# OUT_WIDTH/HEIGHT are in here because the "original" style rewrites them to the
# source size; without restoring them the next job would render at the last clip's
# dimensions instead of 1080x1920.
# SUB_FONT and ACTIVE_FONT_FILE were missing from this list, so a job that picked no
# font rendered in whatever font the previous person's job had chosen. TEXT_STYLE
# joins them for the same reason.
_TUNABLE = ("CAPTION_POSITION", "SUBTITLE_POSITION", "SUB_STYLE", "MAX_CLIPS",
            "MIN_SCORE", "MIN_CLIP_SECONDS", "MAX_CLIP_SECONDS",
            "OUT_WIDTH", "OUT_HEIGHT", "SUB_FONT", "ACTIVE_FONT_FILE", "TEXT_STYLE")


# Where text can sit WITHOUT covering the picture, read off each layout's geometry:
#
#   blur      video occupies a centred band; the top and bottom are blurred filler,
#             and a top caption is auto-fitted inside that band (styles hook_box).
#   split     video occupies the TOP half and a still fills the bottom, so a top
#             caption lands on the video. Middle sits on the seam, bottom on the still.
#   center    full-frame crop - everything overlays video, so use the conventions:
#   face      caption up top out of the way, subtitles along the bottom.
#   original  source frame, same convention.
#
# These are DEFAULTS, applied only when the job leaves a zone unset. An explicit
# choice always wins, including a deliberately bad one.
SMART_ZONES = {
    "blur":     {"captions": "top",    "subtitles": "bottom"},
    "split":    {"captions": "middle", "subtitles": "bottom"},
    "center":   {"captions": "top",    "subtitles": "bottom"},
    "face":     {"captions": "top",    "subtitles": "bottom"},
    "original": {"captions": "top",    "subtitles": "bottom"},
}
DEFAULT_ZONES = {"captions": "top", "subtitles": "bottom"}


def smart_zones(style):
    return SMART_ZONES.get((style or "").strip().lower(), DEFAULT_ZONES)


def apply_options(job, config, fonts):
    """Push a job's options onto clipinn's runtime config, exactly as its CLI does.

    Everything here already existed in the engine; only the CLI could reach it. A NULL
    option means "use the engine default" — which is why every tunable is reset from
    the pristine snapshot first rather than left as the previous job left it.
    """
    if not _PRISTINE:
        _PRISTINE.update({k: getattr(config, k, None) for k in _TUNABLE})
    for k, v in _PRISTINE.items():
        setattr(config, k, v)

    def zone(v):
        v = (v or "").strip().lower()
        return v if v in ZONES else None      # "off", "" and junk all mean no layer

    # "" / NULL means auto: place text where this style leaves room for it.
    auto = smart_zones(job.get("style") if hasattr(job, "get") else job["style"])
    caps_raw, subs_raw = job["captions_pos"], job["subtitles_pos"]
    caps = auto["captions"] if not caps_raw else zone(caps_raw)
    subs = auto["subtitles"] if not subs_raw else zone(subs_raw)
    # Two text layers in one zone would overlap illegibly; the CLI prevents it by
    # offering only free zones, and the web form must not be able to bypass that.
    # Checked BEFORE anything is written, so a rejected job leaves no half-applied state.
    if caps and subs and caps == subs:
        raise ValueError(f"captions and subtitles cannot both sit at the {caps}")
    config.CAPTION_POSITION, config.SUBTITLE_POSITION = caps, subs

    if job["sub_style"] in ("word", "phrase", "karaoke"):
        config.SUB_STYLE = job["sub_style"]
    if job["font"]:
        fonts.apply_font(job["font"])
    raw_style = _opt(job, "text_style")
    if raw_style:
        # resolved in full here, so the engine's font installer can see which font
        # files each layer needs before the render graph is built
        config.TEXT_STYLE = _clipinn("textstyle").resolve(json.loads(raw_style))
    if job["max_clips"]:
        config.MAX_CLIPS = int(job["max_clips"])
    if job["min_score"] is not None:
        config.MIN_SCORE = float(job["min_score"])
    if job["clip_min_s"]:
        config.MIN_CLIP_SECONDS = int(job["clip_min_s"])
    if job["clip_max_s"]:
        config.MAX_CLIP_SECONDS = int(job["clip_max_s"])
    config.validate()          # the engine's own checks, before any work is done


def _opt(job, key):
    """A job column that may be absent: old rows predate it, and tests pass plain dicts."""
    return job[key] if key in job.keys() else None


def _clipinn(module):
    if str(CLIPINN_ROOT) not in sys.path:
        sys.path.insert(0, str(CLIPINN_ROOT))
    return importlib.import_module(f"clipinn.{module}")


def available_looks():
    """[(key, label, preset)] from clipinn - the engine holds the one definition of
    each look, so the picker cannot drift from what actually renders."""
    return [(k, p["label"], p) for k, p in _clipinn("textstyle").PRESETS.items()]


def clean_text_style(spec):
    """Validate a look from a form against the engine's schema and installed fonts."""
    return _clipinn("textstyle").clean(spec, available_fonts())


def available_fonts():
    """Font names clipinn can actually render with, built-ins plus fonts/*.ttf."""
    try:
        if str(CLIPINN_ROOT) not in sys.path:
            sys.path.insert(0, str(CLIPINN_ROOT))
        from clipinn import fonts
        return [f["name"] for f in fonts.list_fonts()]
    except Exception:
        return ["Arial", "Impact", "Verdana", "Georgia"]


def restyle(job, workdir):
    """Re-render ONE existing clip in a different layout.

    The expensive work is already done: the segment for this moment is on disk and
    the moment itself was chosen and scored. Only the 9:16 render is redone, which
    is under a minute against the ~19 the original job took. That is what makes the
    style picker a choice rather than a bet.

    Reads the ENGINE's clips.json rather than what ClipAble stored, because rendering
    needs start_ms/end_ms/candidate_id that the display copy has no reason to keep.
    """
    os.environ["AGENT_OPERATOR"] = "0"
    if str(CLIPINN_ROOT) not in sys.path:
        sys.path.insert(0, str(CLIPINN_ROOT))
    from clipinn import config, render, styles

    style = (job["style"] or "blur").strip().lower()
    if style not in styles.STYLES:
        raise ValueError(f"unknown style {style!r}; have {', '.join(styles.STYLES)}")

    pdir = Path(config.PROJECTS_DIR) / f"clipable-{job['parent_job']}"
    clips = json.loads((pdir / "clips.json").read_text(encoding="utf-8"))["clips"]
    idx = job["parent_clip"]
    if idx >= len(clips):
        raise ValueError(f"clip {idx} does not exist in job {job['parent_job']}")
    c = dict(clips[idx])

    # candidate_id keys the downloaded segment and lives only in moments.json;
    # match on the time span, which is stable across both files.
    moments = json.loads((pdir / "moments.json").read_text(encoding="utf-8"))
    cand = next((m.get("candidate_id") for m in moments
                 if m.get("start_ms") == c["start_ms"] and m.get("end_ms") == c["end_ms"]),
                c["clip_id"])
    segment = pdir / "segments" / f"{cand}.mp4"
    if not segment.exists():
        raise RuntimeError(
            f"the source segment for this clip is gone ({segment.name}); "
            "re-run the original job to fetch it again")

    c["candidate_id"] = cand
    c["download_offset_s"] = min(config.SEGMENT_PAD_S, c["start_ms"] / 1000)
    config.STYLE = style
    from clipinn import fonts
    apply_options(job, config, fonts)

    # each style renders into its own folder: render_clip skips an existing output,
    # so sharing one folder would hand back the original layout unchanged.
    out = render.render_clip(c, segment, pdir / "clips" / style)

    return {"acq_method": f"restyle:{style}", "src_bytes": None, "paused": False,
            "project_dir": str(pdir),
            "clips": [{"file": str(Path(out).resolve()),
                       "duration_s": c.get("duration_s"), "score": c.get("score"),
                       "title": c.get("suggested_title", ""),
                       "hook": c.get("hook_text", ""), "caption": c.get("caption", ""),
                       "hashtags": c.get("hashtags", []),
                       "title_supported": c.get("title_supported"),
                       "title_problem": c.get("title_problem", "")}]}


ENGINES = {"raw": raw, "full": full_video, "clipinn": clipinn, "restyle": restyle}


# Human labels for the engine's style names. Anything the engine gains that is not
# listed here still appears, using its own docstring - the engine stays the authority.
STYLE_LABELS = {
    "blur":   "Blurred background",
    "center": "Centre crop",
    "split":  "Split screen",
    "face":   "Face tracking",
}


def available_styles():
    """[(name, label, description)] straight from clipinn, so a style added to the
    engine shows up in the UI without anyone remembering to update a list here."""
    try:
        if str(CLIPINN_ROOT) not in sys.path:
            sys.path.insert(0, str(CLIPINN_ROOT))
        from clipinn import styles
        return [(n, STYLE_LABELS.get(n, n.title()), d) for n, d in styles.describe()]
    except Exception:
        # The picker must still render if the engine cannot be imported.
        return [(n, l, "") for n, l in STYLE_LABELS.items()]
