"""Download the public files, once, into data/ (git-ignored). About 4 MB."""
import time
import urllib.request
from pathlib import Path

DATA = Path(__file__).parent.parent / "data"
NAMES = "alter_table create_index constraints foreign_key indexing create_table triggers".split()
URLS = {f"{v}-{n}.sql": f"https://raw.githubusercontent.com/postgres/postgres/REL_{v}_0/src/test/regress/sql/{n}.sql" for v in (17, 18) for n in NAMES}
URLS["keto.zip"] = "https://codeload.github.com/ory/keto/zip/refs/heads/master"

if __name__ == "__main__":
    DATA.mkdir(exist_ok=True)
    for name, url in URLS.items():
        if not (DATA / name).exists():
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "dataset-fetch/0.1"}), timeout=60) as r:
                (DATA / name).write_bytes(r.read())
            print("fetched", name)
            time.sleep(1)
