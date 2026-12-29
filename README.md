# dashboard

개인 서버에서 돌리는 공부용 웹앱 모음. 작은 리눅스 VPS 한 대에서 돌아가고, 바깥 연결은 Tailscale이 맡는다.

| 폴더 | 내용 | 포트 |
|---|---|---|
| `study-dashboard` | 플래너. 하루 계획, 타이머, 시간표, 오답 기록 | 8722 |
| `gichul-cards` | 기출문제 카드. 밀어서 분류하고, 열람 모드로 넘겨 본다 | 8730 |
| `gateway` | 두 앱을 한 주소로 묶고 프로필을 나누는 리버스 프록시 | 8707 |
| `connector` | AI 에이전트용 플래너 MCP 서버 | 8740, 8741 |
| `cards-friends` | 초대받은 사람용 기출 카드와 MCP 서버 | 8750 |
| `deploy` | systemd 서비스, 백업, 점검, 임시 사본 시험 스크립트 | |
| `docs/HISTORY.md` | 작업 기록 | |

## 들어 있지 않은 것

문제와 해설, 풀이 기록, 공부 기록, 계정과 프로필, 비밀번호와 토큰, 실제 서버 주소는 넣지 않았다. 문제 데이터가 없으면 기출 카드는 켜지기만 하고 카드가 나오지 않는다. 형식은 `gichul-cards/README.md`를 따른다.

## 필요한 것

- Python 3.12 이상, `aiohttp` 3.13
- systemd가 있는 리눅스
- Tailscale. 접속자 확인과 HTTPS를 맡는다.

## 설치

```bash
git clone https://github.com/scerial/dashboard ~/dashboards
cd ~/dashboards
pip install --user aiohttp
cp deploy/*.sh .
cp gateway/apps.example.json gateway/apps.json
mkdir -p study-dashboard/data gichul-cards/data gichul-cards/state cards-friends/private cards-friends/state ~/.config/systemd/user
cp deploy/systemd/* ~/.config/systemd/user/
```

1. `dashboards.example.ts.net`을 본인 주소로 바꾼다. `check.sh`, `cards-friends/people.py`, `~/.config/systemd/user/dash-connector.service`에 있다.
2. `gateway/apps.json`의 `allow`에 본인 Tailscale 로그인 이름을 적는다.
3. 서비스를 켠다.
   ```bash
   loginctl enable-linger
   systemctl --user daemon-reload
   systemctl --user enable --now dash-study dash-cards dash-gateway dash-backup.timer
   tailscale serve --bg --https=707 http://127.0.0.1:8707
   ```
4. 커넥터와 초대용 사이트는 필요할 때만 켠다. `cards-friends/README.md`를 먼저 읽는다.

## 보안에서 지킬 것

- 앱은 `127.0.0.1`에서만 듣게 둔다. 게이트웨이의 접속자 확인은 Tailscale이 붙이는 헤더에 기대므로, 8707이나 앱 포트를 인터넷에 직접 열면 누구나 기록을 볼 수 있다.
- 인터넷에 열 수 있게 만든 것은 `connector`(8740)와 `cards-friends`(8750)뿐이다.
- 기록과 비밀 값이 있는 폴더는 `.gitignore`에 있다. 커밋하기 전에 `git status`로 확인한다.

## 외부 코드

`gichul-cards/ui/katex`는 KaTeX(MIT)이며 라이선스 파일이 함께 있다.
