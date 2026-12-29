#!/bin/bash
set -euo pipefail
app="${1:-}"
case "$app" in
  study-dashboard) url=/ ;;
  gichul-cards) url=/ ;;
  *) echo "사용법: try.sh study-dashboard|gichul-cards [바꿀 파일이 든 폴더]"; exit 1 ;;
esac
work="$(mktemp -d)"
pid=
trap 'if [ -n "$pid" ]; then kill "$pid" 2>/dev/null || true; fi; rm -rf "$work"' EXIT
cp -r "$HOME/dashboards/$app" "$work/app"
if [ "$app" = study-dashboard ]; then rm -rf "$work/app/data"; else rm -rf "$work/app/state"; fi
if [ -n "${2:-}" ]; then cp -r "$2"/. "$work/app/"; fi
cd "$work/app"
export PYTHONDONTWRITEBYTECODE=1
python3 server.py --port 8799 > "$work/log" 2>&1 &
pid=$!
for i in 1 2 3 4 5 6 7 8 9 10; do
  got="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8799$url || true)"
  if [ "$got" = 200 ]; then break; fi
  sleep 0.5
done
if ! kill -0 "$pid" 2>/dev/null || [ "$got" != 200 ]; then echo "실패: 서버가 켜지지 않았습니다"; cat "$work/log"; exit 1; fi
if [ "$app" = study-dashboard ]; then
  h=http://127.0.0.1:8799; id=trytrytry1
  curl -fsS -o /dev/null -X POST "$h/api/session/claim?id=$id"
  curl -fsS -o /dev/null -X PUT -H "X-Session: $id" -H 'X-Rev;' -d '{"date":"2030-01-01","note":"시험"}' "$h/api/day/2030-01-01"
  curl -fsS "$h/api/day/2030-01-01" | grep -q 시험
else
  curl -fsS -o /dev/null -X PUT -d '{"v":"known","at":1}' http://127.0.0.1:8799/api/marks/2022-04-24/1
  curl -fsS http://127.0.0.1:8799/api/marks/2022-04-24 | grep -q known
fi
echo "통과: $app 임시 사본에서 열기와 저장이 됩니다. 실제 기록은 쓰지 않았습니다."
