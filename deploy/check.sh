#!/bin/bash
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
host=dashboards.example.ts.net
bad=0
say() { if [ "$2" = "$3" ]; then echo "정상  $1"; else echo "이상  $1 (결과: $2, 기대: $3)"; bad=1; fi; }
code() { curl -s -m 20 -o /dev/null -w '%{http_code}' "$@"; }
for s in dash-study dash-cards dash-gateway dash-connector dash-cards-friends; do
  say "$s" "$(systemctl --user is-active $s)" active
done
say "백업 예약" "$(systemctl --user is-active dash-backup.timer)" active
say "플래너 응답" "$(code http://127.0.0.1:8722/api/ping)" 200
say "기출 카드 응답" "$(code http://127.0.0.1:8730/data/exams.json)" 200
say "커넥터 로그인 요구" "$(code -X POST -H "Host: $host" http://127.0.0.1:8740/mcp)" 401
say "동기용 카드 로그인 요구" "$(code -H "Host: $host:8443" http://127.0.0.1:8750/data/exams.json)" 401
say "동기용 MCP 로그인 요구" "$(code -X POST -H "Host: $host:8443" http://127.0.0.1:8750/mcp)" 401
say "동기용 프로필 화면" "$(code -H "Host: $host:8443" http://127.0.0.1:8750/profiles)" 200
say "동기용 카드 화면 연결" "$(grep -c -e '<html lang="ko">' -e '<a id="home"' ~/dashboards/gichul-cards/index.html)" 2
at=(--resolve "$host:707:$(tailscale ip -4 | head -1)" -H 'X-Profile: main')
say "Tailscale 주소: 플래너" "$(code "${at[@]}" https://$host:707/study/)" 200
say "Tailscale 주소: 기출 카드" "$(code "${at[@]}" https://$host:707/cards/)" 200
echo "최근 백업: $(ls -1 ~/dashboards-backup/*.tar.gz 2>/dev/null | tail -1 | xargs -r basename)"
echo "여유 메모리: $(free -m | awk 'NR==2{print $7}')MB, 디스크: $(df -h / | awk 'NR==2{print $4}')"
exit $bad
