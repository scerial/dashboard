import base64
import collections
import hashlib
import hmac
import html
import ipaddress
import json
import logging
import random
import re
import secrets
import time
from urllib.parse import quote, urlencode, urlsplit

import aiohttp
from aiohttp import web
from aiohttp.abc import AbstractResolver

import cards
import people
from common import COLORS, Refused, face, from_here, html_page, reply, text_of

LINKS = people.PRIVATE / 'links.json'
MODERN = '2026-07-28'
LEGACY = ('2025-11-25', '2025-06-18', '2025-03-26')
CODE_FOR, ACCESS_FOR, REFRESH_FOR, KEY_FOR, GRACE = 120, 3600, 60 * 86400, 180 * 86400, 60
MOST, PER_MINUTE = 10, 90
SCOPE = 'cards'
CORS = {'Access-Control-Allow-Origin': '*', 'Access-Control-Expose-Headers': 'WWW-Authenticate, MCP-Protocol-Version'}
LOCAL = ('127.0.0.1', 'localhost', '::1')
UNSAFE = {'http', 'file', 'javascript', 'data', 'vbscript', 'blob', 'about', 'ws', 'wss', 'ftp', 'intent', 'view-source', 'filesystem', 'mailto', 'tel', 'sms'}
log = logging.getLogger('cards-friends')


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode()


def answer(code, data, **more):
    resp = reply(code, data)
    resp.headers.update({**CORS, **{k.replace('_', '-'): v for k, v in more.items()}})
    return resp


