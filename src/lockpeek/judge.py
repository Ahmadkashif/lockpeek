"""What a statement locks, and whether it reads or rewrites a table while it holds the lock.

Every rule here was checked against what Postgres 17 and 18 did (see scripts/measure.py).
The database is followed statement by statement, because the answer often depends on what is already there.
"""
import json
from dataclasses import dataclass, field, replace
from importlib.resources import files

BUILT = {k: set(v) for k, v in json.loads((files("lockpeek") / "data/builtins.json").read_text()).items()}
NAMES = {1: "ACCESS SHARE", 2: "ROW SHARE", 3: "ROW EXCLUSIVE", 4: "SHARE UPDATE EXCLUSIVE", 5: "SHARE", 6: "SHARE ROW EXCLUSIVE", 7: "EXCLUSIVE", 8: "ACCESS EXCLUSIVE"}
SHARED, CHANGES, SOFT, SHARE, SRE, EXCL, FULL = 1, 3, 4, 5, 6, 7, 8
ALIAS = {"int": "integer", "int4": "integer", "int8": "bigint", "int2": "smallint", "varchar": "character varying", "char": "character", "bpchar": "character", "decimal": "numeric", "bool": "boolean", "float": "double precision",
         "float8": "double precision", "float4": "real", "timestamptz": "timestamp with time zone", "timestamp": "timestamp without time zone", "timetz": "time with time zone", "time": "time without time zone", "varbit": "bit varying"}
SERIAL = {"serial": "integer", "bigserial": "bigint", "smallserial": "smallint", "serial4": "integer", "serial8": "bigint", "serial2": "smallint"}
AFTER_TYPE = {"collate", "constraint", "not", "null", "default", "check", "unique", "primary", "references", "generated", "using", "storage", "compression", "deferrable", "initially", "options", "no", "enforced"}


@dataclass
class Column:
    type: tuple = ("", ())
    filled: bool = False  # NOT NULL


@dataclass
class Rule:  # a constraint
    kind: str  # check, foreign, unique, primary, notnull, exclude
    cols: tuple = ()
    proven: bool = True
    ref: object = None
    text: tuple = ()
    inherits: bool = True
    enforced: bool = True


@dataclass(eq=False)
class Table:
    name: str
    kind: str = "r"  # r table, p split into partitions, m materialized view, v view
    known: bool = True
    fresh: bool = False  # made in the text being checked
    cols: dict = field(default_factory=dict)
    rules: dict = field(default_factory=dict)
    indexes: dict = field(default_factory=dict)  # name -> columns
    parents: list = field(default_factory=list)
    parts: list = field(default_factory=list)
    partition: bool = False
    temp: bool = False  # seen by one session only
    default: bool = False  # the partition that takes all other rows


@dataclass
class Hold:
    table: Table
    mode: int
    waits: str  # all, writes, none


@dataclass
class Answer:
    holds: dict = field(default_factory=dict)  # table name -> Hold
    work: str = ""  # "", reads, rewrites
    unsure: list = field(default_factory=list)  # what could not be known from the text
    why: list = field(default_factory=list)
    safer: list = field(default_factory=list)
    alone: bool = False  # cannot run inside a transaction
    after: list = field(default_factory=list)  # changes to the known database

    def hold(self, t, mode, waits=None):
        if t is None or t.temp:
            return
        waits = waits or ("all" if mode == FULL else "writes" if mode >= SHARE else "none")
        old = self.holds.get(t.name)
        if old:
            mode, waits = max(mode, old.mode), max(waits, old.waits, key=["none", "writes", "all"].index)
        self.holds[t.name] = Hold(t, mode, waits)

    def does(self, work, why=None):
        if work == "rewrites" or not self.work:
            self.work = work
        if why and why not in self.why:
            self.why.append(why)

    def better(self, *steps):
        for s in steps:
            if s not in self.safer:
                self.safer.append(s)


class Read:
    """Walk over the words of one statement."""

    def __init__(self, words):
        self.w, self.i = words, 0

    def __bool__(self):
        return self.i < len(self.w)

    def peek(self, n=0):
        return self.w[self.i + n].text if self.i + n < len(self.w) and self.w[self.i + n].kind != "text" else ""

    def got(self, *words):
        """Step over these words if they come next."""
        if all(self.i + k < len(self.w) and self.w[self.i + k] == x for k, x in enumerate(words)):
            self.i += len(words)
            return True
        return False

    def any(self, *words):
        return next((w for w in words if self.got(*w.split())), None)

    def name(self):
        """A name, perhaps with a schema in front."""
        out = []
        while self and self.w[self.i].kind in ("word", "name"):
            out.append(self.w[self.i].text)
            self.i += 1
            if not self.got("."):
                break
        return tuple(out)

    def brackets(self):
        """The words inside a pair of brackets, or None."""
        if not self.got("("):
            return None
        start, deep = self.i, 1
        while self and deep:
            deep += (self.w[self.i] == "(") - (self.w[self.i] == ")")
            self.i += 1
        return self.w[start:self.i - 1]

    def rest(self):
        out, self.i = self.w[self.i:], len(self.w)
        return out


def commas(words):
    """Split at commas that are not inside brackets."""
    out, cur, deep = [], [], 0
    for w in words or []:
        if w == "," and not deep:
            out.append(cur)
            cur = []
            continue
        deep += (w == "(") + (w == "[") - (w == ")") - (w == "]")
        cur.append(w)
    return [c for c in out + [cur] if c]


def texts(words):
    return tuple(w.text for w in words)


def find(words, *seq):
    return next((i for i in range(len(words)) if all(i + k < len(words) and words[i + k] == s for k, s in enumerate(seq))), -1)


