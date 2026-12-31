# lockpeek: spec

**User.** A developer about to change the tables of a Postgres database that people are using.

## Acceptance criteria

1. For each statement in a migration it names the tables that get locked, the lock, and whether reads, writes, both or neither have to wait.
2. It says whether the wait is short, or lasts while a whole table is read or written again.
3. It takes into account what is already in the database: column types, constraints, partitions and keys from other tables, given as older migrations or a schema dump. Where something is not known it says so.
4. It offers safer steps where they exist, and these steps were measured too.
5. It notices locks that are kept until the end of a transaction, and commands that cannot run inside one.
6. Its answers are compared with what Postgres 17 and 18 did, on files kept aside, next to a simpler rule.

## Out of scope

How many seconds a wait lasts. Code inside DO blocks and functions. Versions before 17. Locks between ordinary queries. Whether a migration is correct.
