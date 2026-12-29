import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import quote

from aiohttp import web

HERE = Path(__file__).resolve().parent
COOKIE = 'gw_session'
OLD_COOKIE = 'gw_profile'
HEADER = 'X-Profile'
BASE = 'main'
LIMIT = 8
KEEP = 30 * 86400
EDIT = 600
ARRIVE = 15
PASS_MIN, PASS_MAX = 4, 64
ID_RE = re.compile(r'^[a-z0-9]{1,20}$')
COLORS = ('#2f6fc2', '#c8590b', '#7a55c7', '#0f7d74', '#b93d62', '#55702a')
FACE = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" fill="{}"/>'
    '<g fill="#fff"><circle cx="35" cy="43" r="5.5"/><circle cx="65" cy="43" r="5.5"/></g>'
    '<path d="M32 59Q50 76 68 59" fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round"/></svg>'
)


class Bad(Exception):
    def __init__(self, status, text):
        super().__init__(text)
        self.status = status
        self.text = text


def digest(text, salt):
    return hashlib.scrypt(text.encode('utf-8'), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32).hex()


async def seal(text):
    if not isinstance(text, str) or not PASS_MIN <= len(text) <= PASS_MAX:
        raise Bad(400, f'암호를 {PASS_MIN}자에서 {PASS_MAX}자 사이로 입력해 주세요.')
    salt = secrets.token_hex(16)
    return {'salt': salt, 'hash': await asyncio.to_thread(digest, text, salt)}


def lock_of(p):
    lock = p.get('lock')
    if lock is None:
        return {}
    bytes.fromhex(lock['salt']), bytes.fromhex(lock['hash'])
    return {'lock': {'salt': lock['salt'], 'hash': lock['hash']}}


class Sessions:
    def __init__(self, folder, hours):
        self.path = folder / 'sessions.json'
        self.hours = hours
        self.saved = 0
        self.rows = {}
        try:
            for key, s in json.loads(self.path.read_text(encoding='utf-8')).items():
                self.rows[key] = {'current': s['current'], 'seen': float(s['seen']), 'open': set(s['open']), 'edit': {}, 'home': 0}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.rows = {}

    def alive(self, s):
        return time.time() - s['seen'] < self.hours() * 3600

    def get(self, request):
        s = self.rows.get(self.key(request.cookies.get(COOKIE, '')))
        return s if s and self.alive(s) else None

    def key(self, token):
        return hashlib.sha256(token.encode('utf-8')).hexdigest()

    def make(self):
        token = secrets.token_urlsafe(32)
        s = self.rows[self.key(token)] = {'current': None, 'seen': time.time(), 'open': set(), 'edit': {}, 'home': 0}
        return token, s

    def touch(self, s):
        s['seen'] = time.time()
        if s['seen'] - self.saved > 300:
            self.save()

    def save(self):
        self.saved = time.time()
        self.rows = {k: s for k, s in self.rows.items() if self.alive(s)}
        data = {k: {'current': s['current'], 'seen': s['seen'], 'open': sorted(s['open'])} for k, s in self.rows.items()}
        tmp = self.path.with_suffix('.tmp')
        try:
            tmp.write_text(json.dumps(data), encoding='utf-8')
            os.replace(tmp, self.path)
        except OSError:
            pass

    def revoke(self, pid, keep):
        for s in self.rows.values():
            if s is not keep:
                s['open'].discard(pid)
                s['edit'].pop(pid, None)


