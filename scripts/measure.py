"""Run SQL files in a throwaway Postgres and write down what each statement really locks, reads and rewrites.

Usage: measure.py IMAGE OUT.json NAME=FILE...
The container has no network. Every file gets its own empty database.
"""
import json
import re
import subprocess
import sys
import time

from lockpeek.words import statements

BOX = "lockpeek-measure"
MARK = "@@lp"
SEE = """select '{m} rel '||coalesce(json_agg(json_build_array(c.oid::int8,n.nspname,c.relname,c.relkind,pg_relation_filenode(c.oid)::int8,pg_stat_get_xact_numscans(c.oid),c.relispartition,(select i.indrelid::int8 from pg_catalog.pg_index i where i.indexrelid=c.oid))),'[]')::text from pg_catalog.pg_class c join pg_catalog.pg_namespace n on n.oid=c.relnamespace where c.relkind in ('r','p','i','I','m','S','v') and n.nspname !~ '^pg_|^information_schema';"""
LOCKS = """select '{m} lock '||coalesce(json_agg(json_build_array(relation::int8,mode)),'[]')::text from pg_catalog.pg_locks where pid=pg_catalog.pg_backend_pid() and locktype='relation' and granted;"""
OPEN = {"begin", "start"}
CLOSE = {"commit", "rollback", "end", "abort"}


def tidy(sql):
    """Drop psql commands and pasted COPY rows."""
    out, rows = [], False
    for line in sql.split("\n"):
        if rows:
            rows = line.strip() != "\\."
            out.append("")
        elif line.lstrip().startswith("\\"):
            out.append("")
        else:
            rows = bool(re.match(r"\s*copy\b.*\bfrom\s+stdin\b.*;\s*$", line, re.I))
            out.append("" if rows else re.sub(r"\\g\w*.*$", ";", line))
    return "\n".join(out)


def script(sts):
    out, inside = [], False
    for i, s in enumerate(sts):
        first = s.words[0].text
        ends = first in CLOSE and not any(w == "to" for w in s.words)
        alone = any(w == "concurrently" for w in s.words[:8]) or first in ("vacuum", "copy") or s.words[:2] == ["create", "database"] or s.words[:2] == ["alter", "system"]
        if first in OPEN or ends:
            inside = first in OPEN or any(w == "chain" for w in s.words)
            out += [s.text + ";", f"\\echo {MARK} {i} error :ERROR"]
        elif inside or alone:
            out += [s.text + ";", f"\\echo {MARK} {i} error :ERROR"]
        else:
            m = f"{MARK} {i}"
            out += ["begin;", SEE.format(m=m + " a"), s.text + "\n;", LOCKS.format(m=m), SEE.format(m=m + " b"), "commit;"]
    return "\n".join(out) + "\n"


def sh(*a, **k):
    return subprocess.run(a, capture_output=True, text=True, **k)


def start(image):
    r = sh("docker", "run", "-d", "--rm", "--network", "none", "--memory", "700m", "--cpus", "2", "--name", BOX, "-e", "POSTGRES_PASSWORD=x", image,
           "-c", "autovacuum=off", "-c", "fsync=off", "-c", "max_parallel_maintenance_workers=0", "-c", "statement_timeout=20s", "-c", "allow_in_place_tablespaces=on")
    if r.returncode:
        sys.exit(r.stderr)
    for _ in range(60):
        time.sleep(1)
        if sh("docker", "exec", BOX, "pg_isready", "-q", "-h", "127.0.0.1").returncode == 0:
            return
    sys.exit("Postgres did not start")


def psql(text, db="postgres"):
    return sh("docker", "exec", "-i", BOX, "psql", "-U", "postgres", "-qAtX", "-d", db, input=text)


def run(name, sql, db):
    sts = statements(sql)
    psql(f"create database {db}")
    got, fine = {}, set()
    for line in psql(script(sts), db).stdout.split("\n"):
        if m := re.match(rf"{MARK} (\d+) error false", line):
            fine.add(int(m[1]))
        m = re.match(rf"{MARK} (\d+) (?:(a|b) )?(rel|lock) (.*)", line)
        if m:
            got.setdefault(int(m[1]), {})[m[2] or "lock"] = json.loads(m[4])
    out = []
    for i, s in enumerate(sts):
        g = got.get(i, {})
        row = {"n": i, "line": s.line, "sql": s.text, "ran": len(g) == 3, "unmeasured": i in fine}
        if row["ran"]:
            before, after = {r[0]: r for r in g["a"] or []}, {r[0]: r for r in g["b"] or []}
            row["rels"] = []
            for oid in sorted({o for o, _ in g["lock"]} & set(before)):
                b, a = before[oid], after.get(oid)
                owner = before.get(b[7])
                row["rels"].append({"name": f"{b[1]}.{b[2]}", "kind": b[3], "of": f"{owner[1]}.{owner[2]}" if owner else None, "modes": sorted({m for o, m in g["lock"] if o == oid}),
                                    "rewritten": bool(a and a[4] != b[4]), "read": bool(a and a[5] > b[5]), "dropped": a is None})
        out.append(row)
    return {"file": name, "statements": out}


if __name__ == "__main__":
    image, dest, *files = sys.argv[1:]
    start(image)
    try:
        res = []
        for k, f in enumerate(files):
            name, path = f.split("=", 1)
            r = run(name, tidy(open(path, encoding="utf-8").read()), f"d{k}")
            print(name, len(r["statements"]), "statements,", sum(s["ran"] for s in r["statements"]), "measured")
            res.append(r)
        json.dump(res, open(dest, "w"), indent=0)
    finally:
        sh("docker", "stop", "-t", "2", BOX)
