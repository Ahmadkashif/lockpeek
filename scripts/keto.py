"""Join the Postgres migrations of ory/keto in the order they run. Usage: keto.py ZIP OUTDIR

A step has a file for each database, or one for all. The Postgres one wins, as in the tool that runs them.
Nothing is executed here. A file is refused if it could reach outside the database.
"""
import re
import sys
import zipfile
from collections import defaultdict
from pathlib import Path

UNSAFE = re.compile(r"\bprogram\b|language\s+'?c\b|\blo_(im|ex)port|pg_read|pg_write|dblink|create\s+extension|\\!|https?://", re.I)
NAME = re.compile(r"(.*)/(\d+)_?(.*?)(?:\.(postgres|mysql|cockroach|sqlite3?))?(?:\.autocommit)?\.up\.sql$")

z, out, chains = zipfile.ZipFile(sys.argv[1]), Path(sys.argv[2]), defaultdict(dict)
for n in z.namelist():
    if (m := NAME.match(n)) and m[4] in (None, "postgres"):
        step = chains[m[1]].setdefault((m[2], m[3]), {})
        step[m[4]] = n
for folder, steps in sorted(chains.items()):
    text = []
    for key in sorted(steps):
        n = steps[key].get("postgres") or steps[key][None]
        sql = z.read(n).decode()
        if UNSAFE.search(sql):
            print("refused", n)
            continue
        text.append(f"-- {n.split('/', 1)[1]}\n{sql.rstrip().rstrip(';')}\n;\n")
    name = folder.split("/", 1)[1].replace("/", "-")
    (out / f"keto-{name}.sql").write_text("".join(text))
    print(len(steps), "steps", name)
