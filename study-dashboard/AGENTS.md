# 플래너: 에이전트 공유 문서

플래너를 쓰는 에이전트가 작업 전에 읽는 문서. 커넥터의 `planner_guide`가 이 파일을 그대로 보여 준다. 시험 정보나 전달 사항처럼 개인적인 내용은 배포한 곳의 사본에만 적는다.

## 기록 읽기와 저장

`data` 파일은 직접 쓰지 않고 `day.py`로 저장한다. 형식을 확인하고, 이미 있는 날짜를 실수로 덮어쓰지 않는다.

```bash
cd ~/dashboards/study-dashboard
python3 day.py list
python3 day.py show 2030-01-01
python3 day.py new 2030-01-02 <<'JSON'
{"date":"2030-01-02","blocks":[{"title":"블록 이름","min":60,"spent":0,"score":{"right":"","total":""},"items":[{"t":"할 일","done":false}]}],"wrong":[],"note":""}
JSON
```

- `new`는 파일이 없는 날짜만 만든다. 이미 있으면 실패하고 아무것도 바꾸지 않는다.
- 사용자가 기존 날짜를 고쳐 달라고 요청했을 때만 `python3 day.py replace 날짜 REV`를 쓴다. `REV`는 `show`의 첫 줄에 나오는 값이고, 그사이 파일이 바뀌었으면 실패한다. 이전 내용은 `~/dashboards-backup/edits/`에 남는다.
- 열려 있는 화면은 25초 안에 바뀐 파일을 다시 읽는다. 사용자가 고치던 내용이 있으면 덮어쓰지 않고 묻는다.
- 서버 시계가 UTC면 오늘 날짜는 `TZ=Asia/Seoul date`로 확인하고, 새벽 4시 전이면 전날로 본다.
- `spent`와 `log`는 실제 타이머 기록이다. `replace`는 이 값이 줄면 저장하지 않는다.
- 이 폴더 밖의 파일은 건드리지 않는다.
- 대화에 `planner_`로 시작하는 커넥터 도구가 있으면 SSH와 `day.py` 대신 그것을 쓴다. 커넥터로는 하루 기록만 다룰 수 있고 이 문서는 고칠 수 없다.

## 기록 파일 구조

| 필드 | 뜻 |
|---|---|
| `date` | 날짜. 하루는 시간표와 같이 새벽 4시부터 다음 날 새벽 4시까지다. 26일 새벽 1시에 한 공부는 25일 기록이다 |
| `blocks[].title` | 블록 이름 |
| `blocks[].min` | 목표 시간(분) |
| `blocks[].spent` | 실제 시간(초) |
| `blocks[].items[]` | `t` 할 일, `done` 완료 여부 |
| `blocks[].score` | `right` 맞은 수, `total` 푼 수(문자열). 점수 칸이 없으면 `null` |
| `blocks[].type` | `"break"`이면 쉬는 시간. 공부 블록에는 이 항목이 없다. 쉬는 시간의 `items`는 `[]`, `score`는 `null` |
| `blocks[].start`, `blocks[].end` | 예정 시작·종료 시각(`"HH:MM"`, 24시간). 정하지 않았으면 두 항목 모두 없다. 종료가 시작보다 이르면 다음 날이다 |
| `blocks[].mode` | 시간을 정한 방식: `"start-length"`, `"length-end"`, `"start-end"`. 시각이 있을 때만 있고, `min`은 항상 길이와 같다 |
| `blocks[].log[]` | 실제 타이머 기록. `s` 시작, `e` 종료(현지 시각 `"YYYY-MM-DDTHH:MM:SS"`). 실제 달력 날짜라서 자정부터 4시까지는 `date`보다 하루 뒤로 적힌다. 기록이 없으면 `[]`이거나 항목이 없다 |
| `blocks[].moved` | 다른 날로 넘긴 블록의 새 날짜(`"YYYY-MM-DD"`). 넘긴 블록은 그날의 완료율과 남은 시간에서 뺀다 |
| `exam` | 시험일(`"YYYY-MM-DD"`). 사용자가 입력했을 때만 있다 |
| `wrong[]` | `q` 문제/단원, `cause` 개념·공식·계산·시간, `point` 핵심 포인트 |
| `note` | 메모 |
| `savedAt` | 저장 시각(UTC). 한국 시간은 +9시간 |

새 날짜 파일의 예:

```json
{"date":"2030-01-02","blocks":[{"title":"블록 이름","min":60,"spent":0,"score":{"right":"","total":""},"items":[{"t":"할 일","done":false}]}],"wrong":[],"note":""}
```

## 공통 규칙

- 이미 있는 `data` 파일은 고치거나 지우지 않는다. 사용자가 그 날짜를 고쳐 달라고 했을 때만 고친다.
- 파일이 없으면 "저장 기록 없음"이라고만 한다. 공부를 안 했다고 단정하지 않는다.
- 화면과 서버는 사용자가 요청할 때만 고친다. 코드에 주석을 넣지 않는다.
