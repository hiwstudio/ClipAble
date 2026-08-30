# ClipAble — step 1 slice

Vertical slice only: `URL → job → download → clip → download link`.
No accounts, no editor, no captions, no credits. Those come after acquisition is proven.

## Run

    py -m uvicorn app:app --port 8000     # web UI at http://127.0.0.1:8000
    py worker.py                          # separate terminal: the job runner
    py test_core.py                       # offline self-check (no network)

## The step-1 question

Can we acquire reliably from a server, and at what cost per clip?

    py acqtest.py urls.txt                            # laptop baseline
    COOKIES_FROM_BROWSER= py acqtest.py urls.txt      # what a cloud box actually sees

Run the second form on the cloud box. The gap between those two success rates is the
number that decides whether this is a product or a demo.

## Engines

`engines.py` holds a dict of them. An engine takes a job and returns clips; how it gets
the media is its own business.

| engine | what it does | acquisition |
|---|---|---|
| `raw` | plain time-range cut | ClipAble downloads the full source |
| `clipinn` | rubric-scored 9:16 clips, burned-in subtitles, hooks, titles | the engine downloads only the segments it picked |

clipinn lives at `C:\Users\ALLTRON\content\creathor\clipinn` (override with `CLIPINN_ROOT`).
It returns `paused` when it needs a human scoring decision -- a product state the UI
shows, not a failure.

## Files

| file | role |
|---|---|
| `core.py` | job store (SQLite), `acquire()`, `clip()`, pinned ffmpeg |
| `worker.py` | claims one job, runs it, records every stage, requeues orphans on restart |
| `app.py` | one page + JSON API + `/healthz` |
| `acqtest.py` | acquisition reliability harness |
| `engines.py` | the engine registry: raw and clipinn |
| `test_core.py` | offline check for clip accuracy and the queue |

## Deliberate omissions

- One worker, SQLite claim. Postgres `SKIP LOCKED` when a second worker exists.
- Clips always re-encode: stream copy snapped starts to the previous keyframe.
- No auth, no rate limit, no storage cleanup. Not public-facing yet.

## Measured answer to the step-1 question (2026-08-25)

    home residential IP : 3/3, no cookies, 1080p
    datacenter IP       : 1/3, "Sign in to confirm you're not a bot" on the rest

Same two URLs failed on every repeat, same one succeeded at full 1080p. The gating is
per-video, not a random rate limit -- which is worse, because a user pastes one specific
URL and expects that one to work.

## Accounts

There is no sign-up page, by design. Accounts are made from the command line:

    py accounts.py list
    py accounts.py add <name>          # prints a generated password ONCE
    py accounts.py passwd <name>       # reset it
    py accounts.py claim <name>        # hand every unowned job to that account

Each account only ever sees the jobs it submitted: the listing, downloads, thumbnails,
restyle and /healthz are all filtered by owner, and another account's job id returns
404 rather than "forbidden" - saying "forbidden" would confirm the job exists.

Log in with the account NAME as username. An empty username no longer works.

Passwords are pbkdf2-sha256, 240k rounds, per-user salt. Verification runs the
derivation even for accounts that do not exist, so a wrong name and a wrong password
take the same time and the reply cannot be used to enumerate accounts.

## Starting automatically

`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\ClipAble.cmd` runs
serve.ps1 at logon. Task Scheduler needs admin; the Startup folder does not.

The Tailscale funnel is a persistent service and returns on its own, so only the web
and worker processes need starting. Both refuse to run twice, so a manual serve.ps1
afterwards is harmless.

## Serving it from this machine

The worker has to run here anyway — the residential IP is what YouTube answers. So the
web tier stays here too and a tunnel points the internet at it. Three terminals:

Permanent URL: **https://clipable.tail72cd86.ts.net** (Tailscale Funnel, free, survives
reboots). The funnel is already configured and restarts with Tailscale; only these two
need starting:

    $env:CLIPABLE_PASSWORD = Get-Content .clipable_password
    py -m uvicorn app:app --port 8000     # 1. web  (funnel proxies to this port)
    py worker.py                          # 2. jobs

Log in with an EMPTY username and the password in `.clipable_password` (gitignored).

The password is MANDATORY — with none set the app returns 503 and serves nothing. There
is deliberately no "localhost is trusted" exemption: the funnel proxies from 127.0.0.1,
so trusting localhost would wave the whole internet through.

Funnel controls:

    tailscale funnel status
    tailscale funnel --https=443 off      # take it off the internet

## Zero-cost path

Measured 2026-08-23: this machine's home IP pulls YouTube 3/3 with no cookies at all.
That residential IP is the scarce asset — the thing competitors pay proxy vendors for.

The worker *polls* the job table, so it does not need an inbound port or a public
address. It can run on the home machine while the web UI runs on a free tier, and
acquisition happens from the IP that is not blocked. No proxies, no server bill.

Ceiling, stated honestly: it scales to one machine's bandwidth and stays up only while
that machine is on. That is a launch, not a business. Revisit when paying users exist.
