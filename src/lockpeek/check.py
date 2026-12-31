"""Go through a migration and say who has to wait at each statement."""
from dataclasses import dataclass, field

from .judge import NAMES, Database
from .words import statements

LEVELS = {"stop": "EVERYONE WAITS", "writes": "WRITES WAIT", "moment": "SHORT LOCK", "unread": "NOT CHECKED", "fine": "FINE"}


@dataclass
class Finding:
    line: int
    sql: str
    level: str  # a key of LEVELS
    locks: list  # (table, mode, who waits)
    work: str  # "", reads, rewrites
    why: list = field(default_factory=list)
    safer: list = field(default_factory=list)
    unsure: list = field(default_factory=list)


def check(sql, before="", version=18, together=False):
    """sql: the migration. before: SQL that made the tables. together: the whole file runs in one transaction."""
    db = Database(version, complete=bool(before))
    for st in statements(before):
        try:
            db.apply(db.judge(st))
        except (IndexError, AttributeError):
            continue  # not a statement that Postgres would take
    db.path, db.fresh = "public", True
    out, inside, held = [], together, {}
    for st in statements(sql):
        first = st.words[0].text
        words = {w.text for w in st.words if w.kind == "word"}
        if first in ("do", "call") or first in ("alter", "drop") and "cascade" in words and words & {"type", "domain"}:
            out.append(Finding(st.line, st.text, "unread", [], "", ["it runs code that lockpeek does not follow" if first in ("do", "call") else "CASCADE can change tables that lockpeek does not look for"]))
            continue
        try:
            a = db.judge(st)
            db.apply(a)
        except (IndexError, AttributeError):
            out.append(Finding(st.line, st.text, "unread", [], "", ["the statement looks cut short"]))
            continue
        if first in ("begin", "start"):
            inside = True
            continue
        if first in ("commit", "end", "rollback", "abort"):
            inside, held = together, {}
            continue
        holds = [h for h in a.holds.values() if not h.table.fresh]
        waits = max((h.waits for h in holds), key=["none", "writes", "all"].index, default="none")
        level = "fine" if waits == "none" else "moment" if not a.work else "stop" if waits == "all" else "writes"
        why, safer = list(a.why), list(a.safer) if level != "fine" else []
        if not holds and a.holds:
            why = ["only touches tables made in this file, so nobody is using them yet"]
        if inside and a.alone:
            why.insert(0, "this fails inside a transaction")
            level = "stop"
        if inside and a.work and held:
            t, (line, w) = max(held.items(), key=lambda kv: kv[1][1] == "all")
            if (w == "all" or waits != "all") and level != "stop":
                level = "stop" if w == "all" else "writes"
                why.append(f"the lock on {t} from line {line} is kept until the transaction ends, so {'everyone' if w == 'all' else 'every write'} waits for this work too")
                safer.append("Commit before this statement.")
        if inside:
            for h in holds:
                if h.waits != "none" and (h.table.name not in held or h.waits == "all"):
                    held[h.table.name] = (st.line, h.waits)
        if holds or a.holds or level != "fine":
            unsure = a.unsure if level != "fine" else []
            out.append(Finding(st.line, st.text, level, [(h.table.name, NAMES[h.mode], h.waits) for h in holds], a.work, why, safer, unsure))
    return out
