import argparse
import asyncio
import collections
import html
import json
import logging
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web

import agents
import cards
import people
from cards import CARDS
from common import COLORS, Refused, face, from_here, html_page, ip_of, reply, text_of

ROOT = Path(__file__).resolve().parent
ICON = ROOT.parent / 'gateway' / 'icons' / 'cards.png'
COOKIE = '__Host-cards'
KEEP = 90 * 86400
DEVICES = 10
TRIES, WINDOW = 15, 600
DUMMY = secrets.token_hex(16)
FILES = re.compile(r'/(ui/(?:katex/)?[a-z]+(?:\.min)?\.(?:css|js)|data/exams\.json|data/[0-9]{4}-[0-9]{2}-[0-9]{2}/questions\.json|data/[0-9]{4}-[0-9]{2}-[0-9]{2}/img/[a-z0-9-]+\.png)')
MARKS = re.compile(r'/api/marks/([0-9]{4}-[0-9]{2}-[0-9]{2})(?:/([0-9]{1,3}))?')
KINDS = {'.css': 'text/css', '.js': 'text/javascript', '.json': 'application/json', '.png': 'image/png'}
SAFE = {
    'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY', 'Referrer-Policy': 'same-origin', 'X-Robots-Tag': 'noindex, nofollow',
    'Strict-Transport-Security': 'max-age=31536000', 'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
}
log = logging.getLogger('cards-friends')


class Door:
    def __init__(self):
        self.stamp = None
        self.members = {}
        self.devices = people.load(people.SESSIONS, {})
        self.fails = collections.OrderedDict()
        self.slow = asyncio.Lock()
        self.links = agents.Links()

    def refresh(self):
        try:
            stamp = people.MEMBERS.stat().st_mtime_ns
        except FileNotFoundError:
            stamp = 0
        if stamp != self.stamp:
            self.members = {m['id']: m for m in people.load(people.MEMBERS, [])}
            self.stamp = stamp

    def device(self, request):
        self.refresh()
        return self.devices.get(people.digest(request.cookies.get(COOKIE, '')))

    def opened(self, device, who):
        s, m = device and device['profiles'].get(who), self.members.get(who)
        return m if s and m and s['stamp'] == m['stamp'] and s['until'] > time.time() else None

    def member(self, request):
        device = self.device(request)
        m = device and self.opened(device, device['current'])
        if m:
            s = device['profiles'][m['id']]
            if s['until'] - time.time() < KEEP - 86400:
                s['until'] = time.time() + KEEP
                self.keep()
        return m or None

    def seen(self, request):
        device = self.device(request)
        rows = [(who, self.members.get(who)) for who in (device or {'profiles': {}})['profiles']]
        return [{'id': who, 'name': m['name'], 'color': COLORS[m['color']], 'open': bool(self.opened(device, who))} for who, m in rows if m]

    def keep(self):
        for key, d in list(self.devices.items()):
            d['profiles'] = {w: s for w, s in d['profiles'].items() if w in self.members and s['until'] > time.time() - KEEP}
            if not d['profiles']:
                del self.devices[key]
        people.save(people.SESSIONS, self.devices)

    def check(self, *keys):
        for key in keys:
            n, at = self.fails.get(key, (0, 0))
            most = 5 if key.startswith('id:') else TRIES
            if n >= most and time.time() - at < WINDOW:
                raise Refused(429, '여러 번 틀려서 잠시 막았습니다. 10분 뒤에 다시 시도해 주세요.')

    def miss(self, *keys):
        for key in keys:
            n, at = self.fails.pop(key, (0, 0))
            self.fails[key] = (n + 1 if time.time() - at < WINDOW else 1, time.time())
        while len(self.fails) > 5000:
            self.fails.popitem(last=False)

    async def right(self, member, password):
        async with self.slow:
            got = await asyncio.to_thread(people.scramble, password, member['salt'] if member else DUMMY)
        return bool(member) and secrets.compare_digest(got, member['hash'])

    def enter(self, request, member):
        device = self.device(request)
        others = sorted((k for k, d in self.devices.items() if d is not device and self.opened(d, member['id'])), key=lambda k: self.devices[k]['profiles'][member['id']]['until'])
        for k in others[:max(0, len(others) - DEVICES + 1)]:
            self.devices[k]['profiles'][member['id']]['until'] = 0
        old = device or {'profiles': {}}
        token = secrets.token_urlsafe(32)
        self.devices.pop(people.digest(request.cookies.get(COOKIE, '')), None)
        profiles = {**old['profiles'], member['id']: {'stamp': member['stamp'], 'until': time.time() + KEEP}}
        self.devices[people.digest(token)] = {'profiles': profiles, 'current': member['id']}
        self.keep()
        return token

    def coupon(self, code):
        mark = people.digest(people.tidy(code))
        return next((x for x in people.fresh(people.load(people.INVITES, [])) if secrets.compare_digest(x['code'], mark)), None)


def welcome(token, **more):
    resp = reply(200, {'ok': True, **more})
    if token:
        resp.set_cookie(COOKIE, token, path='/', max_age=400 * 86400, secure=True, httponly=True, samesite='Lax')
    return resp


