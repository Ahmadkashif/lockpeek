# lockpeek

Some changes to a Postgres table are over in a moment, and others stop every query while the whole table is read or written again. lockpeek reads a migration and says, line by line, who has to wait and why.

![A made-up migration, with the reads and writes that stop at each line](demo/screenshot.png)

## Quick start

```sh
uv run lockpeek demo                                   # made-up shop, writes demo/index.html
uv run lockpeek check new.sql --after migrations/      # a folder of older migrations, or a schema dump
uv run lockpeek check new.sql --after schema.sql --version 17 --fail     # exit code 1 if people wait for long
```

```
SHORT LOCK      line 3: alter table orders alter column status type varchar(40)
                orders: ACCESS EXCLUSIVE, reads and writes wait

EVERYONE WAITS  line 4: alter table orders alter column id type bigint
                orders: ACCESS EXCLUSIVE, reads and writes wait
                The table is written again while they wait. A big table takes long.
                Safer: Add a new column, write to both from the app, fill old rows in small batches, then switch over.
```

Add `--one-transaction` if your migration tool wraps each file in a transaction. Then a lock is kept until the end of the file, and lockpeek counts that in. `--json` is for other programs.

## How it works

1. It cuts the SQL into statements and follows them one by one, keeping a small picture of the database: columns and types, constraints, indexes, partitions and keys between tables. This is why `--after` matters. Going to `varchar(40)` is quick from `varchar(20)` and slow from `varchar(50)`.
2. Written rules give the lock for each statement, on every table it touches. A new foreign key, for example, stops writes on both tables.
3. More rules say whether the table is read or written again while the lock is held.
4. Where it lacks a fact, it assumes the slow case and says what it was not sure of. Statements it cannot follow are marked NOT CHECKED.

The rules were written from the [Postgres manual](https://www.postgresql.org/docs/current/explicit-locking.html) and corrected by measuring. Each test statement was run in a real Postgres, and the locks it held, the tables it read and the files it replaced were written down. No language model is used, and the tool itself needs no database.

## Measured results

An answer counts as right only if the list of waiting tables is right, who waits is right for each, and long or short is right. The simple rule judges by the first words, as a careful person might: ALTER TABLE stops everyone, CREATE INDEX stops writes, a new type means writing the table again, and so on.

These files were kept aside and scored once, after the rules were fixed. Postgres 18:

| Kept-aside files | Statements | lockpeek | Simple rule |
|---|---|---|---|
| Migrations inside [ory/keto](https://github.com/ory/keto) | 87 | **87** | 70 |
| Postgres's own `alter_table` test file | 516 | **469** (91%) | 307 (59%) |
| Statements in these that write a whole table again | 34 | **34 found** | 25 found |

On Postgres 17 it was 87 of 87 and 457 of 506, against 70 and 309.

On the practice files, which I used to correct the rules, lockpeek got 1,346 of 1,376 and the simple rule 496. Many of those statements are about partitions and foreign keys. On 1,111 statements I wrote about types and defaults it was 1,102 against 965.

**The 47 misses.** In 34, lockpeek warned of too much, for example `ALTER TABLE IF EXISTS` on a table that is not there. In 13 it warned of too little. Most of those are `ALTER TYPE ... CASCADE`, which the command now marks NOT CHECKED, and old-style table inheritance. Two were long waits that it called short: changing the type of a column that has a check constraint, in special cases.

**How to read this**

- The keto files are real, but simple. 79 of the 87 statements are migrations for user accounts that keto carries as test files, and 8 are its own.
- Statements that failed, ran inside a transaction or used CONCURRENTLY could not be measured this way and are not in the table. The Postgres file has many of these on purpose.
- The scoring gave lockpeek the full history before each statement. Without `--after` it knows less and warns more.
- I had counted the keto files and measured 30 statements of my own before I began. I had not looked at the kept-aside statements.

**The safer steps were measured too.** NOT VALID followed by VALIDATE, building the index first, a check before SET NOT NULL, and the CONCURRENTLY forms of create, drop and reindex all let reads and writes go on during the long part ([study/advice.json](study/advice.json)). The lock of DETACH PARTITION CONCURRENTLY could not be caught in the act, so that one rests on the manual.

## Limits

- It cannot say how many seconds a wait lasts. That depends on the size of the table and the machine.
- A short lock is not free. It has to wait for running queries, and new queries queue behind it. Set `lock_timeout`.
- Code inside DO blocks and functions is not followed.
- Only Postgres 17 and 18. Older versions differ in places.
- [squawk](https://github.com/sbdchd/squawk) is a mature checker for risky migrations with many more rules. lockpeek is for the question behind it: which lock, on which tables, and does the table get read or written. I did not compare the two by numbers.

## Reproduce

```sh
uv run pytest                # includes about 1,100 recorded answers from each Postgres version
bash scripts/all.sh          # measures everything again, needs Docker, a few minutes
```

Sources and licences: [DATA_LICENSES.md](DATA_LICENSES.md). The code is MIT.
