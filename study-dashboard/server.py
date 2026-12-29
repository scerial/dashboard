import argparse
import asyncio
import hashlib
import json
import os
import re
import time
from pathlib import Path

from aiohttp import web

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
WHO = re.compile(r'[a-z0-9]{1,20}')
SID = re.compile(r'[a-z0-9]{8,40}')
DAY = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
DAY_PATH = re.compile(r'/api/day/([0-9]{4}-[0-9]{2}-[0-9]{2})')
SESSION_PATH = re.compile(r'/api/session/(claim|wait|release)')
PREFIX = re.compile(r'/[a-z0-9-]+')
HOLD_FOR = 25
GONE_AFTER = 35
GRACE_FOR = 6
OK = {'state': 'ok'}
KICK = {'state': 'kick'}


def rev_of(file):
    try:
        return hashlib.sha256(file.read_bytes()).hexdigest()[:16]
    except FileNotFoundError:
        return ''


def answer(held, data):
    if held and not held.done():
        held.set_result(data)


def no_constant(name):
    raise ValueError(name)


class Room:
    def __init__(self, who):
        self.dir = DATA if who == 'main' else DATA / 'profiles' / who
        self.id = ''
        self.seen = 0.0
        self.hold = None
        self.until = 0.0
        self.day = ''
        self.next_id = ''
        self.next_hold = None
        self.next_until = 0.0
        self.lost = {}
        self.mine = {}

    def file(self, day):
        return self.dir / (day + '.json')

    def out(self, sid):
        at = self.lost.get(sid)
        return {'state': 'out', 'ago': int((time.monotonic() - at) * 1000) if at is not None else 0}

    def ok(self):
        return {'state': 'ok', 'day': self.day, 'rev': rev_of(self.file(self.day)) if self.day else ''}

    def grant(self, sid):
        if self.id and self.id != sid:
            if len(self.lost) > 50:
                self.lost.clear()
            self.lost[self.id] = time.monotonic()
            answer(self.hold, self.out(self.id))
            self.hold = None
        if self.id != sid:
            self.mine.clear()
            self.day = ''
        self.lost.pop(sid, None)
        self.id = sid
        self.seen = time.monotonic()

    def drop_next(self):
        answer(self.next_hold, {'state': 'out', 'ago': 0})
        self.next_id = ''
        self.next_hold = None

    def grant_next(self):
        if not self.next_id:
            return
        sid, held = self.next_id, self.next_hold
        self.next_id = ''
        self.next_hold = None
        self.grant(sid)
        answer(held, OK)

    def release(self, sid):
        if self.next_id == sid:
            self.drop_next()
        if self.id == sid:
            answer(self.hold, {'state': 'out', 'ago': 0})
            self.hold = None
            self.id = ''
            self.grant_next()

    def sweep(self):
        now = time.monotonic()
        if self.next_id and now > self.next_until:
            self.grant_next()
        if self.hold and now > self.until:
            answer(self.hold, self.ok())
            self.hold = None

    def claim(self, sid):
        if self.next_id:
            self.drop_next()
        if not self.id or self.id == sid or time.monotonic() - self.seen > GONE_AFTER:
            self.grant(sid)
            return OK
        self.next_id = sid
        self.next_hold = asyncio.get_running_loop().create_future()
        self.next_until = time.monotonic() + GRACE_FOR
        answer(self.hold, KICK)
        self.hold = None
        return self.next_hold

    def wait(self, sid, day):
        if not self.id:
            self.grant(sid)
        if self.id != sid:
            return self.out(sid)
        self.seen = time.monotonic()
        self.day = day if DAY.fullmatch(day) else ''
        answer(self.hold, OK)
        self.hold = None
        if self.next_id:
            return KICK
        self.hold = asyncio.get_running_loop().create_future()
        self.until = time.monotonic() + HOLD_FOR
        return self.hold

    def write(self, file, text):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = file.with_name(file.name + '.tmp')
        with open(tmp, 'wb') as f:
            f.write(text.encode('utf-8'))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, file)
        rev = rev_of(file)
        self.mine[file.name] = rev
        return rev


def send(code, data, rev=''):
    headers = {'Cache-Control': 'no-store'}
    if rev:
        headers['X-Rev'] = rev
    return web.json_response(data, status=code, headers=headers)


def send_text(text, kind, rev=''):
    headers = {'Cache-Control': 'no-store'}
    if rev:
        headers['X-Rev'] = rev
    return web.Response(text=text, content_type=kind, charset='utf-8', headers=headers)