class Links:
    def __init__(self):
        data = people.load(LINKS, None) or {'secret': secrets.token_hex(32), 'links': {}}
        self.secret, self.links = data['secret'], data['links']
        self.codes, self.known, self.pace = {}, collections.OrderedDict(), {}
        self.library = cards.Library()
        self.save()

    def save(self):
        self.links = {k: x for k, x in self.links.items() if x['until'] > time.time()}
        people.save(LINKS, {'secret': self.secret, 'links': self.links})

    def sign(self, kind, data):
        body = b64(json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode())
        return body + '.' + self.mark(kind, body)

    def mark(self, kind, body):
        return b64(hmac.new(bytes.fromhex(self.secret), f'{kind}.{body}'.encode(), hashlib.sha256).digest())

    def unsign(self, kind, text):
        body, _, mark = str(text).partition('.')
        if not hmac.compare_digest(mark.encode(), self.mark(kind, body).encode()):
            return None
        return json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))

    def add(self, member, **more):
        mine = sorted((k for k, x in self.links.items() if x['who'] == member['id']), key=lambda k: self.links[k]['used'])
        for k in mine[:max(0, len(mine) - MOST + 1)]:
            del self.links[k]
        key, now = secrets.token_hex(6), int(time.time())
        self.links[key] = {'who': member['id'], 'stamp': member['stamp'], 'since': now, 'used': now, 'until': now, 'access': [], **more}
        return key

    def issue(self, key):
        x, now = self.links[key], int(time.time())
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        x['access'] = [[people.digest(access), now + ACCESS_FOR], *x['access'][:1]]
        x.update({'last': x.get('refresh', ''), 'last_until': now + GRACE, 'refresh': people.digest(refresh), 'used': now, 'until': now + REFRESH_FOR})
        self.save()
        return {'access_token': access, 'token_type': 'Bearer', 'expires_in': ACCESS_FOR, 'refresh_token': refresh, 'scope': SCOPE}

    def member(self, door, x):
        door.refresh()
        m = door.members.get(x['who'])
        return m if m and m['stamp'] == x['stamp'] else None

    def exchange(self, door, form):
        code = self.codes.pop(people.digest(form.get('code', '')), None)
        if not code or code['until'] < time.time():
            return None
        proof = b64(hashlib.sha256(form.get('code_verifier', '').encode()).digest())
        same = code['client'] == form.get('client_id') and code['redirect'] == form.get('redirect_uri')
        member = self.member(door, code)
        if not member or not same or not hmac.compare_digest(proof, code['challenge']):
            return None
        return self.issue(self.add(member, kind='login', name=code['name'], place=code['place'], client=people.digest(code['client'])))

    def renew(self, door, form):
        mark, client = people.digest(form.get('refresh_token', '')), people.digest(form.get('client_id', ''))
        for key, x in list(self.links.items()):
            if x['kind'] != 'login' or x['client'] != client or x['until'] < time.time() or mark not in (x['refresh'], x['last']):
                continue
            if not self.member(door, x):
                return None
            if x['refresh'] == mark or x['last_until'] > time.time():
                return self.issue(key)
            log.warning('old refresh token used again, link removed')
            del self.links[key]
            self.save()
        return None

    def who(self, door, token):
        mark, now = people.digest(token), int(time.time())
        for key, x in self.links.items():
            if x['until'] > now and any(until > now and hmac.compare_digest(a, mark) for a, until in x['access']):
                member = self.member(door, x)
                if member and now - x['used'] > 3600:
                    x['used'] = now
                    self.save()
                return (key, member) if member else (None, None)
        return None, None

    def busy(self, key):
        minute, n = self.pace.get(key, (0, 0))
        now = int(time.time() // 60)
        self.pace = {k: v for k, v in self.pace.items() if v[0] == now}
        self.pace[key] = (now, n + 1 if minute == now else 1)
        return self.pace[key][1] > PER_MINUTE


def redirect_ok(uri):
    if not isinstance(uri, str) or len(uri) > 500 or not re.fullmatch(r'[!-~]+', uri) or re.search(r'[\\"<>#]', uri):
        return False
    try:
        x = urlsplit(uri)
        host = x.hostname
        x.port
    except ValueError:
        return False
    if x.scheme == 'https':
        return bool(host) and '@' not in x.netloc
    if x.scheme == 'http':
        return host in LOCAL and '@' not in x.netloc
    return bool(re.fullmatch(r'[a-z][a-z0-9+.-]{2,60}', x.scheme)) and x.scheme not in UNSAFE and len(uri) > len(x.scheme) + 2


def redirect_known(uri, listed):
    if uri in listed:
        return True
    x = urlsplit(uri)
    return x.scheme == 'http' and x.hostname in LOCAL and any(
        y.scheme == 'http' and (y.hostname, y.path, y.query) == (x.hostname, x.path, x.query) for y in map(urlsplit, listed))


def place_of(uri):
    x = urlsplit(uri)
    if x.scheme == 'https':
        return x.hostname
    return '이 기기에서 실행 중인 프로그램' if x.scheme == 'http' else f'이 기기에 설치된 앱({x.scheme})'


class Outside(AbstractResolver):
    async def resolve(self, host, port=0, family=0):
        found = await aiohttp.ThreadedResolver().resolve(host, port, family)
        if not found or not all(ipaddress.ip_address(x['host']).is_global for x in found):
            raise OSError('not public')
        return found

    async def close(self):
        pass


async def fetch_client(url):
    x = urlsplit(url)
    literal = re.fullmatch(r'[0-9.]+|.*:.*', x.hostname or '')
    if x.scheme != 'https' or not x.hostname or literal or x.port not in (None, 443) or '@' in x.netloc or x.fragment or x.path in ('', '/') or '/.' in x.path or len(url) > 500:
        return None
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=Outside()), timeout=aiohttp.ClientTimeout(total=6)) as session:
        async with session.get(url, allow_redirects=False, headers={'Accept': 'application/json'}) as resp:
            raw = b''
            async for part in resp.content.iter_chunked(8192):
                raw += part
                if len(raw) > 65536:
                    return None
            data = json.loads(raw) if resp.status == 200 else None
    return data if isinstance(data, dict) and data.get('client_id') == url else None


def name_of(data, other):
    name = data.get('client_name')
    name = ' '.join(''.join(c if c.isprintable() else ' ' for c in name).split())[:40] if isinstance(name, str) else ''
    return name or other


async def client_of(links, client_id):
    if not client_id.startswith('https://'):
        return links.unsign('client', client_id)
    kept = links.known.get(client_id)
    if kept and kept[0] > time.time():
        return kept[1]
    try:
        data = await fetch_client(client_id)
    except (OSError, ValueError, TimeoutError, aiohttp.ClientError):
        data = None
    if not data or not isinstance(data.get('redirect_uris'), list):
        return None
    uris = [u for u in data['redirect_uris'][:30] if redirect_ok(u)]
    client = {'n': name_of(data, urlsplit(client_id).hostname), 'r': uris}
    links.known[client_id] = (time.time() + 3600, client)
    while len(links.known) > 100:
        links.known.popitem(last=False)
    return client


