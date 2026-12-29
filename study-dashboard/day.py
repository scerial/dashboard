import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

DATA = Path(__file__).resolve().parent / 'data'
KEEP = Path.home() / 'dashboards-backup' / 'edits'
USAGE = 'day.py list | show DATE | new DATE < FILE | replace DATE REV < FILE'


def stop(text):
    raise SystemExit('실패: ' + text)


def rev_of(raw):
    return hashlib.sha256(raw).hexdigest()[:16]


def check(data, day):
    if not isinstance(data, dict) or data.get('date') != day:
        stop(f'date가 {day}이어야 합니다')
    if not isinstance(data.get('blocks'), list) or not isinstance(data.get('wrong'), list) or not isinstance(data.get('note'), str):
        stop('blocks와 wrong은 목록, note는 글자여야 합니다')
    for i, b in enumerate(data['blocks'], 1):
        if not isinstance(b, dict) or not isinstance(b.get('title'), str) or not isinstance(b.get('items'), list):
            stop(f'{i}번째 블록의 title과 items를 확인하십시오')
        if isinstance(b.get('min'), bool) or not isinstance(b.get('min'), (int, float)) or not 0 <= b['min'] <= 1440:
            stop(f'{i}번째 블록의 min은 0~1440 사이의 분이어야 합니다')
        if isinstance(b.get('spent', 0), bool) or not isinstance(b.get('spent', 0), (int, float)):
            stop(f'{i}번째 블록의 spent는 초 단위 숫자여야 합니다')
        if not all(isinstance(x, dict) and isinstance(x.get('t'), str) and isinstance(x.get('done'), bool) for x in b['items']):
            stop(f'{i}번째 블록의 items에는 t와 done이 있어야 합니다')
        if b.get('score') is not None and not isinstance(b['score'], dict):
            stop(f'{i}번째 블록의 score는 null이거나 right, total이어야 합니다')
        for k in ('start', 'end'):
            if k in b and not re.fullmatch(r'([01][0-9]|2[0-3]):[0-5][0-9]', str(b[k])):
                stop(f'{i}번째 블록의 {k}는 HH:MM이어야 합니다')
        if ('start' in b) != ('end' in b):
            stop(f'{i}번째 블록은 start와 end를 함께 적어야 합니다')
        if 'mode' in b and b['mode'] not in ('start-length', 'length-end', 'start-end'):
            stop(f'{i}번째 블록의 mode를 확인하십시오')
    return json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def read_new(day):
    try:
        data = json.loads(sys.stdin.buffer.read().decode('utf-8-sig'))
    except ValueError as e:
        stop(f'JSON이 올바르지 않습니다: {e}')
    return check(data, day)


def timers(data):
    blocks = [b for b in data.get('blocks', []) if isinstance(b, dict)]
    return sum(b.get('spent') or 0 for b in blocks), sum(len(b.get('log') or []) for b in blocks)


def create(day, raw):
    DATA.mkdir(exist_ok=True)
    put(DATA / (day + '.json'), raw, True)
    return rev_of(raw)


def replace(day, rev, raw):
    file = DATA / (day + '.json')
    if not file.exists():
        stop('저장 기록 없음')
    old = file.read_bytes()
    if rev_of(old) != rev:
        stop('그사이 파일이 바뀌었습니다. 다시 읽고 시도하십시오')
    was, now = timers(json.loads(old.decode('utf-8-sig'))), timers(json.loads(raw))
    if now[0] < was[0] or now[1] < was[1]:
        stop('타이머 기록(spent, log)이 줄었습니다. 읽은 내용을 그대로 두고 필요한 부분만 고치십시오')
    KEEP.mkdir(parents=True, exist_ok=True)
    (KEEP / f'{day}.{time.strftime("%Y%m%d-%H%M%S")}.{rev[:6]}.json').write_bytes(old)
    put(file, raw, False)
    return rev_of(raw)


def put(file, raw, fresh):
    tmp = file.with_name(f'{file.name}.{os.getpid()}.tmp')
    try:
        with open(tmp, 'xb') as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        if fresh:
            os.link(tmp, file)
        else:
            os.replace(tmp, file)
    except FileExistsError:
        stop('이미 있는 날짜입니다. 덮어쓰지 않았습니다')
    finally:
        tmp.unlink(missing_ok=True)


def main():
    args = sys.argv[1:]
    if args == ['list']:
        for f in sorted(DATA.glob('????-??-??.json')):
            print(f.stem, f.stat().st_size, rev_of(f.read_bytes()))
        return
    if len(args) < 2 or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', args[1]):
        stop(USAGE)
    what, day, file = args[0], args[1], DATA / (args[1] + '.json')
    if what == 'show' and len(args) == 2:
        if not file.exists():
            stop('저장 기록 없음')
        raw = file.read_bytes()
        print('REV', rev_of(raw))
        print(raw.decode('utf-8-sig'))
    elif what == 'new' and len(args) == 2:
        print('만듦', day, 'REV', create(day, read_new(day)))
    elif what == 'replace' and len(args) == 3:
        print('바꿈', day, 'REV', replace(day, args[2], read_new(day)))
    else:
        stop(USAGE)


if __name__ == '__main__':
    main()
