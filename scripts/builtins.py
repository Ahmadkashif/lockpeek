"""Ask both Postgres versions which built-in functions give a new value per call, and which types share their storage."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from measure import BOX, psql, sh, start  # noqa: E402

out = {"changing": set(), "steady": set(), "same": set()}
for image in ("postgres:17-alpine", "postgres:18"):
    start(image)
    try:
        for key, sql in (("changing", "select distinct proname from pg_proc where provolatile='v' and prokind='f' and prorettype not in ('trigger'::regtype,'event_trigger'::regtype)"),
                         ("steady", "select proname from pg_proc where prokind='f' group by 1 having bool_and(provolatile<>'v')"),
                         ("same", "select castsource::regtype||'>'||casttarget::regtype from pg_cast where castmethod='b'")):
            out[key] |= set(psql(sql).stdout.split("\n")) - {""}
    finally:
        sh("docker", "stop", "-t", "2", BOX)
dest = Path(__file__).parent.parent / "src/lockpeek/data/builtins.json"
dest.write_text(json.dumps({k: sorted(v) for k, v in out.items()}, separators=(",", ":")) + "\n")
print({k: len(v) for k, v in out.items()}, dest.stat().st_size)