async def resource_info(request, door):
    site = request.app['site']
    return answer(200, {'resource': site + '/mcp', 'authorization_servers': [site], 'scopes_supported': [SCOPE], 'bearer_methods_supported': ['header'], 'resource_name': '기출 카드'})


async def server_info(request, door):
    site = request.app['site']
    return answer(200, {
        'issuer': site, 'authorization_endpoint': site + '/connect', 'token_endpoint': site + '/token', 'registration_endpoint': site + '/register',
        'response_types_supported': ['code'], 'response_modes_supported': ['query'], 'grant_types_supported': ['authorization_code', 'refresh_token'],
        'token_endpoint_auth_methods_supported': ['none'], 'code_challenge_methods_supported': ['S256'], 'scopes_supported': [SCOPE, 'offline_access'],
        'authorization_response_iss_parameter_supported': True, 'client_id_metadata_document_supported': True,
    })


def preflight(methods):
    return web.Response(status=204, headers={**CORS, 'Access-Control-Allow-Methods': methods, 'Access-Control-Allow-Headers': 'Authorization, Content-Type, Accept, MCP-Protocol-Version, Mcp-Method, Mcp-Name, Mcp-Session-Id, Last-Event-ID', 'Access-Control-Max-Age': '86400'})


async def register(request, door):
    if request.method == 'OPTIONS':
        return preflight('POST')
    if request.method != 'POST':
        return answer(405, {'error': 'method'})
    try:
        data = json.loads(await request.read())
        uris = data['redirect_uris']
        if not isinstance(uris, list) or not 1 <= len(uris) <= 10 or not all(map(redirect_ok, uris)):
            return answer(400, {'error': 'invalid_redirect_uri', 'error_description': 'Use https, http on a loopback address, or an app scheme.'})
    except (ValueError, KeyError, TypeError):
        return answer(400, {'error': 'invalid_client_metadata'})
    name = name_of(data, '이름을 밝히지 않은 프로그램')
    return answer(201, {
        'client_id': door.links.sign('client', {'n': name, 'r': uris}), 'client_id_issued_at': int(time.time()), 'client_name': name, 'redirect_uris': uris,
        'token_endpoint_auth_method': 'none', 'grant_types': ['authorization_code', 'refresh_token'], 'response_types': ['code'], 'scope': SCOPE,
    })


def right_target(request, value):
    return value.rstrip('/') in (request.app['site'] + '/mcp', request.app['site'])


async def token(request, door):
    if request.method == 'OPTIONS':
        return preflight('POST')
    if request.method != 'POST' or request.content_type != 'application/x-www-form-urlencoded':
        return answer(400, {'error': 'invalid_request'})
    form = {k: v for k, v in (await request.post()).items() if isinstance(v, str)}
    kind = form.get('grant_type')
    if kind not in ('authorization_code', 'refresh_token'):
        return answer(400, {'error': 'unsupported_grant_type'})
    if not right_target(request, form.get('resource', request.app['site'])):
        return answer(400, {'error': 'invalid_target'})
    got = (door.links.exchange if kind == 'authorization_code' else door.links.renew)(door, form)
    log.info('token %s %s', kind, 'ok' if got else 'refused')
    return answer(200, got) if got else answer(400, {'error': 'invalid_grant'})


STYLE = (
    '<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#121110"><title>에이전트 연결</title><link rel="icon" href="/favicon.ico">'
    '<style>:root{color-scheme:dark}*{box-sizing:border-box}body{margin:0;min-height:100dvh;display:grid;place-content:center;padding:28px 16px;background:#121110;color:#f4f1ec;font:16px/1.55 system-ui,-apple-system,"Segoe UI","Malgun Gothic",sans-serif;word-break:keep-all}'
    'main{width:min(460px,calc(100vw - 32px));padding:28px;border:1px solid #3a3632;border-radius:16px;background:#1d1b19}h1{margin:0 0 18px;font-size:1.4rem;line-height:1.35;font-weight:600;overflow-wrap:anywhere}p{margin:0 0 14px}'
    '.me{display:flex;align-items:center;gap:12px;margin:0 0 18px}.me a{margin-left:auto}a{color:#fb923c}dl{display:grid;grid-template-columns:auto 1fr;gap:8px 16px;margin:0 0 18px;padding:14px 0;border-block:1px solid #3a3632}dt{color:#a39d94}dd{margin:0;overflow-wrap:anywhere}'
    '.q{color:#a39d94}form{display:flex;justify-content:flex-end;gap:10px;margin-top:22px}button{font:inherit;min-height:44px;padding:8px 20px;border:1px solid #a39d94;border-radius:4px;background:none;color:#d9d3ca;cursor:pointer}'
    '.go{background:#f4f1ec;border-color:#f4f1ec;color:#121110;font-weight:600}button:focus-visible,a:focus-visible{outline:3px solid #fb923c;outline-offset:2px}</style>'
)


