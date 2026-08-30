"""Print how many jobs are running. Used by serve.ps1 before it restarts anything.

ponytail: a file, not `py -c`. PowerShell re-parses the argument string and treats
the parentheses in COUNT(*) as its own syntax, which fails in a way that looks
nothing like the real cause.
"""
from core import db

print(db().execute("SELECT COUNT(*) n FROM jobs WHERE status='running'").fetchone()["n"])
