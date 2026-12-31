# Status: done

- **Tests:** `31 passed` (`uv run pytest`)
- **Demo:** `uv run lockpeek demo`, under a second, offline

| Criterion | Evidence |
|---|---|
| 1. Tables, locks, who waits | `test_agrees_with_what_postgres_did`, `test_a_key_locks_both_tables_and_not_valid_makes_it_short` |
| 2. Short or long | `test_agrees_with_what_postgres_did`, `test_same_words_other_answer` |
| 3. Uses what is already there, says what is unknown | `test_a_checked_column_is_not_read_again`, `test_new_tables_are_free_and_renames_are_followed`, `test_unknown_table_is_said_aloud`, `test_what_is_not_followed_is_said` |
| 4. Safer steps, measured | `study/advice.json`, `scripts/advice.py` |
| 5. Transactions | `test_transactions` |
| 6. Compared with Postgres on files kept aside | `study/test.json`, README |

`test_hard_text` and `test_broken_text_does_not_crash` cover difficult and broken SQL.

## Known gaps

- `ALTER TABLE IF EXISTS` on a missing table still gives a warning.
- ALTER TYPE and DROP TYPE with CASCADE are marked NOT CHECKED.
- No number of seconds, and no comparison with squawk.