def home(request, who, named):
    page = (ROOT / 'index.html').read_text(encoding='utf-8-sig')
    prefix = request.headers.get('X-Forwarded-Prefix', '')
    if named and PREFIX.fullmatch(prefix):
        page = page.replace('<html lang="ko">', f'<html lang="ko" data-profile="{who}" data-home="{prefix}/">', 1)
    return send_text(page, 'text/html')


def days(room):
    names = [p.stem for p in room.dir.glob('*.json')] if room.dir.is_dir() else []
    return send(200, sorted((n for n in names if DAY.fullmatch(n)), reverse=True))


async def session(request, room, what, foreign):
    sid = request.query.get('id', '')
    if foreign:
        return send(403, {'error': 'origin'})
    if not SID.fullmatch(sid):
        return send(400, {'error': 'id'})
    if what == 'release':
        room.release(sid)
        return send(200, OK)
    got = room.claim(sid) if what == 'claim' else room.wait(sid, request.query.get('day', ''))
    return send(200, await got if isinstance(got, asyncio.Future) else got)


def read_day(room, day):
    file = room.file(day)
    try:
        raw = file.read_bytes()
    except FileNotFoundError:
        return send(404, {'error': 'not found'})
    return send_text(raw.decode('utf-8-sig'), 'application/json', hashlib.sha256(raw).hexdigest()[:16])


async def save_day(request, room, day, foreign):
    raw = await request.read()
    file = room.file(day)
    sid = request.headers.get('X-Session', '')
    last = request.headers.get('X-Release') == '1'
    want = request.headers.get('X-Rev', '')
    if foreign:
        return send(403, {'error': 'origin'})
    if not room.id and not last and SID.fullmatch(sid) and sid not in room.lost:
        room.grant(sid)
    if not sid or room.id != sid:
        return send(409, {'error': 'session'})
    try:
        text = raw.decode('utf-8-sig')
        if not isinstance(json.loads(text, parse_constant=no_constant), dict):
            raise ValueError
    except ValueError:
        return send(400, {'error': 'json'})
    rev = rev_of(file)
    if want != '*' and want != rev and not (rev and room.mine.get(file.name) == rev):
        if last:
            room.release(sid)
        return send(409, {'error': 'rev'})
    room.seen = time.monotonic()
    rev = room.write(file, text)
    if last:
        room.release(sid)
    return send(200, {'ok': True, 'rev': rev}, rev)


async def entry(request):
    port = request.app['port']
    hosts = {f'localhost:{port}', f'127.0.0.1:{port}'}
    if request.host.lower() not in hosts:
        return send(421, {'error': 'host'})
    path, method = request.path, request.method
    origin = request.headers.get('Origin')
    foreign = bool(origin) and origin.lower() not in {'http://' + h for h in hosts}
    named = request.headers.get('X-Profile', '')
    who = named or 'main'
    if not WHO.fullmatch(who):
        return send(400, {'error': 'profile'})
    room = request.app['rooms'].get(who)
    if room is None:
        room = request.app['rooms'][who] = Room(who)
    if method == 'GET' and path == '/':
        return home(request, who, named)
    if method == 'GET' and path == '/api/ping':
        return send(200, {'app': 'study-dashboard'})
    if method == 'GET' and path == '/api/days':
        return days(room)
    hit = SESSION_PATH.fullmatch(path)
    if hit and method == 'POST':
        return await session(request, room, hit[1], foreign)
    hit = DAY_PATH.fullmatch(path)
    if hit:
        if method == 'GET':
            return read_day(room, hit[1])
        if method == 'PUT':
            return await save_day(request, room, hit[1], foreign)
        return send(405, {'error': 'method'})
    return send(404, {'error': 'not found'})


async def sweeper(app):
    async def loop():
        while True:
            await asyncio.sleep(0.5)
            for room in list(app['rooms'].values()):
                room.sweep()
    task = asyncio.create_task(loop())
    yield
    task.cancel()


async def let_go(app):
    for room in app['rooms'].values():
        answer(room.hold, room.ok())


def build(port):
    app = web.Application(client_max_size=16 * 1024 * 1024)
    app['port'] = port
    app['rooms'] = {}
    app.router.add_route('*', '/{path:.*}', entry)
    app.cleanup_ctx.append(sweeper)
    app.on_shutdown.append(let_go)
    return app


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8722)
    args = ap.parse_args()
    DATA.mkdir(exist_ok=True)
    web.run_app(build(args.port), host='127.0.0.1', port=args.port, access_log=None, shutdown_timeout=3)


if __name__ == '__main__':
    main()
