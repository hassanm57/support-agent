#!/usr/bin/env bash
# Lint and run every test file in parallel, each with its own test database.
cd "$(dirname "$0")/.." || exit 1
out=$(mktemp -d); pids=()
uv run ruff check . >"$out/lint" 2>&1 & pids+=($!)
for f in tests/test_*.py; do
  n=$(basename "$f" .py)
  TEST_DB_NAME="supportdesk_test_${n#test_}" uv run pytest -q "$f" >"$out/$n" 2>&1 & pids+=($!)
done
fail=0; for p in "${pids[@]}"; do wait "$p" || fail=1; done
for f in "$out"/*; do echo "== $(basename "$f"): $(tail -n 1 "$f")"; grep -E '^(E  |FAILED|ERROR)|^[A-Z]+[0-9]+ |-->' "$f"; done
exit $fail
