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


ENGINES = {"raw": raw, "clipinn": clipinn}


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
