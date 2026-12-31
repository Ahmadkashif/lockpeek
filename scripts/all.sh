#!/usr/bin/env bash
# Repeat every measurement. Needs Docker with the images postgres:17-alpine and postgres:18.
# One container at a time, without a network, 700 MB of memory at most, removed at the end.
set -e
cd "$(dirname "$0")/.."
uv run python scripts/fetch.py
uv run python scripts/keto.py data/keto.zip data
cat src/lockpeek/data/before.sql src/lockpeek/data/migration.sql > data/shop.sql
for v in 17 18; do
  image=postgres:$v; [ $v = 17 ] && image=postgres:17-alpine
  files=""; for n in create_index constraints foreign_key indexing create_table triggers; do files="$files $n=data/$v-$n.sql"; done
  uv run python scripts/measure.py $image data/dev$v.json scout=scripts/scout.sql types=scripts/types.sql $files
  uv run python scripts/measure.py $image data/test$v.json alter_table=data/$v-alter_table.sql keto=data/keto-internal-persistence-sql-migrations-sql.sql networkx=data/keto-oryx-networkx-migrations-sql.sql identity=data/keto-oryx-popx-stub-migrations-transactional.sql
  uv run python scripts/measure.py $image data/shop$v.json shop=data/shop.sql
done
uv run python scripts/record.py
uv run python scripts/study.py dev
uv run python scripts/study.py test
uv run python scripts/advice.py
