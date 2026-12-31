"""Do the safer steps really let people work? Measured on Postgres 17 and 18. Writes study/advice.json."""
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from measure import BOX, psql, run, sh, start  # noqa: E402

BASE = "create table p(id int primary key); insert into p select generate_series(1,1000); create table t(id int not null, b int, c text); insert into t select g,g,'x' from generate_series(1,1000) g; create index tb on t(b); create table big(a int not null) partition by range(a); create table big1 partition of big for values from (0) to (9); create table big2(a int not null); create view v as select 1;"
STEPS = {
    "check": "alter table t add constraint k check(b>0) not valid; alter table t validate constraint k;",
    "foreign key": "alter table t add constraint f foreign key(b) references p(id) not valid; alter table t validate constraint f;",
    "not null, by check": "alter table t add constraint n check(b is not null) not valid; alter table t validate constraint n; alter table t alter column b set not null;",
    "not null, 18 only": "alter table t add constraint n not null b not valid; alter table t validate constraint n;",
    "unique": "create unique index u on t(id); alter table t add constraint u unique using index u;",
    "primary key": "create unique index u on t(id); alter table t add constraint u primary key using index u;",
    "default for every row": "alter table t add column k uuid; alter table t alter column k set default gen_random_uuid();",
    "attach a partition": "alter table big attach partition big2 for values from (10) to (20);",
    "attach a partition with a matching check": "alter table big2 add check(a>=10 and a<20); alter table big attach partition big2 for values from (10) to (20);",
}
ALONE = {"create index": "create index concurrently x on t(c)", "drop index": "drop index concurrently tb", "reindex": "reindex table concurrently t", "detach": "alter table big detach partition big1 concurrently"}

out = {}
for version, image in ((17, "postgres:17-alpine"), (18, "postgres:18")):
    start(image)
    try:
        res = out[version] = {}
        for i, (name, sql) in enumerate(STEPS.items()):
            if "18 only" in name and version < 18:
                continue
            db = f"a{i}"
            rows = run(name, BASE + sql, db)["statements"][len(BASE.split(";")) - 1:]
            res[name] = [{"sql": s["sql"], "ran": s["ran"], "locks": {r["name"].split(".")[1]: r["modes"] for r in s.get("rels", []) if r["kind"] in "rp"}, "work": any(r["read"] or r["rewritten"] for r in s.get("rels", []) if r["kind"] == "r")} for s in rows]
        for name, sql in ALONE.items():  # someone holds the table open, so the command stops half way and its locks can be seen
            t = "big" if "big" in sql else "t"
            psql(f"drop database if exists c with (force)")
            psql("create database c")
            psql(BASE, "c")
            a = threading.Thread(target=psql, args=(f"begin; select * from {t} limit 1; select pg_sleep(4); commit;", "c"))
            b = threading.Thread(target=psql, args=(sql + ";", "c"))
            a.start(); time.sleep(1); b.start(); time.sleep(1.5)
            see = psql(f"select distinct mode||case when granted then '' else ' (waiting)' end from pg_locks l join pg_stat_activity s using(pid) where relation='{t}'::regclass and s.query not like '%pg_sleep%' and pid<>pg_backend_pid()", "c").stdout.split("\n")
            a.join(); b.join()
            res[name + " concurrently"] = [{"sql": sql, "locks": {t: [m for m in see if m]}}]
    finally:
        sh("docker", "stop", "-t", "2", BOX)
Path(__file__).parent.parent.joinpath("study/advice.json").write_text(json.dumps(out, indent=1) + "\n")
for v, r in out.items():
    for n, steps in r.items():
        print(v, n, [(s.get("ran"), s["locks"], s.get("work")) for s in steps])