def stop(title, text, status=400):
    return html_page(STYLE + f'<main><h1>{title}</h1><p>{text}</p></main></html>', status)


def send_back(request, uri, **more):
    more = {k: v for k, v in {**more, 'iss': request.app['site']}.items() if v}
    return web.Response(status=303, headers={'Location': uri + ('&' if '?' in uri else '?') + urlencode(more), 'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})


async def connect(request, door):
    member, links, again = door.member(request), door.links, '쓰시는 프로그램에서 연결을 처음부터 다시 시작해 주세요.'
    if request.method == 'POST':
        if not member or not from_here(request) or request.content_type != 'application/x-www-form-urlencoded':
            return stop('승인할 수 없습니다', again, 403)
        form = await request.post()
        x = links.unsign('form', form.get('form', ''))
        if not x or x['u'] != member['id'] or time.time() - x['t'] > 600:
            return stop('시간이 지났습니다', again)
        if form.get('do') != 'yes':
            return send_back(request, x['r'], error='access_denied', state=x['s'])
        code = secrets.token_urlsafe(32)
        links.codes = {k: v for k, v in links.codes.items() if v['until'] > time.time()}
        links.codes[people.digest(code)] = {
            'who': member['id'], 'stamp': member['stamp'], 'client': x['c'], 'redirect': x['r'], 'challenge': x['h'], 'name': x['n'], 'place': place_of(x['r']), 'until': time.time() + CODE_FOR,
        }
        log.info('agent approved by %s', member['id'])
        return send_back(request, x['r'], code=code, state=x['s'])
    if request.method != 'GET':
        return reply(405, {'error': 'method'})
    other = '/profiles?next=' + quote(request.path_qs, safe='')
    if not member:
        return web.Response(status=302, headers={'Location': other, 'Cache-Control': 'no-store'})
    q = request.query
    uri, client = q.get('redirect_uri', ''), await client_of(links, q.get('client_id', ''))
    if not client or not redirect_ok(uri) or not redirect_known(uri, client['r']):
        return stop('연결 요청이 올바르지 않습니다', '프로그램의 정보나 돌아갈 주소를 확인하지 못했습니다. ' + again)
    fine = q.get('response_type') == 'code' and q.get('code_challenge_method') == 'S256' and re.fullmatch(r'[A-Za-z0-9_-]{43}', q.get('code_challenge', ''))
    if not fine or not right_target(request, q.get('resource', request.app['site'])) or len(q.get('state', '')) > 4096:
        return stop('연결 요청이 올바르지 않습니다', again)
    form = links.sign('form', {'c': q['client_id'], 'n': client['n'], 'r': uri, 'h': q['code_challenge'], 's': q.get('state', ''), 'u': member['id'], 't': int(time.time())})
    x, e = urlsplit(uri), html.escape
    target = 'http:' if x.scheme == 'http' else f'https://{x.netloc}' if x.scheme == 'https' else x.scheme + ':'
    body = (
        f'<main><h1>{e(client["n"])}에 연결할까요?</h1><div class="me">{face(COLORS[member["color"]], 40)}<b>{e(member["name"])}</b><a href="{e(other)}">다른 프로필</a></div>'
        f'<dl><dt>보내는 곳</dt><dd>{e(place_of(uri))}</dd><dt>할 수 있는 일</dt><dd>문제와 해설 읽기, 내 진도 보기, 내 카드 분류 바꾸기</dd><dt>할 수 없는 일</dt><dd>비밀번호 보기, 다른 사람 기록 보기</dd></dl>'
        '<p class="q">프로그램 이름은 상대가 직접 적은 것입니다. 방금 본인이 연결을 시작하지 않았다면 거절해 주세요.</p>'
        f'<form method="post" action="/connect"><input type="hidden" name="form" value="{e(form)}"><button name="do" value="no">거절</button><button class="go" name="do" value="yes">연결하기</button></form></main></html>'
    )
    return html_page(STYLE + body, form="'self' " + target)


def screen(request, member):
    page = (cards.ROOT / 'agents.html').read_text(encoding='utf-8')
    for key, value in (('%FACE%', face(COLORS[member['color']], 44)), ('%NAME%', html.escape(member['name'])), ('%URL%', request.app['site'] + '/mcp')):
        page = page.replace(key, value)
    return html_page(page)


def signed_in(request, door):
    member = door.member(request)
    if not member:
        raise Refused(401, '다시 로그인해 주세요.')
    return member


async def do_links(request, door, data, ip):
    member = signed_in(request, door)
    rows = [{'id': k, 'name': x['name'], 'place': x['place'], 'kind': x['kind'], 'used': x['used'], 'until': x['until']} for k, x in door.links.links.items() if x['until'] > time.time() and x['who'] == member['id'] and door.links.member(door, x)]
    return reply(200, {'links': sorted(rows, key=lambda r: -r['used'])})


async def do_key(request, door, data, ip):
    member, name = signed_in(request, door), ' '.join(text_of(data, 'name', 60).split())
    if not 1 <= len(name) <= 30 or not name.isprintable():
        raise Refused(400, '어디에 쓸 키인지 1~30자로 적어 주세요.')
    key, until = 'gck_' + secrets.token_urlsafe(32), int(time.time()) + KEY_FOR
    door.links.add(member, kind='key', name=name, place='연결 키', until=until, access=[[people.digest(key), until]])
    door.links.save()
    log.info('key made by %s', member['id'])
    return reply(200, {'key': key})


async def do_unlink(request, door, data, ip):
    member, key = signed_in(request, door), text_of(data, 'id', 20)
    if door.links.links.get(key, {}).get('who') == member['id']:
        del door.links.links[key]
        door.links.save()
    return reply(200, {'ok': True})


NAMES = {'again': '다시', 'cue': '보면 알아요', 'known': '알아요', 'none': '안 나눔'}
EXAM_IN = {'type': 'string', 'description': '회차 id. 시행일이며 YYYY-MM-DD 형식', 'pattern': '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'}
NUMBER_IN = {'type': 'integer', 'description': '문제 번호', 'minimum': 1}
MARK_IN = {'type': 'string', 'enum': list(NAMES), 'description': 'again=다시, cue=보면 알아요, known=알아요, none=아직 안 나눔'}


def tool(name, title, text, props, need, write=False):
    return {
        'name': name, 'title': title, 'description': text,
        'inputSchema': {'type': 'object', 'properties': props, 'required': need, 'additionalProperties': False},
        'annotations': {'title': title, 'readOnlyHint': not write, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False},
    }


TOOLS = [
    tool('cards_list_exams', '회차 목록', '일반기계기사 필기 회차와 과목, 회차별 내 카드 분류 수를 본다. 2027년 회차는 실제 기출이 아니라 예상문제다.', {}, []),
    tool('cards_search', '문제 찾기', '낱말, 과목, 회차, 내 분류로 문제를 찾는다. 정답은 나오지 않는다. 복습할 문제를 고를 때는 mark를, 무작위로 뽑을 때는 random을 쓴다.', {
        'query': {'type': 'string', 'description': '문제와 보기에서 찾을 낱말. 띄어 쓰면 모두 들어 있는 문제만 찾는다'},
        'subject': {'type': 'string', 'description': '과목 이름 또는 일부. 예: 재료역학'}, 'exam': EXAM_IN, 'mark': MARK_IN,
        'random': {'type': 'boolean', 'description': '무작위 순서'}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 50, 'description': '기본 20'}, 'offset': {'type': 'integer', 'minimum': 0},
    }, []),
    tool('cards_get_question', '문제 읽기', '문제 하나를 그림과 함께 읽는다. 식은 LaTeX다. 정답과 해설은 answer가 true일 때만 나오므로, 사용자가 답을 냈거나 정답을 물었을 때만 true로 한다.', {
        'exam': EXAM_IN, 'number': NUMBER_IN, 'answer': {'type': 'boolean', 'description': '정답과 해설도 함께 받기. 기본 false'},
    }, ['exam', 'number']),
    tool('cards_progress', '내 진도', '내 카드 분류 수와 고른 답의 정답 수를 과목별로 본다. 회차를 주면 그 회차만 센다.', {'exam': EXAM_IN}, []),
    tool('cards_mark', '카드 분류하기', '문제 하나의 내 분류를 바꾼다. 앱에도 바로 반영된다. 사용자가 원할 때만 쓴다.', {
        'exam': EXAM_IN, 'number': NUMBER_IN, 'mark': MARK_IN, 'pick': {'type': 'integer', 'minimum': 1, 'maximum': 4, 'description': '사용자가 고른 보기 번호'},
    }, ['exam', 'number', 'mark'], write=True),
]
SCHEMAS = {t['name']: t['inputSchema'] for t in TOOLS}
TYPES = {'string': str, 'integer': int, 'boolean': bool}
ABOUT = (
    '일반기계기사 필기 기출문제 카드와 로그인한 사람의 진도. cards_search로 문제를 고르고 cards_get_question으로 읽는다. 문제를 낼 때는 먼저 정답 없이 보여 주고, 사용자가 답한 뒤에 answer를 true로 다시 읽어 확인한다. '
    '저장된 정답과 직접 푼 결과가 다르면 둘 다 알린다. 과목 이름과 문제는 한국어다.'
)


def checked(name, args):
    schema = SCHEMAS[name]
    props = schema['properties']
    args = {k: v for k, v in args.items() if v is not None}
    if set(args) - set(props) or set(schema['required']) - set(args):
        raise ValueError(f'쓸 수 있는 값: {", ".join(props) or "없음"}. 꼭 필요한 값: {", ".join(schema["required"]) or "없음"}')
    for k, v in args.items():
        p = props[k]
        if type(v) is float and v.is_integer() and p['type'] == 'integer':
            v = args[k] = int(v)
        if type(v) is not TYPES[p['type']] or ('enum' in p and v not in p['enum']) or ('pattern' in p and not re.fullmatch(p['pattern'], v)) or not p.get('minimum', v) <= v <= p.get('maximum', v) or (type(v) is str and len(v) > 200):
            raise ValueError(f'{k} 값이 올바르지 않습니다. {p.get("description", "")}')
    return args


def flat(value, images):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return ''.join(flat(x, images) for x in value)
    if 'img' in value:
        images.append(value['img'])
        return f'[그림 {len(images)}]'
    if 'tex' in value:
        return ' '.join(value['tex'])
    return '_{' + value['sub'] + '}' if 'sub' in value else '^{' + value['sup'] + '}'


def mark_name(marks, number):
    return marks.get(str(number), {}).get('v') or 'none'


def one(lib, exam, number):
    if exam not in lib.exams:
        raise ValueError('없는 회차입니다. cards_list_exams로 확인하십시오')
    q = lib.questions(exam).get(number)
    if not q:
        raise ValueError(f'이 회차의 문제는 1~{lib.exams[exam]["count"]}번입니다')
    return q


def run(links, member, name, a):
    lib = links.library.fresh()
    if name == 'cards_list_exams':
        rows = []
        for x in lib.exams.values():
            got = collections.Counter(m.get('v') or 'none' for m in cards.marks_of(member, x['id']).values())
            rows.append({'exam': x['id'], 'title': x['title'], 'count': x['count'], 'marks': {k: got[k] for k in ('again', 'cue', 'known') if got[k]}})
        kinds = {}
        for x in lib.exams.values():
            kinds.setdefault(tuple(s['name'] for s in x['subjects']), []).append(x['id'])
        return {'exams': rows, 'subjects': [{'names': list(k), 'exams': len(v), 'first': min(v), 'last': max(v)} for k, v in kinds.items()]}, []
    if name == 'cards_search':
        words, subject, found = a.get('query', '').casefold().split(), a.get('subject', '').replace(' ', ''), []
        if 'exam' in a and a['exam'] not in lib.exams:
            raise ValueError('없는 회차입니다. cards_list_exams로 확인하십시오')
        for exam in ([a['exam']] if 'exam' in a else lib.exams):
            marks = cards.marks_of(member, exam)
            for n, q in lib.questions(exam).items():
                if ('mark' in a and mark_name(marks, n) != a['mark']) or subject not in lib.subject(exam, q).replace(' ', ''):
                    continue
                if words:
                    text = ' '.join([q['stem'], q.get('condition', ''), *(flat(c, []) for c in q['choices'])]).casefold()
                    if not all(w in text for w in words):
                        continue
                found.append((exam, n, q, mark_name(marks, n)))
        if a.get('random'):
            random.shuffle(found)
        start, limit = a.get('offset', 0), a.get('limit', 20)
        rows = [{'exam': e, 'number': n, 'subject': lib.subject(e, q), 'mark': m, 'figure': 'figure' in q, 'stem': q['stem'][:160] + ('…' if len(q['stem']) > 160 else '')} for e, n, q, m in found[start:start + limit]]
        return {'total': len(found), 'offset': start, 'questions': rows}, []
    if name == 'cards_get_question':
        exam, n = a['exam'], a['number']
        q, images, mine = one(lib, exam, n), [], cards.marks_of(member, exam).get(str(n), {})
        out = {'exam': exam, 'title': lib.exams[exam]['title'], 'number': n, 'subject': lib.subject(exam, q), 'stem': q['stem']}
        if q.get('condition'):
            out['condition'] = q['condition']
        if q.get('figure'):
            out['figure'] = flat(q['figure'], images)
        out['choices'] = {str(i): flat(c, images) for i, c in enumerate(q['choices'], 1)}
        out['my_mark'] = mine.get('v') or 'none'
        if a.get('answer'):
            out['answer'] = q['answer']
            out['my_pick'] = mine.get('pick')
            out['explanations'] = [{'by': '해설팀' if x['by'] == 'team' else '이용자', 'text': '\n\n'.join('\n'.join(flat(line, images) for line in part) for part in x['body'])} for x in q['explanations']] or '등록된 해설 없음'
            if q.get('rate') is not None:
                out['correct_rate'] = q['rate']
        return out, [(exam, x) for x in images]
    if name == 'cards_progress':
        if 'exam' in a and a['exam'] not in lib.exams:
            raise ValueError('없는 회차입니다. cards_list_exams로 확인하십시오')
        total, by, week = collections.Counter(), {}, (time.time() - 7 * 86400) * 1000
        for exam in ([a['exam']] if 'exam' in a else lib.exams):
            marks = cards.marks_of(member, exam)
            for n, q in lib.questions(exam).items():
                m, row = marks.get(str(n), {}), by.setdefault(lib.subject(exam, q), collections.Counter())
                got = [m.get('v') or 'none', 'questions']
                if m.get('pick'):
                    got += ['picked', *(['picked_right'] if m['pick'] == q['answer'] else [])]
                if m.get('at', 0) > week:
                    got.append('changed_in_7_days')
                for c in (total, row):
                    c.update(got)
        return {'total': total, 'by_subject': by}, []
    exam, n = a['exam'], a['number']
    q = one(lib, exam, n)
    row = cards.set_mark(member, exam, n, None if a['mark'] == 'none' else a['mark'], cards.now(), **({'pick': a['pick']} if 'pick' in a else {}))
    return {'saved': True, 'exam': exam, 'number': n, 'mark': row['v'] or 'none', 'label': NAMES[row['v'] or 'none'], **({'right': a['pick'] == q['answer']} if 'pick' in a else {})}, []


def call_tool(links, link, member, params):
    name, args = params.get('name'), params.get('arguments') or {}
    if name not in SCHEMAS or not isinstance(args, dict):
        return None
    pictures = []
    try:
        if links.busy(link):
            raise ValueError('요청이 너무 잦습니다. 1분 뒤에 다시 시도하십시오')
        (got, pictures), bad = run(links, member, name, checked(name, args)), False
    except ValueError as e:
        got, bad = {'error': str(e)}, True
    except Exception:
        log.exception('tool failed')
        got, bad = {'error': '서버에서 처리하지 못했습니다'}, True
    log.info('%s %s %s', name, member['id'], 'error' if bad else 'ok')
    content = [{'type': 'text', 'text': json.dumps(got, ensure_ascii=False)}]
    for i, (exam, file) in enumerate(pictures, 1):
        raw = (cards.CARDS / 'data' / exam / 'img' / file).read_bytes()
        content += [{'type': 'text', 'text': f'그림 {i}'}, {'type': 'image', 'data': base64.b64encode(raw).decode(), 'mimeType': 'image/png'}]
    return {'content': content, 'isError': bad}


INFO = {'name': 'gichul-cards', 'title': '기출 카드', 'version': '1.0.0'}


def rpc(links, link, member, method, params, modern):
    if method == 'tools/list':
        return {'result': {'tools': TOOLS, **({'ttlMs': 3600000, 'cacheScope': 'public'} if modern else {})}}
    if method == 'tools/call':
        got = call_tool(links, link, member, params)
        return {'result': got} if got else {'error': {'code': -32602, 'message': 'Unknown tool'}}
    if modern and method == 'server/discover':
        return {'result': {'supportedVersions': [MODERN], 'capabilities': {'tools': {}}, 'instructions': ABOUT, 'ttlMs': 3600000, 'cacheScope': 'public'}}
    if not modern and method == 'initialize':
        asked = params.get('protocolVersion')
        return {'result': {'protocolVersion': asked if asked in LEGACY else LEGACY[0], 'capabilities': {'tools': {'listChanged': False}}, 'serverInfo': INFO, 'instructions': ABOUT}}
    if not modern and method == 'ping':
        return {'result': {}}
    return {'error': {'code': -32601, 'message': 'Method not found'}}


def header_text(value):
    hit = re.fullmatch(r'=\?base64\?(.*)\?=', value or '')
    try:
        return base64.b64decode(hit[1], validate=True).decode() if hit else value
    except ValueError:
        return None


def handle(request, links, link, member, msg):
    if not isinstance(msg, dict) or msg.get('jsonrpc') != '2.0':
        return 400, {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': 'Invalid Request'}}
    if 'method' not in msg or 'id' not in msg:
        return 202, None
    base, method, params = {'jsonrpc': '2.0', 'id': msg['id']}, msg['method'], msg.get('params') or {}
    if not isinstance(params, dict) or not isinstance(method, str):
        return 400, {**base, 'error': {'code': -32602, 'message': 'Invalid params'}}
    meta, head = params.get('_meta'), request.headers.get('MCP-Protocol-Version')
    asked = meta.get('io.modelcontextprotocol/protocolVersion') if isinstance(meta, dict) else None
    modern = method != 'initialize' and (asked is not None or (head is not None and head not in LEGACY) or method == 'server/discover')
    if modern:
        named = method != 'tools/call' or header_text(request.headers.get('Mcp-Name')) == params.get('name')
        if head is None or head != asked or request.headers.get('Mcp-Method') != method or not named:
            return 400, {**base, 'error': {'code': -32020, 'message': 'Header mismatch: MCP-Protocol-Version, Mcp-Method and Mcp-Name must match the body'}}
        if asked != MODERN:
            return 400, {**base, 'error': {'code': -32022, 'message': 'Unsupported protocol version', 'data': {'supported': [MODERN], 'requested': asked}}}
    got = rpc(links, link, member, method, params, modern)
    if modern and 'result' in got:
        got['result'] = {'resultType': 'complete', **got['result'], '_meta': {'io.modelcontextprotocol/serverInfo': INFO}}
    return 404 if modern and got.get('error', {}).get('code') == -32601 else 200, {**base, **got}


async def mcp(request, door):
    if request.method == 'OPTIONS':
        return preflight('POST')
    kind, _, bearer = request.headers.get('Authorization', '').partition(' ')
    link, member = door.links.who(door, bearer.strip()) if kind.lower() == 'bearer' else (None, None)
    if not member:
        extra = ', error="invalid_token"' if bearer else ''
        return answer(401, {'error': 'unauthorized'}, WWW_Authenticate=f'Bearer resource_metadata="{request.app["site"]}/.well-known/oauth-protected-resource/mcp", scope="{SCOPE}"{extra}')
    if request.method != 'POST':
        return answer(405, {'error': 'method'}, Allow='POST')
    try:
        msg = json.loads(await request.read())
    except ValueError:
        return answer(400, {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'Parse error'}})
    if isinstance(msg, list) and 0 < len(msg) <= 20:
        got = [r for r in (handle(request, door.links, link, member, m)[1] for m in msg) if r]
        return answer(200, got) if got else web.Response(status=202, headers=CORS)
    status, got = handle(request, door.links, link, member, msg)
    return answer(status, got) if got else web.Response(status=status, headers=CORS)


ACTIONS = {'links': do_links, 'key': do_key, 'unlink': do_unlink}
PATHS = {
    '/mcp': mcp, '/connect': connect, '/register': register, '/token': token,
    '/.well-known/oauth-protected-resource': resource_info, '/.well-known/oauth-protected-resource/mcp': resource_info, '/.well-known/oauth-authorization-server': server_info,
}
