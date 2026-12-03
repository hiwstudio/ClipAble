"""Create and manage ClipAble accounts.  There is deliberately no sign-up page.

  py accounts.py list
  py accounts.py add <name>            # generates a password and prints it once
  py accounts.py add <name> --password <pw>
  py accounts.py passwd <name>         # new password for an existing account
  py accounts.py claim <name>          # give this account every unowned job
  py accounts.py rename <old> <new>    # keeps the password and the job history
  py accounts.py limit <name> <n|none> # clips allowed per day; none = unlimited
  py accounts.py reset-quota <name>    # forgive today's usage, full allowance again
  py accounts.py telegram <name> --token T --chat C --clips
                                       # their own bot, their own chat, send the files

Each account only ever sees the jobs it submitted.
"""
import argparse, secrets, string, sys

import core

ALPHABET = string.ascii_lowercase + string.digits


def new_password(n=4):
    """Four short words-worth of entropy, easy to read aloud, hard to guess."""
    return "-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(n))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    a = sub.add_parser("add"); a.add_argument("name"); a.add_argument("--password")
    p = sub.add_parser("passwd"); p.add_argument("name"); p.add_argument("--password")
    c = sub.add_parser("claim"); c.add_argument("name")
    r = sub.add_parser("rename"); r.add_argument("old"); r.add_argument("new")
    lim = sub.add_parser("limit"); lim.add_argument("name"); lim.add_argument("value")
    rq = sub.add_parser("reset-quota"); rq.add_argument("name")
    tg = sub.add_parser("telegram"); tg.add_argument("name")
    tg.add_argument("--token"); tg.add_argument("--chat")
    tg.add_argument("--clips", dest="clips", action="store_true")
    tg.add_argument("--no-clips", dest="clips", action="store_false")
    tg.set_defaults(clips=None)
    args = ap.parse_args()

    if args.cmd == "list":
        rows = core.list_users()
        if not rows:
            print("no accounts yet")
            return
        for r in rows:
            n = core.db().execute("SELECT COUNT(*) n FROM jobs WHERE owner=?",
                                  (r["name"],)).fetchone()["n"]
            lim = (f"{r['daily_limit']}/day"
                  if r["daily_limit"] is not None else "unlimited")
            print(f"  {r['name']:<12} {n} job(s)  {lim}")
        return

    if args.cmd == "add":
        pw = args.password or new_password()
        try:
            core.create_user(args.name, pw)
        except Exception as e:
            sys.exit(f"could not create {args.name}: {e}")
        print(f"account : {args.name.strip().lower()}")
        print(f"password: {pw}")
        print("\nShown once. Write it down now.")
        return

    if args.cmd == "passwd":
        pw = args.password or new_password()
        if not core.set_password(args.name, pw):
            sys.exit(f"no such account: {args.name}")
        print(f"account : {args.name.strip().lower()}")
        print(f"password: {pw}")
        return

    if args.cmd == "rename":
        old, new = args.old.strip().lower(), args.new.strip().lower()
        conn = core.db()
        if not conn.execute("SELECT 1 FROM users WHERE name=?", (old,)).fetchone():
            sys.exit(f"no such account: {old}")
        if conn.execute("SELECT 1 FROM users WHERE name=?", (new,)).fetchone():
            sys.exit(f"{new} already exists")
        # jobs.owner stores the NAME, so the rename has to move both or the account
        # silently loses its history. One transaction, or neither change lands.
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE users SET name=? WHERE name=?", (new, old))
        moved = conn.execute("UPDATE jobs SET owner=? WHERE owner=?",
                             (new, old)).rowcount
        conn.execute("COMMIT")
        print(f"{old} -> {new} (password unchanged, {moved} job(s) carried over)")
        return

    if args.cmd == "reset-quota":
        name = args.name.strip().lower()
        if not core.reset_quota(name):
            sys.exit(f"no such account: {name}")
        lim = core.get_daily_limit(name)
        print(f"{name}: today's usage forgiven - "
              f"{lim if lim is not None else 'unlimited'} clip(s) available again")
        return

    if args.cmd == "limit":
        name = args.name.strip().lower()
        value = None if args.value.strip().lower() == "none" else int(args.value)
        if value is not None and value < 1:
            sys.exit("limit must be a positive number of clips, or 'none'")
        if not core.set_daily_limit(name, value):
            sys.exit(f"no such account: {name}")
        print(f"{name}: {value if value is not None else 'unlimited'} clip(s)/day")
        return

    if args.cmd == "telegram":
        name = args.name.strip().lower()
        if not core.db().execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone():
            sys.exit(f"no such account: {name}")
        sets, vals = [], []
        if args.token:
            sets.append("telegram_token=?"); vals.append(args.token.strip())
        if args.chat:
            sets.append("telegram_chat_id=?"); vals.append(args.chat.strip())
        if args.clips is not None:
            sets.append("telegram_send_clips=?"); vals.append(1 if args.clips else 0)
        if sets:                                  # no flags = show what is configured
            core.db().execute(f"UPDATE users SET {', '.join(sets)} WHERE name=?",
                              (*vals, name))
        r = core.db().execute("SELECT telegram_token, telegram_chat_id, telegram_send_clips "
                              "FROM users WHERE name=?", (name,)).fetchone()
        tok = r["telegram_token"] or ""
        print(f"{name}: bot {'set (' + tok[:10] + '...)' if tok else 'not set'} · "
              f"chat {r['telegram_chat_id'] or 'not set'} · "
              f"send clips {'yes' if r['telegram_send_clips'] else 'no'}")
        return

    if args.cmd == "claim":
        name = args.name.strip().lower()
        if not core.db().execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone():
            sys.exit(f"no such account: {name}")
        cur = core.db().execute(
            "UPDATE jobs SET owner=? WHERE owner IS NULL OR owner=''", (name,))
        print(f"{cur.rowcount} existing job(s) now belong to {name}")


if __name__ == "__main__":
    main()