async def do_login(request, door, data, ip):
    password, member = text_of(data, 'password', 200), None
    if 'id' in data:
        who = text_of(data, 'id', 20)
        if (door.device(request) or {'profiles': {}})['profiles'].get(who):
            member = door.members.get(who)
        name = member['login'] if member else 'unknown'
    else:
        door.refresh()
        name = text_of(data, 'login', 40).strip().lower()
        member = next((m for m in door.members.values() if m['login'] == name), None)
    keys = 'ip:' + ip, 'id:' + name
    door.check(*keys)
    if not await door.right(member, password):
        door.miss(*keys)
        log.info('login refused')
        raise Refused(403, '비밀번호가 맞지 않습니다.' if 'id' in data else '아이디나 비밀번호가 맞지 않습니다.')
    door.fails.pop('id:' + name, None)
    log.info('login %s', member['id'])
    return welcome(door.enter(request, member))


async def do_code(request, door, data, ip):
    door.check('ip:' + ip)
    if not door.coupon(text_of(data, 'code', 60)):
        door.miss('ip:' + ip)
        raise Refused(403, '이미 썼거나 맞지 않는 코드입니다. 받은 링크를 다시 확인해 주세요.')
    return reply(200, {'ok': True})


async def do_join(request, door, data, ip):
    door.check('ip:' + ip)
    code, login, password = text_of(data, 'code', 60), text_of(data, 'login', 40).strip().lower(), text_of(data, 'password', 200)
    name, color = ' '.join(text_of(data, 'name', 60).split()), data.get('color')
    if not door.coupon(code):
        door.miss('ip:' + ip)
        raise Refused(403, '이미 썼거나 맞지 않는 코드입니다. 받은 링크를 다시 확인해 주세요.')
    if not 1 <= len(name) <= 12 or not name.isprintable():
        raise Refused(400, '프로필 이름은 1~12자로 정해 주세요.')
    if not people.LOGIN.fullmatch(login):
        raise Refused(400, '아이디는 영어 소문자, 숫자, 밑줄로 4~20자까지 쓸 수 있습니다.')
    if type(color) is not int or not 0 <= color < len(COLORS):
        raise Refused(400, '색을 다시 골라 주세요.')
    problem = people.password_problem(password, login)
    if problem:
        raise Refused(400, problem)
    async with door.slow:
        locked = await asyncio.to_thread(people.lock_with, password)
    with people.alone():
        members, coupon = people.load(people.MEMBERS, []), door.coupon(code)
        if not coupon:
            raise Refused(403, '이미 쓴 코드입니다. 새 코드를 받아 주세요.')
        if any(m['login'] == login for m in members):
            raise Refused(409, '이미 있는 아이디입니다. 다른 아이디로 정해 주세요.')
        member = {'id': 'm' + secrets.token_hex(4), 'login': login, 'name': name, 'color': color, **locked, 'since': int(time.time())}
        people.save(people.INVITES, [x for x in people.fresh(people.load(people.INVITES, [])) if x['code'] != coupon['code']])
        people.save(people.MEMBERS, members + [member])
    door.refresh()
    log.info('joined %s', member['id'])
    return welcome(door.enter(request, member))


async def do_pick(request, door, data, ip):
    device, who = door.device(request), text_of(data, 'id', 20)
    if not door.opened(device, who):
        raise Refused(401, '비밀번호를 입력해 주세요.')
    device['current'] = who
    door.keep()
    return reply(200, {'ok': True})


async def do_leave(request, door, data, ip):
    device, who = door.device(request), text_of(data, 'id', 20)
    if device and who in device['profiles']:
        if data.get('forget') is True:
            del device['profiles'][who]
        else:
            device['profiles'][who]['until'] = min(device['profiles'][who]['until'], time.time() - 1)
        door.keep()
    return reply(200, {'ok': True})


async def do_password(request, door, data, ip):
    member = door.opened(door.device(request), text_of(data, 'id', 20))
    if not member:
        raise Refused(401, '다시 로그인해 주세요.')
    keys = 'ip:' + ip, 'id:' + member['login']
    door.check(*keys)
    if not await door.right(member, text_of(data, 'old', 200)):
        door.miss(*keys)
        raise Refused(403, '지금 비밀번호가 맞지 않습니다.')
    problem = people.password_problem(text_of(data, 'password', 200), member['login'])
    if problem:
        raise Refused(400, problem)
    async with door.slow:
        locked = await asyncio.to_thread(people.lock_with, data['password'])
    with people.alone():
        members = people.load(people.MEMBERS, [])
        for m in members:
            if m['id'] == member['id']:
                m.update(locked)
                member = m
        people.save(people.MEMBERS, members)
    door.refresh()
    return welcome(door.enter(request, member))


ACTIONS = {'login': do_login, 'code': do_code, 'join': do_join, 'pick': do_pick, 'leave': do_leave, 'password': do_password, **agents.ACTIONS}


