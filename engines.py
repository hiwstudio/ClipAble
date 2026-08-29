"""Clip engines. An engine takes a job and returns clips; how it gets the media is
its own business. clipinn downloads only the segments it selected, so it owns
acquisition; raw pulls the whole source first.

ponytail: a dict, not a plugin system. Two engines is exactly when the shape becomes
visible and not one line before.
"""
import json, os, sys
from pathlib import Path

from core import acquire, clip, probe

CLIPINN_ROOT = Path(os.environ.get(
    "CLIPINN_ROOT", r"C:\Users\ALLTRON\content\creathor\clipinn"))


# Scoring model. clipinn scores every candidate in its own call - a measured job was
# 168 candidates, ~160k prompt tokens - so the per-token price matters more than the
# sticker price suggests. v4-flash works out at roughly $0.02 per job.
# Set CLIPABLE_LLM_MODEL to minimax/minimax-m3:free to go back to zero cost.
LLM_MODEL = os.environ.get("CLIPABLE_LLM_MODEL", "deepseek/deepseek-v4-flash")


def raw(job, workdir):
    """Plain time-range cut. No selection, no captions — the honest baseline."""
    src, method = acquire(job["url"], workdir)
    out = workdir / "clip.mp4"
    clip(src, out, job["start_s"], job["end_s"])
    h, dur = probe(out)
    return {"acq_method": method, "src_bytes": os.path.getsize(src), "paused": False,
            "clips": [{"file": str(out), "duration_s": round(dur, 1), "height": h}]}


def clipinn(job, workdir):
    """Rubric-scored viral clips, 9:16, subtitles burned in.

    Returns paused=True when the engine needs a human decision (no LLM key ->
    moments must be scored by hand). That is a real product state, not a failure.
    """
    # clipinn auto-detects CLAUDECODE=1 and switches to operator mode, where it pauses
    # and waits for Claude Code to score by hand. A worker started from a Claude Code
    # session inherits that var and silently stops being a server. Must be set BEFORE
    # clipinn.config is imported - it reads env at import time.
    os.environ["AGENT_OPERATOR"] = "0"
    os.environ.setdefault("LLM_MODEL", LLM_MODEL)

    if str(CLIPINN_ROOT) not in sys.path:
        sys.path.insert(0, str(CLIPINN_ROOT))
    from clipinn import pipeline, config, styles

    # clipinn's CLI sets these module globals before running; the web tier is just
    # another front end, so it does the same. STYLES is the authority on valid names -
    # never hardcode the list here, or a new engine style silently stops being offered.
    style = (job["style"] or "blur").strip().lower()
    if style not in styles.STYLES:
        raise ValueError(f"unknown style {style!r}; have {', '.join(styles.STYLES)}")
    config.STYLE = style

    project = f"clipable-{job['id']}"
    completed = pipeline.run(project, job["url"])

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
    return {"acq_method": "clipinn", "src_bytes": None,
            "paused": not completed, "project_dir": str(pdir), "clips": clips}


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


ENGINES = {"raw": raw, "clipinn": clipinn, "restyle": restyle}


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
