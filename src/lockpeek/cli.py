"""Command line: lockpeek check, lockpeek demo."""
import argparse
import json
import re
import sys
from dataclasses import asdict
from pathlib import Path

from .check import LEVELS, check

SUM = {"stop": ("statement makes everyone wait", "statements make everyone wait"), "writes": ("makes writes wait", "make writes wait"), "moment": ("takes a short lock", "take a short lock"), "unread": ("was not checked", "were not checked"), "fine": ("is fine", "are fine")}


def gather(paths):
    """Text of files, and of the .sql files in folders, in name order. Files that undo a change are skipped."""
    out = []
    for p in map(Path, paths):
        files = sorted(f for f in p.rglob("*.sql") if not re.search(r"\bdown\b", f.name)) if p.is_dir() else [p]
        out += [f.read_text(encoding="utf-8", errors="replace") for f in files]
    return "\n;\n".join(out)


def report(found, limited=False):
    out = []
    for f in found:
        sql = " ".join(f.sql.split())
        out += ["", f"{LEVELS[f.level]:<15} line {f.line}: {sql if len(sql) < 110 else sql[:107] + '...'}"]
        pad = " " * 16
        for t, mode, waits in f.locks:
            out.append(f"{pad}{t}: {mode}, {dict(all='reads and writes wait', writes='writes wait, reads go on', none='reads and writes go on')[waits]}")
        if f.level in ("stop", "writes") and f.work:
            out.append(pad + ("The table is written again while they wait. A big table takes long." if f.work == "rewrites" else "The table is read from start to end while they wait. A big table takes long."))
        out += [f"{pad}Why: {w}" for w in f.why] + [f"{pad}Not sure: {w}" for w in f.unsure] + [f"{pad}Safer: {w}" for w in f.safer]
    n = {k: sum(f.level == k for f in found) for k in LEVELS}
    out += ["", ", ".join(f"{v} {SUM[k][v != 1]}" for k, v in n.items() if v) or "No statement here takes a lock on a table."]
    if n["stop"] + n["writes"] + n["moment"] and not limited:
        out.append("Tip: a short lock still has to wait for running queries, and everyone queues behind it. Start with SET lock_timeout = '2s' and try again if it fails.")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="lockpeek", description="Which statements in a Postgres migration make everyone wait.")
    sub = ap.add_subparsers(dest="do", required=True)
    c = sub.add_parser("check", help="read a migration")
    c.add_argument("file", help="a .sql file, or - to read from the keyboard or a pipe")
    c.add_argument("--after", nargs="+", default=[], metavar="PATH", help="what ran before: older migrations or a schema dump, files or folders")
    c.add_argument("--version", type=int, choices=(17, 18), default=18, help="Postgres version (18)")
    c.add_argument("--one-transaction", action="store_true", help="the tool that runs the file wraps it in one transaction")
    c.add_argument("--fail", action="store_true", help="exit with 1 if people have to wait for long")
    c.add_argument("--json", action="store_true")
    d = sub.add_parser("demo", help="check the example migration and write demo/index.html")
    d.add_argument("--out", default="demo/index.html")
    a = ap.parse_args(argv)
    if a.do == "demo":
        from .demo import run
        return run(Path(a.out))
    try:
        sql = sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8", errors="replace")
        found = check(sql, gather(a.after), a.version, a.one_transaction)
    except OSError as e:
        print(f"lockpeek: {e}", file=sys.stderr)
        return 2
    print(json.dumps([asdict(f) for f in found], indent=1) if a.json else report(found, "lock_timeout" in sql.lower()).lstrip("\n"))
    return int(a.fail and any(f.level in ("stop", "writes") for f in found))


if __name__ == "__main__":
    sys.exit(main())
