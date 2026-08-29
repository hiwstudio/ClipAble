# ClipAble — Design Spec

## Phase 0 brief

**Purpose.** Paste a link, get post-ready vertical clips. In five seconds a user must feel:
*my video is being worked on, and I will know the moment it is done.*

**Audience.** Creators and clippers. Comfortable with YouTube, CapCut, scheduling tools.
Not developers. **Phone-first** — measured behaviour: jobs are submitted from a phone and
collected later, and the laptop is only where the work physically happens.

**The thing most clipping UIs get wrong.** They present processing as a spinner and a
promise. ClipAble knows *which stage* a job is in (downloading, scoring 168 candidates,
rendering clip 3 of 6), how long it has been there, and when a title is not supported by
its own transcript. That knowledge is the product's real advantage, and the interface
should spend its budget showing it rather than decorating a progress bar.

**Non-negotiable states** — all observed in real runs, none invented:
`queued · downloading · scoring · rendering · done · paused · failed`,
plus per-clip: duration, rubric score, title, caption, hashtags, and
**title-not-supported** warnings.

## Constraints that shape the design

- A clipinn job takes **~19 minutes**. Waiting is the default state, not the exception —
  the waiting screen is the main screen, and it must be worth looking at.
- Output is **9:16 vertical**. Any grid that assumes landscape thumbnails is wrong.
- One worker, one machine: **jobs are sequential**. A queue position is honest and useful.
- Telegram already notifies on completion, so the UI never has to beg for attention.

## Three directions (the decision this spec exists to make)

| | D1 Control Room | D2 Studio Light | D3 Creator Soft |
|---|---|---|---|
| Style | S2 Dark Hi-Tech | S1 Premium Minimal | S4 Soft SaaS |
| Voice | precise, live, technical | credible, calm, exact | warm, quick, encouraging |
| Benchmark | Linear / Vercel | Stripe / Notion | Descript / Airtable |
| Accent | electric violet | indigo | warm coral |
| Bet | pipeline visibility is the product | trustworthy production tool | lowest friction to posting |

Chosen: **C — Creator Soft** (S4), built into app.py.

Accent warm coral #f97316 · Manrope 500–800 + IBM Plex Mono for numbers · radius 16
card / 14 clip / 999 pill · warm neutral base #faf9f7.

Critique pass changed four things, all real failures rather than taste:
- `--ink-3` was #a39d92 on #faf9f7, about 2.4:1 — below the 4.5:1 floor for the hint,
  source and empty-state text. Now #7d766b.
- Save button 36px and the engine select 38px, both under the 44px touch minimum.
- Odd spacing values (9/11/13/15/26/30) pulled onto the 4px scale.
- Dead CSS: an `h2` rule with no `h2` on the page, two unused tokens, one unused import.

## Rules carried from the library

Tokens only, no hardcoded values. 4px spacing scale. Every state designed, including
empty and failed. 44px touch targets. Focus-visible rings. Reduced motion honored.
Nothing over 400ms in-app.
