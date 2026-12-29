import contextlib
import fcntl
import hashlib
import json
import os
import re
import secrets
import sys
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PRIVATE = ROOT / 'private'
MEMBERS = PRIVATE / 'members.json'
SESSIONS = PRIVATE / 'sessions.json'
INVITES = PRIVATE / 'invites.json'
SITE = 'https://dashboards.example.ts.net:8443/'
LETTERS = 'abcdefghjkmnpqrstuvwxyz23456789'
LOGIN = re.compile(r'[a-z0-9][a-z0-9_]{3,19}')
INVITE_FOR = 14 * 86400
WEAK = {'password', 'qwerty', 'asdf', '1234', 'iloveyou', 'soonchunhyang', 'admin'}
USAGE = 'people.py list | invite [개수] | cancel | reset 아이디 | remove 아이디'


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def tidy(code):
    return ''.join(c for c in code.lower() if c in LETTERS)


def load(path, empty):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return empty


def save(path, data):
    path.parent.mkdir(mode=0o700, exist_ok=True)
    tmp = path.with_suffix(f'.{os.getpid()}.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


@contextlib.contextmanager
def alone():
    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    with open(PRIVATE / 'lock', 'w') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def scramble(password, salt):
    return hashlib.scrypt(unicodedata.normalize('NFC', password).encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32).hex()


def lock_with(password):
    salt = secrets.token_hex(16)
    return {'salt': salt, 'hash': scramble(password, salt), 'stamp': secrets.token_hex(6)}


def password_problem(password, login):
    low = password.lower()
    if not 10 <= len(password) <= 128:
        return '비밀번호는 10자 이상으로 정해 주세요.'
    if login in low or any(w in low for w in WEAK) or len(set(low)) < 5:
        return '추측하기 쉬운 비밀번호입니다. 아이디나 흔한 단어를 빼고 다시 정해 주세요.'
    return ''


def fresh(invites):
    return [x for x in invites if x['until'] > time.time()]


def make_code(groups, size):
    return '-'.join(''.join(secrets.choice(LETTERS) for _ in range(size)) for _ in range(groups))


def main():
    args = sys.argv[1:]
    what, rest = (args[0], args[1:]) if args else ('', [])
    if what == 'list' and not rest:
        members, invites = load(MEMBERS, []), fresh(load(INVITES, []))
        for m in members:
            print(m['login'], '|', m['name'], '| 개설', time.strftime('%Y-%m-%d', time.gmtime(m['since'] + 32400)), '|', m['id'])
        print(f'프로필 {len(members)}개, 아직 안 쓴 초대 코드 {len(invites)}개')
    elif what == 'invite' and len(rest) < 2:
        count = int(rest[0]) if rest and rest[0].isdigit() else 1
        if not 1 <= count <= 10:
            raise SystemExit('한 번에 1~10개까지 만들 수 있습니다')
        codes = [make_code(3, 4) for _ in range(count)]
        with alone():
            save(INVITES, fresh(load(INVITES, [])) + [{'code': digest(tidy(c)), 'until': int(time.time()) + INVITE_FOR} for c in codes])
        print('한 링크로 프로필 하나를 만들 수 있습니다. 14일 뒤에 만료되고, 이 화면에서만 보입니다.')
        for c in codes:
            print(SITE + '#' + c)
    elif what == 'cancel' and not rest:
        with alone():
            save(INVITES, [])
        print('안 쓴 초대 코드를 모두 없앴습니다.')
    elif what in ('reset', 'remove') and len(rest) == 1:
        password = make_code(4, 4)
        with alone():
            members = load(MEMBERS, [])
            mine = next((m for m in members if m['login'] == rest[0]), None)
            if not mine:
                raise SystemExit('없는 아이디입니다')
            if what == 'reset':
                mine.update(lock_with(password))
            save(MEMBERS, members if what == 'reset' else [m for m in members if m is not mine])
        if what == 'reset':
            print(f'{mine["name"]}님의 임시 비밀번호: {password}\n모든 기기에서 로그아웃됐습니다. 들어간 뒤 바꾸라고 전해 주십시오.')
        else:
            print(f'{mine["name"]}님의 접속을 끊었습니다. 기록은 state/{mine["id"]}에 남아 있습니다.')
    else:
        raise SystemExit(USAGE)


if __name__ == '__main__':
    main()
