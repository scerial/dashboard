# 동기용 기출 카드

동기에게 공개하는 기출 카드와 MCP 서버. 문제와 화면은 `../gichul-cards`를 그대로 읽으므로, 그쪽에 회차를 추가하거나 화면을 고치면 여기에도 바로 반영된다. 기록만 따로 저장한다.

| 항목 | 내용 |
|---|---|
| 서비스 | `dash-cards-friends`, `127.0.0.1:8750` |
| 주소 | https://dashboards.example.ts.net:8443/ |
| MCP 주소 | https://dashboards.example.ts.net:8443/mcp |
| `server.py` | 프로필, 로그인, 카드 앱 |
| `agents.py` | MCP 서버, OAuth 승인, 연결 키 |
| `cards.py`, `common.py` | 문제와 분류 읽고 쓰기, 공통 응답 |
| `door.html`, `agents.html` | 프로필 선택 화면, 에이전트 연결 화면 |
| `private/invites.json` | 아직 안 쓴 초대 코드의 해시. 14일 뒤 만료 |
| `private/members.json` | 프로필 이름, 아이디, 색, 비밀번호 해시(scrypt) |
| `private/sessions.json` | 기기별로 쓴 프로필. 프로필마다 10대, 90일 동안 안 쓰면 풀린다 |
| `private/links.json` | 연결된 에이전트와 연결 키의 해시 |
| `state/<id>/<회차>.json` | 사람별 카드 분류. 요청 없이 읽거나 고치지 않는다 |

## 사람 관리

```bash
cd ~/dashboards/cards-friends
python3 people.py list
python3 people.py invite 4
python3 people.py cancel
python3 people.py reset 아이디
python3 people.py remove 아이디
```

- 초대 코드에는 누구 것인지 적혀 있지 않다. 링크 하나로 누구든 프로필 하나를 만들 수 있고, 만들면 코드가 없어진다. 링크는 만들 때 한 번만 보인다.
- `cancel`은 안 쓴 코드를 모두 없앤다.
- `reset`은 임시 비밀번호를 만들고 그 프로필의 기기와 에이전트를 모두 끊는다. 기록은 남는다.
- `remove`는 바로 접속을 끊는다. 기록은 `state`에 남는다. 어느 명령이든 다시 켤 필요는 없다.

## 화면

- 프로필 선택 화면에는 그 기기에서 쓴 프로필만 나온다. 인터넷에 여는 주소라서 전체 이름을 보여 주지 않는다.
- 비밀번호는 아이디마다 5번, IP마다 15번 틀리면 10분 동안 막힌다.

## MCP

- 특정 회사에 맞춘 부분이 없다. 규격 2026-07-28과 그 이전의 2025-11-25, 2025-06-18, 2025-03-26을 모두 받는다.
- 로그인 연결은 OAuth(PKCE)다. 프로그램 등록은 메타데이터 문서(CIMD)와 동적 등록(DCR)을 모두 받는다. 돌아갈 주소는 https, 이 기기(localhost), 앱 주소만 허용한다.
- 로그인 연결이 안 되는 프로그램은 화면에서 만든 연결 키를 `Authorization: Bearer` 헤더로 보낸다. 180일 동안 쓸 수 있다.
- 도구: `cards_list_exams`, `cards_search`, `cards_get_question`, `cards_progress`, `cards_mark`. 쓰기는 `cards_mark` 하나이며 본인 분류만 바꾼다. 연결마다 1분에 90번까지 부를 수 있다.

## 지킬 것

- 사용자의 답안(`attempt.json`)과 `../gichul-cards/state`는 내보내지 않는다. 서비스는 그 `state`를 볼 수 없게 격리돼 있다.
- `../gichul-cards/index.html`의 `<html lang="ko">`와 `<a id="home">`을 바꾸면 `server.py`의 `home`도 맞춰야 한다. 못 찾으면 동기 화면에 "잠시 쓸 수 없습니다"가 나온다.
- 파일을 추가하면 서비스 파일의 `BindReadOnlyPaths`에도 적는다.
- 공개를 끄려면 `tailscale funnel --https=8443 off`를 실행한다.