async def act(request, door, name):
    if not from_here(request) or request.content_type != 'application/json':
        return reply(403, {'error': '이 화면에서 다시 시도해 주세요.'})
    try:
        data = json.loads(await request.read())
        if not isinstance(data, dict):
            raise ValueError
        return await ACTIONS[name](request, door, data, ip_of(request))
    except ValueError:
        return reply(400, {'error': '입력한 내용을 확인해 주세요.'})
    except Refused as e:
        return reply(e.status, {'error': str(e)})


def home(member):
    text = (CARDS / 'index.html').read_text(encoding='utf-8')
    text, a = re.subn(r'<html lang="ko">', f'<html lang="ko" data-profile="{member["id"]}">', text, count=1)
    link = f'<a id="home" href="/profiles">{face(COLORS[member["color"]], 22)}{html.escape(member["name"])}, 프로필 바꾸기</a>'
    text, b = re.subn(r'<a id="home".*?</a>', lambda _: link, text, count=1, flags=re.S)
    if (a, b) != (1, 1):
        log.error('index.html changed: profile %s, home %s', a, b)
        return html_page('<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>기출 카드</title><h1>잠시 쓸 수 없습니다</h1><p>앱을 고치는 중입니다. 조금 뒤에 다시 열어 주세요.</p>', 503)
    return html_page(text, own="'self'")


async def put_mark(request, member, exam, number):
    size = {x['id']: x['count'] for x in cards.exams()}.get(exam, 0)
    if not 1 <= int(number) <= size or not from_here(request):
        return reply(400, {'error': 'request'})
    try:
        data = json.loads(await request.read())
        value, at = data['v'], int(data['at'])
        if value not in cards.VALUES or ('pick' in data and data['pick'] not in cards.PICKS) or not 0 < at < (time.time() + 86400) * 1000:
            raise ValueError
    except (ValueError, KeyError, TypeError, OverflowError):
        return reply(400, {'error': 'json'})
    cards.set_mark(member, exam, number, value, at, **({'pick': data['pick']} if 'pick' in data else {}))
    return reply(200, {'ok': True})


async def entry(request):
    door, path, method = request.app['door'], request.path, request.method
    if method == 'GET' and path == '/robots.txt':
        return web.Response(text='User-agent: *\nDisallow: /\n')
    if method == 'GET' and path == '/health':
        return web.Response(text='ok\n')
    if method == 'GET' and path in ('/_gw/touch/cards.png', '/apple-touch-icon.png', '/favicon.ico'):
        return web.Response(body=ICON.read_bytes(), content_type='image/png', headers={'Cache-Control': 'public, max-age=86400'})
    if method == 'GET' and path == '/profiles':
        return html_page((ROOT / 'door.html').read_text(encoding='utf-8'))
    if method == 'GET' and path == '/door':
        return reply(200, {'profiles': door.seen(request), 'colors': COLORS})
    if path in agents.PATHS:
        return await agents.PATHS[path](request, door)
    if path.startswith('/door/') and path[6:] in ACTIONS:
        return await act(request, door, path[6:]) if method == 'POST' else reply(405, {'error': 'method'})
    member = door.member(request)
    if path == '/_gw/profiles' or (path in ('/', '/agents') and not member):
        return web.Response(status=302, headers={'Location': '/profiles', 'Cache-Control': 'no-store'})
    if not member:
        return reply(401, {'error': 'login'})
    hit = MARKS.fullmatch(path)
    if hit and method == 'PUT' and hit[2]:
        return await put_mark(request, member, hit[1], hit[2])
    if method != 'GET':
        return reply(405, {'error': 'method'})
    if path == '/':
        return home(member)
    if path == '/agents':
        return agents.screen(request, member)
    if hit and not hit[2]:
        return reply(200, cards.marks_of(member, hit[1]))
    if path == '/data/exams.json':
        return web.json_response(cards.exams(), headers={'Cache-Control': 'no-cache'})
    if FILES.fullmatch(path):
        file = CARDS / path[1:]
        if file.is_file():
            return web.FileResponse(file, headers={'Content-Type': KINDS[file.suffix], 'Cache-Control': 'private, max-age=86400' if file.suffix == '.png' else 'no-cache'})
    return reply(404, {'error': 'not found'})


@web.middleware
async def guard(request, handler):
    if request.host.lower() != request.app['host'] and request.path != '/health':
        return web.Response(status=421, text='unknown host\n')
    resp = await handler(request)
    for k, v in SAFE.items():
        resp.headers.setdefault(k, v)
    return resp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8750)
    ap.add_argument('--site', default=people.SITE)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    os.umask(0o077)
    parts = urlsplit(args.site)
    app = web.Application(client_max_size=65536, middlewares=[guard])
    async def ready(app):
        app['door'] = Door()
    app.on_startup.append(ready)
    app.update({'door': None, 'host': parts.netloc.lower(), 'site': f'{parts.scheme}://{parts.netloc}'})
    app.router.add_route('*', '/{path:.*}', entry)
    web.run_app(app, host='127.0.0.1', port=args.port, access_log=None, print=None)


if __name__ == '__main__':
    main()
