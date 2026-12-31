# Data sources

| Source | What is used | Licence | In this repo |
|---|---|---|---|
| [PostgreSQL regression tests](https://github.com/postgres/postgres/tree/REL_18_0/src/test/regress/sql), releases 17.0 and 18.0 | Seven files of SQL statements | PostgreSQL Licence, below (https://www.postgresql.org/about/licence/ and the file `COPYRIGHT` in the source) | No. Only counts, in `study/` |
| A running PostgreSQL 17 and 18 | Names of built-in functions and types, in `src/lockpeek/data/builtins.json` | The same | Yes, names only |
| [ory/keto](https://github.com/ory/keto) | Its Postgres migrations | `LICENSE`: "Apache License Version 2.0, January 2004" | No. Only counts, in `study/` |

- Fetched on 2026-12-31, once, with a generic client name (`scripts/fetch.py`).
- `tests/measured.json` holds statements I wrote (`scripts/types.sql` and the demo) and what Postgres did with them.
- The shop in the demo is made up.

PostgreSQL Licence: "Permission to use, copy, modify, and distribute this software and its documentation for any purpose, without fee, and without a written agreement is hereby granted, provided that the above copyright notice and this paragraph and the following two paragraphs appear in all copies."