def type_of(r):
    """Read a type: (full name, sizes)."""
    out, size = [], ()
    while r and r.w[r.i].kind in ("word", "name") and not (r.w[r.i].kind == "word" and r.peek() in AFTER_TYPE and out):
        out.append(r.peek())
        r.i += 1
        if r.got("."):
            out.pop() if out[-1] in ("pg_catalog", "public") else out.append(".")
        elif r.peek() == "(":
            size = texts(w for w in r.brackets() if w != ",")
    n = " ".join(out).replace(" . ", ".")
    if n == "character varying" or n.startswith(("timestamp with", "time with")):
        pass
    elif n in ("bit varying", "double precision"):
        pass
    else:
        n = ALIAS.get(n, n)
    many = ""
    while r.peek() == "[" or r.peek() == "array":
        many = "[]"
        while r and r.peek() != "]" and r.peek() not in AFTER_TYPE:
            r.i += 1
        r.got("]")
    if n in ("character", "bit") and not size:
        size = ("1",)
    if n == "numeric" and len(size) == 1:
        size += ("0",)
    return n + many, size


def keeps_storage(old, new):
    """True if changing the type leaves the stored rows as they are."""
    (a, m), (b, n) = old, new
    if a == b:
        if m == n or not n and a not in ("interval",):
            return True
        if not m or a in ("character", "bit"):
            return a in ("character varying", "bit varying", "numeric") and False
        if a == "numeric":
            return m[1] == n[1] and int(n[0]) >= int(m[0])
        return all(x.isdigit() for x in m + n) and int(n[0]) >= int(m[0])
    if f"{a}>{b}" in BUILT["same"]:
        return not n or bool(b == "character varying" and a == "character varying")
    return a.endswith("[]") and b.endswith("[]") and keeps_storage((a[:-2], m), (b[:-2], n))


