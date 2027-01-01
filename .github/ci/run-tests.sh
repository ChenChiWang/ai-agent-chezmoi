#!/bin/sh
# CI 用：執行 README「Tests」列出的測試。各組彼此獨立（各自的暫存目錄與 fixture），所以同時執行；
# 每組的輸出先收進檔案，全部結束後依固定順序印出，任何一組失敗整體就失敗。
# session-acceptance 會呼叫真實模型、有費用，不在 CI 執行。
set -eu
cd "$(dirname "$0")/../.."
logs=$(mktemp -d "${TMPDIR:-/tmp}/run-tests.XXXXXXXX")
trap 'rm -rf "$logs"' EXIT
count=0
while IFS= read -r test; do
  count=$((count + 1))
  printf '%s\n' "$test" > "$logs/$count.name"
  ( rc=0; $test > "$logs/$count.log" 2>&1 || rc=$?; echo "$rc" > "$logs/$count.rc" ) &
done <<'TESTS'
sh tests/test-render.sh
sh tests/test-status.sh
sh tests/test-status-golden.sh
sh tests/test-preflight.sh
python3 tests/test-write.py
python3 tests/test-layout.py
python3 tests/test-migration.py
python3 tests/test-offline-status.py
python3 tests/test-scanner.py
TESTS
wait
failed=''
index=1
while [ "$index" -le "$count" ]; do
  name=$(cat "$logs/$index.name")
  # 沒有結果檔代表那一組沒有正常結束，一樣算失敗
  rc=$(cat "$logs/$index.rc" 2>/dev/null || echo missing)
  echo "::group::$name (exit $rc)"
  cat "$logs/$index.log"
  echo "::endgroup::"
  [ "$rc" = 0 ] || failed="$failed
  $name (exit $rc)"
  index=$((index + 1))
done
if [ -n "$failed" ]; then
  echo "FAILED:$failed"
  exit 1
fi
echo "OK: $count test groups passed"
