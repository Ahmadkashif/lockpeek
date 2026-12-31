import io
import json
import subprocess
import sys
from importlib.resources import files
from pathlib import Path

import pytest

from lockpeek.check import check
from lockpeek.cli import main
from lockpeek.judge import Database
from lockpeek.words import statements

DATA = files("lockpeek") / "data"
MEASURED = json.loads((Path(__file__).parent / "measured.json").read_text())
SHOP = "create table t(id int primary key, a varchar(10), b int, c text); create index ix on t(b); create table p(id int primary key);"


def one(sql, before=SHOP, **k):
    return check(sql, before, **k)[-1]


@pytest.mark.parametrize("version", ["17", "18"])
@pytest.mark.parametrize("name", ["shop", "types"])
def test_agrees_with_what_postgres_did(version, name):
    db, wrong, scored = Database(int(version), complete=True), [], 0
    for sql, waits, long, rewrote in MEASURED[version][name]:
        a = db.judge(statements(sql)[0])
        if waits is not None:
            got = {n: h.waits for n, h in a.holds.items() if h.waits != "none" and h.table.kind != "v"}
            scored += 1
            if got != waits or bool(a.work and got) != long:
                wrong.append((sql, long, a.work, got, waits))
        db.apply(a)
    if name == "shop":
        assert scored == 12 and not wrong
    else:  # the known misses: seven warnings too many, one materialized view dropped by CASCADE
        assert scored > 1800 and len(wrong) <= 9
        assert all(a_work and not long or "cascade" in sql for sql, long, a_work, *_ in wrong)


def test_same_words_other_answer():
    assert one("alter table t alter column a type varchar(20)").level == "moment"
    assert one("alter table t alter column a type varchar(5)").level == "stop"
    assert one("alter table t alter column b type bigint").work == "rewrites"
    assert one("alter table t add column x timestamptz default now()").level == "moment"
    assert one("alter table t add column x timestamptz default clock_timestamp()").level == "stop"


def test_versions_differ():
    sql = "alter table t add column x int generated always as (b*2)"
    assert one(sql, version=17).level == "stop" and one(sql, version=18).level == "moment"


def test_a_key_locks_both_tables_and_not_valid_makes_it_short():
    f = one("alter table t add constraint k foreign key (b) references p(id)")
    assert {t for t, *_ in f.locks} == {"t", "p"} and f.level == "writes" and "NOT VALID" in f.safer[0]
    assert one("alter table t add constraint k foreign key (b) references p(id) not valid").level == "moment"
    assert one("alter table t add constraint k foreign key (b) references p(id) not valid; alter table t validate constraint k").level == "fine"


def test_a_checked_column_is_not_read_again():
    plain = "alter table t alter column b set not null"
    assert one(plain).level == "stop"
    assert one("alter table t add constraint n check (b is not null) not valid; alter table t validate constraint n; " + plain).level == "moment"
    assert one("alter table t add constraint n check (b is not null) not valid; " + plain).level == "stop"


def test_new_tables_are_free_and_renames_are_followed():
    assert one("create table n(id int); create index on n(id)").level == "fine"
    assert one("alter table t rename to old; alter table old alter column a type varchar(20)").level == "moment"
    assert one("alter table t rename a to z; alter table t alter z type varchar(20)").level == "moment"


def test_unknown_table_is_said_aloud():
    f = one("alter table mystery alter column x type text", before="")
    assert f.level == "stop" and f.unsure


def test_transactions():
    sql = "begin; alter table t add column x int; create index concurrently i on t(a); create index j on t(b); commit; create index k on t(c);"
    got = check(sql, SHOP)
    assert [f.level for f in got] == ["moment", "stop", "stop", "writes"]
    assert "fails inside a transaction" in got[1].why[0] and "kept until the transaction ends" in got[2].why[-1]
    assert check("alter table t add column x int; create index j on t(b)", SHOP, together=True)[1].level == "stop"


def test_hard_text():
    sql = """-- a note; with a semicolon
/* one /* two */ ; */ alter table "Odd;Name" add column "drop table x;" text default 'it''s; fine';
create function f() returns int language plpgsql as $x$ begin alter table t drop column a; return 1; end $x$;
create function g() returns int language sql begin atomic select case when true then 1 end; select 2; end;
ALTER TABLE Only public.T ADD Column e'x int;"""
    sts = statements(sql)
    assert [s.line for s in sts] == [2, 3, 4, 5]
    f = check(sql)
    assert f[0].locks[0][0] == "Odd;Name" and f[0].level == "moment" and len(f) == 2 and f[1].locks[0][0] == "t"


@pytest.mark.parametrize("sql", ["", ";;;", "alter", "alter table", "create index", "alter table t alter", "drop table", "create table (", "alter table t add constraint", "'", "$$", "alter table t add foreign key", "reindex", "create trigger", "alter table t rename", "create table a partition of"])
def test_broken_text_does_not_crash(sql):
    check(sql, SHOP)


def test_what_is_not_followed_is_said():
    for sql in ("do $$ begin execute 'drop table t'; end $$", "alter type mood drop attribute a cascade", "alter table t rename"):
        assert one(sql).level == "unread"


def test_command(tmp_path, capsys, monkeypatch):
    old = tmp_path / "old"
    old.mkdir()
    (old / "1.up.sql").write_text(SHOP)
    (old / "1.down.sql").write_text("drop table t;")
    new = tmp_path / "new.sql"
    new.write_text("alter table t alter column b type bigint;")
    assert main(["check", str(new), "--after", str(old)]) == 0
    out = capsys.readouterr().out
    assert "EVERYONE WAITS" in out and "Not sure" not in out and "lock_timeout" in out
    assert main(["check", str(new), "--after", str(old), "--fail"]) == 1
    capsys.readouterr()
    monkeypatch.setattr("sys.stdin", io.StringIO("alter table t add column x int"))
    assert main(["check", "-", "--json", "--fail"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["level"] == "moment"
    assert main(["check", str(tmp_path / "none.sql")]) == 2


def test_demo(tmp_path):
    out = tmp_path / "i.html"
    r = subprocess.run([sys.executable, "-m", "lockpeek.cli", "demo", "--out", str(out)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "3 statements make everyone wait" in r.stdout
    assert "http" not in out.read_text() and "<script" not in out.read_text()