class Database:
    def __init__(self, version=18, complete=False):
        self.complete = complete  # True if every table is known, so IF EXISTS on another one does nothing
        self.version, self.tables, self.owner, self.domains, self.functions = version, {}, {}, {}, {}
        self.path, self.fresh = "public", False

    # names

    def key(self, name):
        if not name:
            return ""
        schema = name[-2] if len(name) > 1 else self.path
        return name[-1] if schema == "public" else f"{schema}.{name[-1]}"

    def table(self, name):
        k = self.key(name)
        if k and k not in self.tables:
            self.tables[k] = Table(k, known=False)
        return self.tables.get(k)

    def by_index(self, name):
        return self.tables.get(self.owner.get(self.key(name)))

    def below(self, t):
        out = []
        for c in t.parts:
            for x in [c, *self.below(c)]:
                if x not in out:
                    out.append(x)
        return out

    def top(self, t):
        while t.partition and t.parents:
            t = t.parents[0]
        return t

    def pointing(self, t):
        """Tables with a foreign key to this one."""
        out = [o for o in self.tables.values() if o is not t and any(c.kind == "foreign" and c.ref is t for c in o.rules.values())]
        return [o for o in out if not (o.partition and o.parents and o.parents[0] in out)]

    def all_of(self, t):
        return [t, *self.below(t)] if t else []

    # defaults

    def changing(self, words):
        """Does this expression give another value for every row? True, False, or None if a function is not known."""
        out = False
        for i, w in enumerate(words):
            if i + 1 < len(words) and words[i + 1] == "(" and w.kind in ("word", "name"):
                n = w.text
                if n in self.functions:
                    v = self.functions[n]
                elif n in BUILT["changing"]:
                    v = True
                elif n in BUILT["steady"] or n in ALIAS or n in ("coalesce", "nullif", "greatest", "least", "array", "row", "cast", "interval", "numeric", "in", "and", "or", "not"):
                    v = False
                else:
                    v = None
                out = out or v if v is not None else (out or None)
        return out

    # statements

    def judge(self, st):
        a, r = Answer(), Read(st.words if hasattr(st, "words") else st.w)
        first = r.peek()
        r.i += 1
        f = getattr(self, "on_" + first, None)
        if f:
            f(a, r)
        return a

    def apply(self, answer):
        for f in answer.after:
            f()

    def on_set(self, a, r):
        r.any("local", "session")
        if r.got("search_path") and r.any("to", "="):
            name = r.w[r.i].text.strip("'") if r else "public"
            a.after.append(lambda: setattr(self, "path", "public" if name in ("default", "$user") else name))

    def on_reset(self, a, r):
        if r.peek() in ("search_path", "all"):
            a.after.append(lambda: setattr(self, "path", "public"))

    def on_insert(self, a, r):
        r.got("into")
        a.hold(self.table(r.name()), CHANGES)

    def on_update(self, a, r):
        r.got("only")
        a.hold(self.table(r.name()), CHANGES)

    def on_delete(self, a, r):
        r.got("from")
        r.got("only")
        a.hold(self.table(r.name()), CHANGES)

    def on_lock(self, a, r):
        r.got("table")
        r.got("only")
        n, mode = r.name(), FULL
        text = " ".join(texts(r.rest()))
        for k, v in NAMES.items():
            if f"in {v.lower()} mode" in text:
                mode = k
        a.hold(self.table(n), mode)

    def on_truncate(self, a, r):
        r.got("table")
        for part in commas(r.rest()):
            p = Read(part)
            only = p.got("only")
            t = self.table(p.name())
            for x in [t] + ([] if only else self.below(t)):
                a.hold(x, FULL)
            if any(w == "cascade" for w in p.rest()):
                todo = [t, *self.below(t)]
                while todo:
                    for o in self.pointing(todo.pop()):
                        if o.name not in a.holds:
                            a.hold(o, FULL)
                            todo.append(o)
        a.why.append("the table is emptied at once")

    def on_analyze(self, a, r):
        self.on_vacuum(a, r, True)

    def on_vacuum(self, a, r, only_analyze=False):
        opts = [w.text for w in r.brackets() or []]
        while r.peek() in ("full", "freeze", "verbose", "analyze"):
            opts.append(r.peek())
            r.i += 1
        a.alone = not only_analyze
        full = "full" in opts
        for part in commas(r.rest()):
            t = self.table(Read(part).name())
            a.hold(t, FULL if full else SOFT)
            for c in self.below(t):
                a.hold(c, FULL if full else SOFT)
        a.does("rewrites" if full else "reads", "VACUUM FULL writes a new copy of the table" if full else None)
        if full:
            a.better("Plain VACUUM lets everyone work. To give space back to the disk without a long lock, use a tool such as pg_repack.")

    def on_cluster(self, a, r):
        r.got("verbose")
        n = r.name()
        if r.got("on"):
            n = r.name()
        a.hold(self.table(n), FULL)
        a.does("rewrites", "CLUSTER writes a new copy of the table")

    def on_reindex(self, a, r):
        opts = r.brackets() or []
        kind = r.any("index", "table", "schema", "database", "system")
        soft = r.got("concurrently") or any(w == "concurrently" for w in opts)
        n = r.name()
        if kind not in ("index", "table"):
            a.unsure.append("which tables are in it")
            return
        t = self.by_index(n) if kind == "index" else self.table(n)
        if t is None:
            a.unsure.append("which table the index belongs to")
            return
        for x in ([t] if t.kind != "p" else []) + self.below(t):
            a.hold(x, SOFT if soft else SHARE, None if soft or not (x.indexes or not x.known) else "all")
        a.alone = soft
        a.does("reads", None if soft else "the index is built again, and queries on the table wait because they cannot open it")
        if not soft:
            a.better("REINDEX ... CONCURRENTLY builds a new index next to the old one. It cannot run inside a transaction.")

    def on_refresh(self, a, r):
        r.got("materialized", "view")
        soft = r.got("concurrently")
        t = self.table(r.name())
        a.hold(t, EXCL if soft else FULL)
        if not any(w == "no" for w in r.rest()):
            a.does("rewrites", None if soft else "readers of the view wait until the query is finished")
        if not soft:
            a.better("REFRESH MATERIALIZED VIEW CONCURRENTLY lets people read the old rows meanwhile. The view needs a unique index.")

    def on_comment(self, a, r):
        r.got("on")
        kind = r.any("table", "column", "index", "constraint", "trigger", "materialized view", "view")
        if kind in ("table", "materialized view", "view"):
            a.hold(self.table(r.name()), SOFT)
        elif kind == "column":
            a.hold(self.table(r.name()[:-1]), SOFT)
        elif kind in ("constraint", "trigger"):
            r.name()
            if r.got("on") and r.peek() != "domain":
                a.hold(self.table(r.name()), SHARED if kind == "constraint" else SHARED)

    # create

    def on_create(self, a, r):
        again = r.got("or", "replace")
        r.any("global", "local")
        temp = bool(r.any("temporary", "temp"))
        r.got("unlogged")
        what = r.any("table", "unique index", "index", "constraint trigger", "trigger", "policy", "rule", "materialized view", "recursive view", "view", "domain", "function", "statistics", "procedure", "schema")
        if what == "schema":
            r.got("if", "not", "exists")
            old, self.path = self.path, (r.name() or ("",))[-1]
            deep, cuts = 0, []
            for i in range(r.i, len(r.w)):
                deep += (r.w[i] == "(") - (r.w[i] == ")")
                if not deep and r.w[i] == "create":
                    cuts.append(i)
            for i, j in zip(cuts, cuts[1:] + [len(r.w)]):
                b = self.judge(Read(r.w[i:j]))
                self.apply(b)
            self.path = old
        elif what == "table":
            self.new_table(a, r, temp)
        elif what in ("index", "unique index"):
            self.new_index(a, r, what != "index")
        elif what in ("trigger", "constraint trigger"):
            r.name()
            i = find(r.w, "on")
            while i >= 0 and r.w[i - 1] == "or":
                i = -1
            r.i = i + 1
            t = self.table(r.name())
            for x in [t] + (self.below(t) if t and t.kind == "p" and find(r.w, "each", "row") > 0 else []):
                a.hold(x, SRE)
            j = find(r.w, "from")
            if what != "trigger" and j > 0 and j < (find(r.w, "for") if find(r.w, "for") > 0 else 10**6):
                r.i = j + 1
                a.hold(self.table(r.name()), SHARED)
        elif what == "policy":
            r.name()
            r.got("on")
            a.hold(self.table(r.name()), FULL)
        elif what == "rule":
            i = find(r.w, "to")
            if i > 0:
                r.i = i + 1
                a.hold(self.table(r.name()), FULL)
        elif what in ("view", "recursive view", "materialized view"):
            if what == "materialized view":
                r.got("if", "not", "exists")
            n = r.name()
            k = self.key(n)
            if again and k in self.tables:
                a.hold(self.tables[k], FULL)
            t = Table(k, "m" if what == "materialized view" else "v", fresh=self.fresh)
            a.after.append(lambda: self.tables.__setitem__(k, t) if not temp else None)
        elif what == "domain":
            n = r.name()
            r.got("as")
            base = type_of(r)
            strict = any(w == "check" or w == "not" for w in r.rest())
            a.after.append(lambda: self.domains.__setitem__(n[-1], (base, strict)))
        elif what == "function":
            n = r.name()
            words = texts(w for w in r.rest() if w.kind == "word")
            v = not ("immutable" in words or "stable" in words)
            a.after.append(lambda: self.functions.__setitem__(n[-1], v))
        elif what == "statistics":
            i = find(r.w, "from")
            if i > 0:
                r.i = i + 1
                a.hold(self.table(r.name()), SOFT)

    def new_index(self, a, r, unique):
        soft = r.got("concurrently")
        maybe = r.got("if", "not", "exists")
        n = () if r.peek() == "on" else r.name()
        r.got("on")
        only = r.got("only")
        t = self.table(r.name())
        if r.got("using"):
            r.i += 1
        cols = tuple(c[0].text for c in commas(r.brackets()))
        k = self.key(n) if n else f"{t.name}_{'_'.join(cols)}_idx"
        if len(n) == 1 and "." in t.name:
            k = f"{t.name.rsplit('.', 1)[0]}.{n[0]}"
        if maybe and k in self.owner:
            a.hold(t, SOFT if soft else SHARE)
            return
        every = [t] + ([] if only else self.below(t))
        for x in every:
            a.hold(x, SOFT if soft else SHARE)
        a.alone = soft
        if any(x.kind != "p" and not (x is not t and cols and cols in x.indexes.values()) for x in every):
            a.does("reads", None if soft else "building the index reads the whole table, and nobody can write to it meanwhile")
        if soft:
            a.better("If this fails half way it leaves an invalid index behind. Drop that index and run it again.")
        elif t.kind == "p":
            a.better("Create the index with ON ONLY on the parent, build one on each partition with CONCURRENTLY, then attach them.")
        else:
            a.better(f"CREATE {'UNIQUE ' if unique else ''}INDEX CONCURRENTLY lets people write meanwhile. It takes longer and cannot run inside a transaction.")

        def after():
            for x in every:
                kx = k if x is t else f"{x.name}_{'_'.join(cols)}_idx"
                x.indexes[kx] = cols
                self.owner[kx] = x.name
        a.after.append(after)

    def new_table(self, a, r, temp):
        maybe = r.got("if", "not", "exists")
        n = r.name()
        k = self.key(n)
        if maybe and k in self.tables and self.tables[k].known:
            return
        t = Table(k, fresh=self.fresh, temp=temp)
        body = None
        if r.got("partition", "of"):
            p = self.table(r.name())
            t.parents, t.partition = [p], True
            t.cols = {c: Column(v.type, v.filled) for c, v in p.cols.items()}
            t.rules = {c: replace(v) for c, v in p.rules.items()}
            t.indexes = {f"{k}_{c}": v for c, v in p.indexes.items()}
            a.hold(p, FULL)
            a.why.append("adding a partition this way locks the whole parent table")
            a.better("Create it as an ordinary table first, then ALTER TABLE ... ATTACH PARTITION, which lets people read and write the parent.")
            for c in p.rules.values():
                if c.kind == "foreign":
                    for x in self.all_of(c.ref):
                        a.hold(x, SRE)
            for x in p.parts:
                if x.default:
                    a.hold(x, FULL)
                    for y in self.below(x):
                        a.hold(y, FULL)
                    a.does("reads", "the default partition is read to see if any of its rows belong in the new one")
            up = p
            while up:
                for o in self.pointing(up):
                    a.hold(o, SRE)
                    if up is not p:
                        for x in self.all_of(self.top(p)):
                            a.hold(x, SRE)
                up = up.parents[0] if up.partition and up.parents else None
            r.brackets()
            t.default = r.got("default")
            a.after.append(lambda: p.parts.append(t))
        else:
            body = r.brackets()
        for part in commas(body):
            q = Read(part)
            if q.got("like"):
                src = self.table(q.name())
                a.hold(src, SHARED)
                t.cols |= {c: Column(v.type, v.filled) for c, v in src.cols.items()}
                if find(part, "including", "all") > 0 or find(part, "including", "constraints") > 0:
                    t.rules |= {c: Rule(v.kind, v.cols, True, None, v.text) for c, v in src.rules.items() if v.kind == "check"}
            elif q.peek() in ("constraint", "check", "unique", "primary", "foreign", "exclude"):
                self.add_rule(a, t, q, new=True)
            else:
                self.add_column(a, t, q, new=True)
        if r.got("inherits"):
            for part in commas(r.brackets()):
                p = self.table(Read(part).name())
                a.hold(p, SOFT)
                t.parents.append(p)
                for c, v in p.cols.items():
                    t.cols.setdefault(c, Column(v.type, v.filled))
                t.rules |= {c: replace(v) for c, v in p.rules.items() if v.kind == "check"}
                a.after.append(lambda p=p: p.parts.append(t))
        if r.got("partition", "by") or find(r.w, "partition", "by") > 0:
            t.kind = "p"
        if a.holds.pop(k, None):
            pass  # a key that points at the table itself

        def after():
            self.tables[k] = t
            for i in t.indexes:
                self.owner[i] = k
        a.after.append(after)

    # columns and constraints

    def add_column(self, a, t, q, new=False):
        name = (q.name() or ("",))[-1]
        c = Column(type_of(q))
        base = SERIAL.get(c.type[0])
        words = q.rest()
        gen = find(words, "generated")
        steady = True
        if base:
            c = Column((base, ()), True)
        c.filled = c.filled or find(words, "not", "null") >= 0 or find(words, "primary", "key") >= 0 or find(words, "as", "identity") >= 0
        if not new:
            who = f"{name}: "
            dom = self.domains.get(c.type[0].split(".")[-1])
            d = find(words, "default")
            if base or find(words, "as", "identity") >= 0:
                a.does("rewrites", who + "every row gets its own number")
                a.better("Add the column without numbers, fill it in small batches, then add the sequence as its default.")
                steady = False
            elif gen >= 0 and (find(words, "stored") > 0 or self.version < 18):
                a.does("rewrites", who + "the value is worked out and stored for every row")
                a.better("Add an ordinary column, fill it in small batches, and keep it up to date with a trigger." + (" A VIRTUAL generated column is not stored and needs no rewrite." if self.version >= 18 else ""))
                steady = False
            elif d >= 0 and words[d + 1:d + 2] != ["null"]:
                v = self.changing(words[d + 1:])
                if v is None:
                    a.unsure.append("whether the function in the default gives the same value for every row")
                if v or v is None:
                    a.does("rewrites", who + "the default can differ for every row, so each row is written")
                    a.better("Add the column without a default, set the default in a second statement, then fill old rows in small batches.")
                    steady = False
            if dom and dom[1] and not a.work:
                a.does("rewrites", who + "the type has a check, so every row is written")
            if steady and d < 0 and c.filled and not dom and gen < 0:
                a.why.append(who + "NOT NULL without a default fails if the table has any rows")
                a.does("reads")
        for key in ("unique", "primary", "check", "references"):
            i = find(words, key)
            if i < 0:
                continue
            named = i > 1 and words[i - 2] == "constraint"
            q2 = Read(words[i - 2 if named else i:])
            self.add_rule(a, t, q2, new, col=name, fill=not new and find(words, "default") < 0 and steady)
        if new:
            t.cols[name] = c
        else:
            a.after.append(lambda: [x.cols.__setitem__(name, Column(c.type, c.filled)) for x in [t, *self.below(t)]])

    def add_rule(self, a, t, q, new=False, col=None, fill=False):
        """A constraint, on its own or behind a column. fill: the column is new and empty."""
        name = q.name()[-1] if q.got("constraint") else None
        kind = q.any("check", "unique", "primary key", "foreign key", "references", "exclude", "not null")
        text = q.w[q.i:]
        proven = find(text, "not", "valid") < 0 and find(text, "not", "enforced") < 0
        every = [t] + [x for x in self.below(t)]
        ref, cols, using, cond = None, (col,) if col else (), False, ()
        if kind == "check":
            cond = texts(q.brackets() or [])
            cols = tuple(c for c in t.cols if c in cond)
            if not new:
                a.hold(t, FULL)
                for x in every:
                    a.hold(x, FULL)
                if proven:
                    a.does("reads", "every row is checked while everyone waits")
                    a.better("Add the check with NOT VALID, then run ALTER TABLE ... VALIDATE CONSTRAINT in a second transaction. People can read and write during the second step.")
        elif kind in ("unique", "primary key", "exclude"):
            using = q.got("using", "index")
            if using:
                old = q.name()[-1]
                cols = t.indexes.get(old) or t.indexes.get(self.key((old,))) or ()
            elif kind == "exclude":
                if q.got("using"):
                    q.i += 1
                cols = tuple(c[0].text for c in commas(q.brackets()))
            elif not col:
                q.any("nulls not distinct", "nulls distinct")
                cols = tuple(c[0].text for c in commas(q.brackets()))
            if not new:
                for x in every:
                    a.hold(x, FULL)
                if all(x.kind == "p" for x in every):
                    pass
                elif not using:
                    a.does("reads", "building the index reads the whole table while everyone waits")
                    a.better("Run CREATE UNIQUE INDEX CONCURRENTLY first, then ADD CONSTRAINT ... USING INDEX, which is quick." if kind != "exclude" else "There is no gentle way to add an EXCLUDE rule. Plan a quiet moment.")
                elif kind == "primary key" and not all(t.cols.get(c, Column()).filled for c in cols):
                    a.does("reads", "the columns can still be empty, so every row is checked while everyone waits")
                    a.better("Set the columns to NOT NULL first, in the gentle way.")
                    if not t.known:
                        a.unsure.append("whether the key columns are already NOT NULL")
        elif kind in ("foreign key", "references"):
            if kind == "foreign key":
                cols = tuple(c[0].text for c in commas(q.brackets()))
                q.got("references")
            rn = q.name()
            ref = t if new and self.key(rn) == t.name else self.table(rn)
            if new:
                a.hold(ref, SRE)
                if ref is not t:
                    a.why.append(f"the new key locks {ref.name} against writes for a moment")
                    for x in self.below(ref):
                        a.hold(x, SRE)
            else:
                for x in every + [ref, *self.below(ref)]:
                    a.hold(x, SRE)
                if proven and not fill:
                    a.does("reads", f"every row is looked up in {ref.name}, and nobody can write to either table meanwhile")
                    a.better("Add the key with NOT VALID, then run ALTER TABLE ... VALIDATE CONSTRAINT in a second transaction. People can read and write during the second step.")
        elif kind == "not null":
            cols = q.name()[-1:]
            for x in every:
                a.hold(x, FULL)
            if proven:
                self.fill_check(a, t, cols[0], every)
        end = {"check": "check", "unique": "key", "primary key": "pkey", "foreign key": "fkey", "references": "fkey", "exclude": "excl", "not null": "not_null"}.get(kind)
        if end is None:
            return
        base = t.name.split(".")[-1]
        auto = name or "_".join([base, *([] if end == "pkey" else cols[:1] if kind == "check" else cols), end])
        rule = Rule({"primary key": "primary", "foreign key": "foreign", "references": "foreign", "not null": "notnull"}.get(kind, kind), cols, proven, ref, cond, find(text, "no", "inherit") < 0, find(text, "not", "enforced") < 0)

        def after(tables=every):
            for x in tables:
                if x is not t and not rule.inherits:
                    continue
                n = auto
                while n in x.rules:
                    n += "1"
                x.rules[n] = rule if x is t else replace(rule)
                if rule.kind in ("primary", "unique", "exclude"):
                    x.indexes[n] = cols
                    self.owner[n if "." not in x.name else f"{x.name.rsplit('.', 1)[0]}.{n}"] = x.name
                if rule.kind in ("primary", "notnull"):
                    for c in cols:
                        x.cols.setdefault(c, Column()).filled = True
        after([t]) if new else a.after.append(after)

    def fill_check(self, a, t, col, every):
        """SET NOT NULL reads the table unless something already proves the column is never empty."""
        for x in every:
            if x.kind == "p":
                continue
            loose = any(c.kind == "notnull" and c.cols == (col,) and not c.proven for c in x.rules.values())
            if x.cols.get(col, Column()).filled and not loose:
                continue
            if any(c.kind == "check" and c.proven and c.text in ((col, "is", "not", "null"), ("(", col, "is", "not", "null", ")")) for c in x.rules.values()):
                continue
            a.does("reads", f"every row is checked for an empty {col} while everyone waits")
            if self.version >= 18:
                a.better(f"ADD CONSTRAINT ... NOT NULL {col} NOT VALID, then VALIDATE CONSTRAINT in a second transaction.")
            else:
                a.better(f"Add CHECK ({col} IS NOT NULL) NOT VALID, validate it in a second transaction, then SET NOT NULL, which then skips the reading.")
            if not x.known:
                a.unsure.append(f"whether a check already proves that {col} is never empty")

    # drop

    def on_drop(self, a, r):
        what = r.any("table", "index", "materialized view", "view", "trigger", "policy", "rule", "schema", "statistics", "domain", "function", "type", "sequence", "owned")
        soft = r.got("concurrently")
        gentle = r.got("if", "exists")
        if what in ("table", "view", "materialized view"):
            for part in commas(r.rest()):
                self.drop_table(a, self.key(Read(part).name()), gentle, what)
        elif what == "index":
            for part in commas(r.rest()):
                n = Read(part).name()
                t = self.by_index(n)
                if not t:
                    if not gentle:
                        a.unsure.append(f"which table the index {n[-1]} belongs to")
                        a.hold(Table("the table of " + n[-1], known=False), SOFT if soft else FULL)
                    continue
                for x in [t] + (self.below(t) if t.kind == "p" else []):
                    a.hold(x, SOFT if soft else FULL)
                k = self.key(n)
                a.after.append(lambda t=t, k=k: (t.indexes.pop(k, None), self.owner.pop(k, None)))
            a.alone = soft
            if not soft:
                a.better("DROP INDEX CONCURRENTLY lets people read and write while it waits. It cannot run inside a transaction.")
        elif what in ("trigger", "policy", "rule"):
            r.name()
            if r.got("on"):
                t = self.table(r.name())
                a.hold(t, FULL)
                if what == "trigger" and t.kind == "p":
                    for x in self.below(t):
                        a.hold(x, FULL)
        elif what == "schema":
            names = [Read(p).name()[-1] for p in commas(r.rest()) if Read(p).name()]
            for k in list(self.tables):
                if k.rsplit(".", 1)[0] in names and "." in k or "public" in names and "." not in k:
                    self.drop_table(a, k, True, "table")

    def drop_table(self, a, k, gentle, what):
        if gentle and self.complete and not (k in self.tables and self.tables[k].known):
            return
        if k not in self.tables:
            self.tables[k] = Table(k, known=False)
        t = self.tables[k]
        gone = [t, *self.below(t)]
        for x in gone:
            a.hold(x, FULL)
            for c in x.rules.values():
                if c.kind == "foreign" and c.ref and c.enforced and not (t.partition and x is t):
                    for y in self.all_of(c.ref):
                        a.hold(y, FULL)
                    if c.ref not in gone:
                        a.why.append(f"it has a key to {c.ref.name}, so that table is locked as well")
            for o in self.pointing(x):
                a.hold(o, FULL)
        if t.partition and t.parents:
            a.hold(t.parents[0], FULL)
            a.better("Detach the partition with DETACH PARTITION ... CONCURRENTLY first, then drop it.")
            for x in t.parents[0].parts:
                if x.default:
                    a.hold(x, FULL)

        def after():
            for x in gone:
                self.tables.pop(x.name, None)
                for p in x.parents:
                    if x in p.parts:
                        p.parts.remove(x)
                for o in self.tables.values():
                    o.rules = {n: c for n, c in o.rules.items() if c.ref is not x}
                self.owner = {i: o for i, o in self.owner.items() if o != x.name}
        a.after.append(after)

    # alter

    def on_alter(self, a, r):
        what = r.any("table", "index", "materialized view", "view", "trigger", "policy", "rule", "sequence", "domain", "type")
        r.got("if", "exists")
        if what in ("trigger", "policy", "rule"):
            r.name()
            if r.got("on"):
                t = self.table(r.name())
                a.hold(t, FULL)
                if what == "trigger" and t.kind == "p" and r.peek() == "rename":
                    for x in self.below(t):
                        a.hold(x, FULL)
        elif what == "index":
            r.name()  # renaming or setting options on an index does not lock its table
            if r.got("attach", "partition"):
                a.hold(self.by_index(r.name()), FULL)
        elif what in ("table", "view", "materialized view"):
            only = r.got("only")
            n = r.name()
            r.got("*")
            if what == "table" and self.key(n) not in self.tables and self.by_index(n):
                return
            t = self.table(n)
            self.alter_table(a, t, r, only)

    def alter_table(self, a, t, r, only):
        every = [t] + ([] if only else self.below(t))
        if r.any("rename to"):
            new = self.key((*t.name.split(".")[:-1], r.name()[-1]))
            a.hold(t, FULL)

            def move():
                self.tables[new] = self.tables.pop(t.name)
                self.owner = {i: new if o == t.name else o for i, o in self.owner.items()}
                t.name = new
            a.after.append(move)
            a.better("Old code asks for the old name until it is updated. A view with the old name keeps it working.")
        elif r.got("rename"):
            rule = r.got("constraint")
            r.got("column")
            old = r.name()[-1]
            r.got("to")
            new = r.name()[-1]
            for x in every:
                a.hold(x, FULL)

            def rename():
                for x in every:
                    where = x.rules if rule else x.cols
                    if old in where:
                        where[new] = where.pop(old)
                    if rule and old in x.indexes:
                        x.indexes[new] = x.indexes.pop(old)
                        self.owner[new] = self.owner.pop(old, x.name)
                    if not rule:
                        x.indexes = {i: tuple(new if c == old else c for c in cs) for i, cs in x.indexes.items()}
                        for c in x.rules.values():
                            c.cols, c.text = (tuple(new if v == old else v for v in vs) for vs in (c.cols, c.text))
            a.after.append(rename)
            if not rule:
                a.better("Old code asks for the old name until it is updated. Add a new column, write to both, then drop the old one.")
        elif r.got("set", "schema"):
            s = r.name()[-1]
            a.hold(t, FULL)

            def shift():
                old = t.name
                self.tables.pop(old)
                t.name = self.key((s, old.split(".")[-1]))
                self.tables[t.name] = t
                self.owner = {(i.split(".")[-1] if s == "public" else f"{s}.{i.split('.')[-1]}") if o == old else i: t.name if o == old else o for i, o in self.owner.items()}
            a.after.append(shift)
        elif r.got("attach", "partition"):
            c = self.table(r.name())
            a.hold(t, SOFT)
            a.hold(c, FULL)
            for x in self.below(c):
                a.hold(x, FULL)
            if any(x.kind != "p" for x in self.all_of(c)):
                a.does("reads", f"{c.name} is read to see if its rows fit")
            a.better(f"Give {c.name} a valid CHECK that matches the partition bounds first, then the reading is skipped.")
            for v in t.rules.values():
                if v.kind == "foreign":
                    twin = any(o.kind == "foreign" and o.ref is v.ref and o.cols == v.cols for o in c.rules.values())
                    for x in self.all_of(v.ref):
                        a.hold(x, FULL if twin else SRE)
            up = t
            while up:
                for o in self.pointing(up):
                    a.hold(o, SRE)
                up = up.parents[0] if up.partition and up.parents else None
            for x in t.parts:
                if x.default:
                    a.hold(x, FULL)
                    for y in self.below(x):
                        a.hold(y, FULL)
                    a.why.append("the default partition is read as well")

            def attach():
                t.parts.append(c)
                c.parents, c.partition, c.default = [t], True, r.got("default")
                c.rules |= {n: replace(v) for n, v in t.rules.items() if n not in c.rules and v.kind != "check"}
                for i, cols in t.indexes.items():
                    if cols not in c.indexes.values():
                        c.indexes[f"{c.name}_{'_'.join(cols)}_idx"] = cols
                        self.owner[f"{c.name}_{'_'.join(cols)}_idx"] = c.name
            a.after.append(attach)
        elif r.got("detach", "partition"):
            c = self.table(r.name())
            soft = r.any("concurrently", "finalize")
            a.alone = soft == "concurrently"
            a.hold(t, SOFT if soft else FULL)
            for x in self.all_of(c):
                a.hold(x, FULL)
            for x in t.parts:
                if x.default:
                    a.hold(x, FULL)
            for v in c.rules.values():
                if v.kind == "foreign":
                    for x in self.all_of(v.ref):
                        a.hold(x, SRE)
            for o in self.pointing(t):
                a.hold(o, FULL)
                a.does("reads")
            if not soft:
                a.better("DETACH PARTITION ... CONCURRENTLY lets people read and write the parent. It cannot run inside a transaction.")
            a.after.append(lambda: (t.parts.remove(c) if c in t.parts else None, setattr(c, "parents", []), setattr(c, "partition", False), setattr(c, "default", False)))
        else:
            for part in commas(r.rest()):
                self.step(a, t, Read(part), every)

    def step(self, a, t, q, every):
        """One action of ALTER TABLE."""
        both = lambda mode, who=every: [a.hold(x, mode) for x in who]
        if q.got("add"):
            if q.peek() in ("constraint", "check", "unique", "primary", "foreign", "exclude") or q.peek() == "not" and q.peek(1) == "null":
                self.add_rule(a, t, q)
                return
            q.got("column")
            maybe = q.got("if", "not", "exists")
            both(FULL)
            if maybe and q.peek() in t.cols:
                return
            self.add_column(a, t, q)
        elif q.got("drop", "constraint"):
            q.got("if", "exists")
            n = q.name()[-1]
            c = t.rules.get(n)
            who = [t, *self.below(t)] if t.kind == "p" or c and c.kind in ("check", "notnull") and c.inherits else [t]
            both(FULL, who)
            if c is None and t.known is False:
                a.unsure.append("whether the constraint is a foreign key. If so, the other table is locked too")
            if c and c.kind == "foreign" and c.enforced:
                for x in [c.ref, *self.below(c.ref)]:
                    a.hold(x, FULL)
                a.why.append(f"it is a key to {c.ref.name}, so that table is locked as well")
            if c and c.kind in ("primary", "unique") and any(w == "cascade" for w in q.rest()):
                for o in self.pointing(t):
                    a.hold(o, FULL)

            def gone():
                for x in who:
                    v = x.rules.pop(n, None)
                    x.indexes.pop(n, None)
                    self.owner.pop(n, None)
                    if v and v.kind in ("notnull", "primary") and (v.kind == "notnull" or self.version < 18):
                        for k in v.cols:
                            if v.kind == "notnull" and k in x.cols:
                                x.cols[k].filled = False
            a.after.append(gone)
        elif q.got("drop"):
            q.got("column")
            q.got("if", "exists")
            n = q.name()[-1]
            both(FULL)
            for c in t.rules.values():
                if c.kind == "foreign" and n in c.cols:
                    a.hold(c.ref, FULL)
                    a.why.append(f"it has a key to {c.ref.name}, so that table is locked as well")
            a.why.append("the space comes back only when rows are written again")

            def drop():
                for x in every:
                    x.cols.pop(n, None)
                    x.rules = {k: v for k, v in x.rules.items() if n not in v.cols}
                    for i in [i for i, cs in x.indexes.items() if n in cs]:
                        x.indexes.pop(i)
                        self.owner.pop(i, None)
            a.after.append(drop)
        elif q.got("validate", "constraint"):
            n = q.name()[-1]
            c = t.rules.get(n)
            both(SOFT)
            if c and c.kind == "foreign":
                a.hold(c.ref, 2)
            if c is None or not c.proven:
                a.does("reads")
            a.after.append(lambda: [setattr(x.rules[n], "proven", True) for x in every if n in x.rules])
        elif q.got("alter", "constraint"):
            c = t.rules.get(q.name()[-1])
            both(FULL)
            words = q.rest()
            on = find(words, "enforced") >= 0 and find(words, "not", "enforced") < 0
            if c and c.kind == "foreign" and on and not c.enforced:
                for x in [c.ref, *self.below(c.ref)]:
                    a.hold(x, SRE)
                a.does("reads", f"every row is looked up in {c.ref.name} while everyone waits")
            if c and c.kind == "foreign" and c.enforced and find(words, "not", "enforced") >= 0:
                for x in self.all_of(c.ref):
                    a.hold(x, FULL)
            if c and find(words, "enforced") >= 0:
                a.after.append(lambda: [setattr(x.rules[n], "enforced", on) for x in every for n in [k for k, v in x.rules.items() if v is c or v.kind == c.kind and v.cols == c.cols]])
        elif q.got("alter"):
            q.got("column")
            self.column_step(a, t, q, every, both)
        elif q.any("enable row level security", "disable row level security", "force row level security", "no force row level security"):
            a.hold(t, FULL)
        elif q.any("enable", "disable"):
            both(FULL if find(q.w, "rule") > 0 else SRE, every if t.kind == "p" else [t])
        elif q.any("cluster on", "set without cluster"):
            a.hold(t, SOFT)
        elif q.got("inherit"):
            p = self.table(q.name())
            a.hold(t, FULL)
            a.hold(p, SOFT)
            a.after.append(lambda: (p.parts.append(t), t.parents.append(p)))
        elif q.got("no", "inherit"):
            p = self.table(q.name())
            a.hold(t, FULL)
            a.hold(p, SHARED)
            a.after.append(lambda: (p.parts.remove(t) if t in p.parts else None, t.parents.remove(p) if p in t.parents else None))
        elif q.any("set logged", "set unlogged"):
            a.hold(t, FULL)
            a.does("rewrites", "the whole table is copied")
        elif q.any("set tablespace", "set access method"):
            both(FULL, [t])
            if t.kind != "p":
                a.does("rewrites", "the whole table is copied")
        elif q.got("set", "without", "oids"):
            a.hold(t, FULL)
        elif q.any("set", "reset"):
            opts = [c[0].text for c in commas(q.brackets())]
            a.hold(t, FULL if t.kind == "v" or any(o in ("user_catalog_table", "security_barrier", "security_invoker", "check_option") for o in opts) else SOFT)
        elif q.got("owner"):
            a.hold(t, FULL)
        else:
            a.hold(t, FULL)

    def column_step(self, a, t, q, every, both):
        n = (q.name() or ("",))[-1]
        if q.any("type", "set data type"):
            both(FULL)
            new = type_of(q)
            words = q.rest()
            u = find(words, "using")
            plain = u < 0 or texts(words[u + 1:]) in ((n,), (n, "::", new[0]))
            old = t.cols[n].type if n in t.cols else None
            if old and old[0] in self.domains:
                old = self.domains[old[0]][0]
            dom = self.domains.get(new[0])
            to = dom[0] if dom else new
            if old is None:
                a.does("rewrites", f"{n} changes its type, which can mean that every row is written again")
                a.unsure.append(f"the type {n} has now. If the new type only allows more, such as a longer varchar, nothing is rewritten")
            elif not plain or dom and dom[1] or not keeps_storage(old, to):
                a.does("rewrites", f"every row is written again to change {n}")
            else:
                if any(c.kind == "check" and n in c.cols for x in every for c in x.rules.values()):
                    a.does("reads", f"a check uses {n}, so every row is checked again")
            if a.work:
                a.better("Add a new column, write to both from the app, fill old rows in small batches, then switch over.")
            for x in every:
                for c in x.rules.values():
                    if c.kind == "foreign" and n in c.cols:
                        a.hold(c.ref, FULL)
            for o in self.pointing(t):
                if any(c.kind == "foreign" and c.ref is t for c in o.rules.values()) and any(v.kind == "primary" and n in v.cols for v in t.rules.values()):
                    a.hold(o, FULL)
            a.after.append(lambda: [x.cols.setdefault(n, Column()).__setattr__("type", new) for x in every])
        elif q.got("set", "not", "null"):
            both(FULL)
            self.fill_check(a, t, n, every)

            def fill():
                for x in every:
                    x.cols.setdefault(n, Column()).filled = True
                    for c in x.rules.values():
                        if c.kind == "notnull" and c.cols == (n,):
                            c.proven = True
            a.after.append(fill)
        elif q.got("drop", "not", "null"):
            both(FULL, [t, *self.below(t)])
            a.after.append(lambda: [x.cols.setdefault(n, Column()).__setattr__("filled", False) for x in every])
        elif q.any("set statistics"):
            both(SOFT)
        elif q.got("set", "expression"):
            both(FULL)
            a.does("rewrites", f"{n} is worked out again for every row")
        elif q.peek() in ("set", "reset") and q.peek(1) == "(":
            both(SOFT)
        else:
            both(FULL)
