"""Check the example migration and write one self-contained page."""
import json
import re
import time
from html import escape as e
from importlib.resources import files
from pathlib import Path

from .check import check
from .cli import report

CSS = """
:root{--bg:#11181c;--line:#2a363c;--ink:#e9eef0;--soft:#9fb0b8;--go:#4fc3a1;--stop:#ff6b4a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 'Avenir Next',Avenir,'Segoe UI',system-ui,sans-serif}
main{max-width:1080px;margin:0 auto;padding:40px 20px 64px}h1{font-size:clamp(29px,4.8vw,50px);line-height:1.08;letter-spacing:-.025em;margin:0 0 14px;max-width:15em}
.lead{font-size:18px;color:var(--soft);max-width:43em;margin:0 0 30px}h2{font-size:23px;margin:52px 0 6px}p{max-width:46em}.soft{color:var(--soft)}
.key{display:flex;flex-wrap:wrap;gap:8px 26px;color:var(--soft);font-size:14px;margin-bottom:8px}.key svg{width:64px;height:14px;vertical-align:-2px;margin-right:8px}
ol{list-style:none;margin:0;padding:0}li{display:grid;grid-template-columns:minmax(0,1fr) 400px;gap:6px 34px;border-top:1px solid var(--line);padding:16px 0}
code{font:14px/1.5 ui-monospace,Menlo,Consolas,monospace;overflow-wrap:anywhere}li p{margin:5px 0 0;font-size:15px;color:var(--soft)}li p b{color:var(--go);font-weight:600}
.lanes{display:grid;grid-template-columns:52px 1fr;gap:4px 10px;align-items:center;align-self:start;font-size:13px;color:var(--soft)}.lanes svg{width:100%;height:18px;display:block}
.score{display:grid;grid-template-columns:17em 1fr;gap:12px 18px;align-items:center;margin:16px 0}.score div{background:var(--line);height:26px}.score i{display:block;height:100%;background:var(--soft);color:var(--bg);font:600 14px/26px inherit;font-style:normal;padding-left:9px;white-space:nowrap}
.score .me{background:var(--go)}@media(max-width:760px){li{grid-template-columns:1fr}.score{grid-template-columns:1fr;gap:4px}.score div{margin-bottom:12px}main{padding-top:26px}}
"""


def lane(kind):
    """One lane of traffic: open, a short stop, or a long stop."""
    cars = lambda a, b: "".join(f'<rect x="{x}" y="6" width="9" height="6" rx="2" fill="#4fc3a1"/>' for x in range(a, b - 8, 16))
    base = '<path d="M0 .5H300M0 17.5H300" stroke="#2a363c"/>'
    if kind == "open":
        body = cars(2, 300)
    elif kind == "short":
        body = cars(2, 86) + '<rect x="88" y="2" width="10" height="14" fill="#ff6b4a"/>' + cars(104, 300)
    else:
        body = cars(2, 86) + '<rect x="88" y="2" width="212" height="14" fill="#ff6b4a"/>'
    return f'<svg viewBox="0 0 300 18" preserveAspectRatio="none" role="img" aria-label="{kind}">{base}{body}</svg>'


def run(out: Path):
    data = files("lockpeek") / "data"
    start = time.perf_counter()
    sql, before = (data / "migration.sql").read_text(), (data / "before.sql").read_text()
    found = check(sql, before)
    print("Made-up shop database, checked against Postgres 18\n")
    print(report(found).lstrip("\n"))
    rows = ""
    for f in found:
        long = "long" if f.work and f.level in ("stop", "writes") else "short"
        reads = long if f.level == "stop" or f.level == "moment" and any(w == "all" for *_, w in f.locks) else "open"
        writes = long if f.level != "fine" else "open"
        note = "".join(f"<p>{e(w if re.match(r'[a-z_]+: ', w) else w[0].upper() + w[1:])}.</p>" for w in f.why) + "".join(f"<p><b>Safer:</b> {e(s)}</p>" for s in f.safer)
        if len(f.locks) > 1:
            note += f"<p>Locks {e(' and '.join(t for t, *_ in f.locks))}.</p>"
        rows += f'<li><div><code>{e(re.sub(chr(10), " ", f.sql))}</code>{note}</div><div class="lanes"><span>reads</span>{lane(reads)}<span>writes</span>{lane(writes)}</div></li>'
    res = json.loads((data / "results.json").read_text())["18"]
    real = [res[k] for k in ("keto", "identity")]
    n, own = sum(r["statements"] for r in real), res["alter_table"]
    bars = lambda parts, total: "".join(f'<span>{name}</span><div><i class="{c}" style="width:{100 * v / total:.1f}%">{v} of {total}</i></div>' for name, c, v in parts)
    get = lambda rs, who: sum(r[f"{who}: all right"] for r in rs)
    page = f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>lockpeek</title><style>{CSS}</style><main>
<h1>Which line of this migration will freeze the app?</h1>
<p class="lead">A made-up shop changes its Postgres database. Some lines are over in a moment. Others keep every customer waiting while the whole table is read or written again. They look alike.</p>
<div class="key"><span>{lane("open")}goes on</span><span>{lane("short")}stops for a moment</span><span>{lane("long")}stops until the work is done, longer for a bigger table</span></div>
<ol>{rows}</ol>
<h2>Checked against Postgres itself</h2><p class="soft">Statements were run in Postgres 18, one by one, and the locks and table reads it really made were written down. An answer counts only if every waiting table is right, and also whether the wait is long. These files were kept aside while the rules were written.</p>
<h3>Migrations of a real project, {n} statements</h3><div class="score">{bars((("lockpeek", "me", get(real, "lockpeek")), ("Judging by the first words", "", get(real, "simple"))), n)}</div>
<h3>Postgres's own ALTER TABLE test file, {own["statements"]} statements</h3><div class="score">{bars((("lockpeek", "me", own["lockpeek: all right"]), ("Judging by the first words", "", own["simple: all right"])), own["statements"])}</div>
<p>In that file {own["rewrites"]} statements wrote a whole table again. lockpeek named all {own["lockpeek: rewrites found"]}. The first words alone gave away {own["simple: rewrites found"]}.</p>
</main></html>"""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page)
    print(f"\nwrote {out} in {time.perf_counter() - start:.1f} s")
    return 0