class Profiles:
    def __init__(self, folder):
        self.path = folder / 'profiles.json'
        self.photos = folder / 'profiles'
        self.stamp = None
        self.rows = [{'id': BASE, 'name': '나', 'color': 0}]
        self.removed = []
        self.error = ''
        self.tries = {}
        self.checking = asyncio.Lock()

    def refresh(self):
        try:
            stamp = self.path.stat().st_mtime_ns
        except FileNotFoundError:
            return
        except OSError as e:
            self.error = str(e)
            return
        if stamp == self.stamp:
            return
        self.stamp = stamp
        try:
            data = json.loads(self.path.read_text(encoding='utf-8-sig'))
            rows = [{'id': str(p['id']), 'name': str(p['name']), 'color': int(p.get('color', 0)) % len(COLORS), **lock_of(p)} for p in data['profiles']]
            ids = [p['id'] for p in rows]
            if BASE not in ids or len(set(ids)) != len(ids) or not all(ID_RE.match(i) for i in ids):
                raise ValueError('invalid, duplicate or missing id')
            removed = list(data.get('removed', []))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            self.error = str(e)
            return
        self.rows, self.removed, self.error = rows, removed, ''

    def save(self):
        if self.error:
            raise Bad(409, 'profiles.json을 읽지 못해 바꾸지 않았습니다. 파일을 먼저 고쳐 주세요.')
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps({'profiles': self.rows, 'removed': self.removed}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        os.replace(tmp, self.path)
        self.stamp = self.path.stat().st_mtime_ns

    async def verify(self, p, text):
        if 'lock' not in p:
            return
        if not isinstance(text, str) or not text:
            raise Bad(403, '암호를 입력해 주세요.')
        async with self.checking:
            count, until = self.tries.get(p['id'], (0, 0))
            wait = until - time.time()
            if wait > 0:
                raise Bad(429, f'여러 번 틀려서 잠시 막았습니다. {int(wait) + 1}초 뒤에 다시 입력해 주세요.')
            got = await asyncio.to_thread(digest, text[:PASS_MAX + 1], p['lock']['salt'])
            if hmac.compare_digest(got, p['lock']['hash']):
                self.tries.pop(p['id'], None)
                return
            count += 1
            self.tries[p['id']] = (count, time.time() + 30 * 2 ** min(count - 5, 5) if count >= 5 else 0)
        raise Bad(403, '암호가 맞지 않습니다. 다시 입력해 주세요.')

    def find(self, pid):
        return next((p for p in self.rows if p['id'] == pid), None)

    def photo(self, pid):
        return self.photos / (pid + '.jpg')

    def view(self, p):
        try:
            v = str(self.photo(p['id']).stat().st_mtime_ns)
            has = True
        except OSError:
            v, has = 'c' + str(p['color']), False
        return {**{k: v for k, v in p.items() if k != 'lock'}, 'locked': 'lock' in p, 'photo': has, 'base': p['id'] == BASE, 'avatar': f'/_gw/avatar/{p["id"]}?v={v}'}


def current(request):
    profiles, s = request.app['profiles'], request.app['sessions'].get(request)
    sent = request.headers.get(HEADER)
    p = profiles.find(s and s['current'] if sent is None else sent)
    if p and 'lock' in p and not (s and p['id'] in s['open']):
        return None
    return p


def touch(request):
    s = request.app['sessions'].get(request)
    if s:
        request.app['sessions'].touch(s)


def arrived(request):
    if HEADER in request.headers or request.headers.get('Sec-Fetch-Site') == 'same-origin':
        return True
    s = request.app['sessions'].get(request)
    return bool(s) and time.time() - s['home'] < ARRIVE


def navigating(request):
    if request.method not in ('GET', 'HEAD'):
        return False
    mode = request.headers.get('Sec-Fetch-Mode')
    return mode == 'navigate' if mode else 'text/html' in request.headers.get('Accept', '')


def ask(request):
    raw = request.rel_url.raw_path_qs
    return web.Response(status=302, headers={
        'Location': '/_gw/profiles' + ('' if raw == '/' else '?next=' + quote(raw, safe='/')),
        'Cache-Control': 'no-store',
    })


def missing():
    return web.json_response({'error': 'profile'}, status=401, headers={'Cache-Control': 'no-store'})


def reply(data, status=200):
    return web.json_response(data, status=status, headers={'Cache-Control': 'no-store'})


def clean(profiles, data, me=None):
    out = {}
    if 'name' in data or me is None:
        name = ' '.join(str(data.get('name') or '').split())
        if not 1 <= len(name) <= 20:
            raise Bad(400, '이름을 1자에서 20자 사이로 입력해 주세요.')
        if any(p['name'] == name and p is not me for p in profiles.rows):
            raise Bad(409, '같은 이름의 프로필이 이미 있습니다.')
        out['name'] = name
    if 'color' in data or me is None:
        color = data.get('color', 0)
        if type(color) is not int or not 0 <= color < len(COLORS):
            raise Bad(400, '색을 다시 골라 주세요.')
        out['color'] = color
    return out


def routes(same_origin):
    def handler(fn):
        async def run(request):
            if request.method not in ('GET', 'HEAD') and not same_origin(request):
                return reply({'error': '다른 사이트에서 보낸 요청이라 막았습니다.'}, 403)
            profiles = request.app['profiles']
            try:
                me = None
                if 'id' in request.match_info:
                    me = profiles.find(request.match_info['id'])
                    if me is None:
                        raise Bad(404, '없는 프로필입니다. 새로고침해 주세요.')
                return await fn(request, profiles, me)
            except Bad as e:
                return reply({'error': e.text}, e.status)
            except OSError as e:
                return reply({'error': '저장하지 못했습니다: ' + str(e)}, 500)
        return run

    async def body(request):
        try:
            data = await request.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise Bad(400, '요청을 읽지 못했습니다.')
        return data

    def editable(request, me):
        s = request.app['sessions'].get(request)
        if 'lock' in me and not (s and time.time() - s['edit'].get(me['id'], 0) < EDIT):
            raise Bad(403, '암호를 다시 확인해야 합니다. 창을 닫고 프로필을 다시 골라 주세요.')

    def grant(request, me, *, enter):
        sessions = request.app['sessions']
        s, token = sessions.get(request), None
        if s is None:
            token, s = sessions.make()
        if enter:
            s['current'], s['home'] = me['id'], time.time()
            s['open'].add(me['id'])
        else:
            s['edit'][me['id']] = time.time()
        s['seen'] = time.time()
        return s, token or request.cookies[COOKIE]

    def stamp(request, resp, token):
        resp.set_cookie(COOKIE, token, path='/', max_age=KEEP, samesite='Lax', httponly=True, secure=request.headers.get('X-Forwarded-Proto') == 'https')
        resp.del_cookie(OLD_COOKIE, path='/')
        return resp

    @handler
    async def picker(request, profiles, me):
        return web.Response(text=(HERE / 'profiles.html').read_text(encoding='utf-8'), content_type='text/html', charset='utf-8', headers={'Cache-Control': 'no-store'})

    @handler
    async def rows(request, profiles, me):
        now = current(request)
        return reply({
            'current': now and now['id'], 'limit': LIMIT, 'colors': COLORS, 'error': profiles.error,
            'profiles': [profiles.view(p) for p in profiles.rows],
        })

    @handler
    async def create(request, profiles, me):
        if len(profiles.rows) >= LIMIT:
            raise Bad(409, f'프로필은 {LIMIT}개까지 만들 수 있습니다.')
        data = await body(request)
        lock = {'lock': await seal(data['pass'])} if data.get('pass') is not None else {}
        p = {'id': 'p' + secrets.token_hex(4), **clean(profiles, data), **lock}
        profiles.rows.append(p)
        try:
            profiles.save()
        except (Bad, OSError):
            profiles.rows.remove(p)
            raise
        if not lock:
            return reply(profiles.view(p), 201)
        return stamp(request, reply(profiles.view(p), 201), grant(request, p, enter=False)[1])

    @handler
    async def change(request, profiles, me):
        editable(request, me)
        data = await body(request)
        lock = await seal(data['pass']) if data.get('pass') is not None else None
        me = profiles.find(me['id'])
        if me is None:
            raise Bad(404, '없는 프로필입니다. 새로고침해 주세요.')
        editable(request, me)
        old = dict(me)
        me.update(clean(profiles, data, me))
        if lock:
            me['lock'] = lock
        elif 'pass' in data:
            me.pop('lock', None)
        try:
            profiles.save()
        except (Bad, OSError):
            me.clear()
            me.update(old)
            raise
        if not lock:
            return reply(profiles.view(me))
        s, token = grant(request, me, enter=False)
        request.app['sessions'].revoke(me['id'], s)
        request.app['sessions'].save()
        return stamp(request, reply(profiles.view(me)), token)

    @handler
    async def remove(request, profiles, me):
        if me['id'] == BASE:
            raise Bad(409, '기본 프로필은 지울 수 없습니다.')
        editable(request, me)
        at = profiles.rows.index(me)
        profiles.rows.remove(me)
        profiles.removed.append(me)
        try:
            profiles.save()
        except (Bad, OSError):
            profiles.removed.remove(me)
            profiles.rows.insert(at, me)
            raise
        return reply({'ok': True})

    @handler
    async def put_photo(request, profiles, me):
        editable(request, me)
        try:
            data = await request.read()
        except web.HTTPRequestEntityTooLarge:
            raise Bad(413, '사진이 너무 큽니다.')
        if not data.startswith(b'\xff\xd8\xff'):
            raise Bad(400, '사진을 읽지 못했습니다. 다른 사진을 골라 주세요.')
        profiles.photos.mkdir(exist_ok=True)
        tmp = profiles.photo(me['id']).with_suffix('.tmp')
        tmp.write_bytes(data)
        os.replace(tmp, profiles.photo(me['id']))
        return reply(profiles.view(me))

    @handler
    async def drop_photo(request, profiles, me):
        editable(request, me)
        profiles.photo(me['id']).unlink(missing_ok=True)
        return reply(profiles.view(me))

    @handler
    async def select(request, profiles, me):
        await profiles.verify(me, (await body(request)).get('pass') if 'lock' in me else None)
        token = grant(request, me, enter=True)[1]
        request.app['sessions'].save()
        return stamp(request, reply(profiles.view(me)), token)

    @handler
    async def unlock(request, profiles, me):
        await profiles.verify(me, (await body(request)).get('pass') if 'lock' in me else None)
        return stamp(request, reply({'ok': True}), grant(request, me, enter=False)[1])

    @handler
    async def avatar(request, profiles, me):
        headers = {'Cache-Control': 'private, max-age=31536000, immutable' if 'v' in request.query else 'no-store', 'X-Content-Type-Options': 'nosniff'}
        try:
            return web.Response(body=profiles.photo(me['id']).read_bytes(), content_type='image/jpeg', headers=headers)
        except FileNotFoundError:
            return web.Response(text=FACE.format(COLORS[me['color']]), content_type='image/svg+xml', headers=headers)

    api = '/_gw/api/profiles'
    return [
        web.get('/_gw/profiles', picker),
        web.get('/_gw/avatar/{id}', avatar),
        web.get(api, rows),
        web.post(api, create),
        web.patch(api + '/{id}', change),
        web.delete(api + '/{id}', remove),
        web.put(api + '/{id}/photo', put_photo),
        web.delete(api + '/{id}/photo', drop_photo),
        web.post(api + '/{id}/select', select),
        web.post(api + '/{id}/unlock', unlock),
    ]
