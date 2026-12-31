"""Compare lockpeek and simpler rules with what Postgres did. Usage: study.py dev|test [--show N]"""
import copy
import json
import sys
from collections import Counter
from pathlib import Path

from lockpeek.judge import FULL, NAMES, SHARE, SRE, Answer, Database, Read
from lockpeek.words import statements

ROOT = Path(__file__).parent.parent
MODES = {v.title().replace(" ", "") + "Lock": k for k, v in NAMES.items()}
SKIP = {"insert", "update", "delete", "select", "with", "copy", "values", "explain", "set", "do", "merge", "table", "prepare", "execute"}  # not changes to the schema


def truth(s):
    """table -> who waits, and whether a table was read or rewritten"""
    waits, strongest = {}, {}
    for r in s["rels"]:
        n = r["of"] if r["kind"] in "iI" else r["name"]
        if n is None or r["kind"] in "Sv":
            continue
        n = n.removeprefix("public.")
        m = max(MODES[x] for x in r["modes"])
        w = "all" if m == FULL else "writes" if m >= SHARE and r["kind"] not in "iI" else "none"
        waits[n] = max(waits.get(n, "none"), w, key=["none", "writes", "all"].index)
        if r["kind"] not in "iI":
            strongest[n] = max(strongest.get(n, 0), m)
    work = any((r["read"] or r["rewritten"]) and r["kind"] in "rm" for r in s["rels"]) and not s["sql"].lower().startswith("truncate")
    waits = {n: w for n, w in waits.items() if w != "none"}
    work = work and bool(waits)  # work that nobody waits for does not count
    return waits, work, any(r["rewritten"] and r["kind"] in "rm" for r in s["rels"]) and work, strongest


def simple(st, db):
    """What a careful person says from the first words alone."""
    a, r = Answer(), Read(st.words)
    t = " ".join(w.text for w in st.words if w.kind == "word")
    if t.startswith("alter table"):
        r.i = 2
        r.got("if", "exists")
        r.got("only")
        a.hold(db.table(r.name()), FULL)
        if " type " in t:
            a.work = "rewrites"
        elif " add constraint " in t or " set not null" in t or " add primary" in t or " add foreign" in t or " add unique" in t or " add check" in t:
            a.work = "reads" if "not valid" not in t else ""
    elif t.startswith(("create index", "create unique index")):
        r.i = next(i for i, w in enumerate(st.words) if w == "on") + 1
        r.got("only")
        a.hold(db.table(r.name()), SHARE)
        a.work = "reads"
    elif t.startswith(("drop table", "truncate")):
        r.i = 1
        r.got("table")
        r.got("if", "exists")
        a.hold(db.table(r.name()), FULL)
    elif t.startswith(("create trigger", "drop trigger", "create constraint trigger")):
        r.i = next((i for i, w in enumerate(st.words) if w == "on"), 0) + 1
        a.hold(db.table(r.name()), FULL if t.startswith("drop") else SRE)
    elif t.startswith("drop index"):
        r.i = 2
        r.got("if", "exists")
        a.hold(db.by_index(r.name()), FULL)
    return a


def score(path, version, show=0, every=None):
    tally, misses = {}, []
    for f in json.load(open(path)):
        db, kept = Database(version, complete=True), None
        for s in f["statements"]:
            st = statements(s["sql"])[0]
            if not s["ran"]:  # inside a transaction, or a kind that cannot be: not scored, but remembered if it worked
                first = st.words[0].text
                if s["unmeasured"]:
                    if first in ("begin", "start"):
                        kept = copy.deepcopy(db)
                    elif first in ("rollback", "abort") and kept and len(st.words) < 3:
                        db, kept = kept, None
                    else:
                        try:
                            db.apply(db.judge(st))
                        except Exception as e:
                            misses.append((f["file"], s["line"], s["sql"][:100], "crash", repr(e)))
                continue
            real, work, rewrote, _ = truth(s)
            kind = " ".join(w.text for w in st.words[:2])
            try:
                a, b = db.judge(st), simple(st, db)
            except Exception as e:  # a crash counts as a wrong answer
                a, b = Answer(work=f"crash {e!r}"), Answer()
            if st.words[0].text not in SKIP and (real or work or any(h.waits != "none" and h.table.kind != "v" for h in a.holds.values())):
                row = tally.setdefault(f["file"], Counter())
                row["statements"] += 1
                for who, x in (("lockpeek", a), ("simple", b)):
                    got = {n: h.waits for n, h in x.holds.items() if h.waits != "none" and h.table.kind != "v"}
                    ok = got == real, bool(x.work and got) == work, (x.work == "rewrites") == rewrote
                    for k, v in zip(("who waits", "long", "rewrite"), ok):
                        row[f"{who}: {k}"] += v
                    row[f"{who}: all right"] += all(ok[:2])
                    if who == "lockpeek":
                        if every is not None:
                            every.append((f["file"], s["line"], kind, all(ok[:2]), real, work, got, x.work, s["sql"]))
                        if not all(ok[:2]):
                            misses.append((f["file"], s["line"], " ".join(s["sql"].split())[:170], "real", real, work, "said", got, x.work))
                    if rewrote:
                        row[f"{who}: rewrites found"] += x.work == "rewrites"
                row["rewrites"] += rewrote
            try:
                db.apply(a)
            except Exception as e:
                misses.append((f["file"], s["line"], s["sql"][:100], "crash", repr(e)))
    for m in misses[:show]:
        print(*m)
    return {k: dict(v) for k, v in tally.items()}


if __name__ == "__main__":
    half = sys.argv[1]
    show = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    out = {str(v): score(ROOT / f"data/{half}{v}.json", v, show if v == 18 else 0) for v in (17, 18)}
    (ROOT / f"study/{half}.json").write_text(json.dumps(out, indent=1) + "\n")
    for v, files in out.items():
        total = sum((Counter(c) for c in files.values()), Counter())
        print(v, json.dumps(total))
