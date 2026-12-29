import argparse
import asyncio
import base64
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import sys
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from aiohttp import web

ROOT = Path(__file__).resolve().parent
PLANNER = ROOT.parent / 'study-dashboard'
sys.path.insert(0, str(PLANNER))
sys.dont_write_bytecode = True
import day as planner

CALLBACKS = {'https://claude.ai/api/mcp/auth_callback', 'https://claude.com/api/mcp/auth_callback'}
ORIGINS = {'https://claude.ai', 'https://claude.com'}
VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26')
DATE = re.compile(r'[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])')
CODE_FOR = 120
ACCESS_FOR = 3600
REFRESH_FOR = 60 * 86400
GRACE = 60
MOST = 10
NO_STORE = {'Cache-Control': 'no-store', 'Pragma': 'no-cache'}
log = logging.getLogger('connector')


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode()


class Store:
    def __init__(self, folder):
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.file = folder / 'state.json'
        try:
            data = json.loads(self.file.read_text())
        except FileNotFoundError:
            data = {'key': secrets.token_hex(32), 'links': {}}
        self.key = bytes.fromhex(data['key'])
        self.links = data['links']
        self.codes = {}
        self.save()

    def save(self):
        now = time.time()
        self.links = {k: v for k, v in self.links.items() if v['until'] > now}
        while len(self.links) > MOST:
            del self.links[min(self.links, key=lambda k: self.links[k]['used'])]
        tmp = self.file.with_suffix('.tmp')
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as f:
            json.dump({'key': self.key.hex(), 'links': self.links}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.file)

    def sign(self, kind, data):
        body = b64(json.dumps(data, sort_keys=True, separators=(',', ':')).encode())
        return body + '.' + b64(hmac.new(self.key, f'{kind}.{body}'.encode(), hashlib.sha256).digest())

    def unsign(self, kind, text):
        body, _, mark = str(text).partition('.')
        good = b64(hmac.new(self.key, f'{kind}.{body}'.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(mark.encode(), good.encode()):
            return None
        return json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))

    def issue(self, key, client):
        now = time.time()
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        old = self.links.get(key, {})
        self.links[key] = {
            'client': client, 'access': digest(access), 'access_until': now + ACCESS_FOR, 'refresh': digest(refresh),
            'last': old.get('refresh', ''), 'last_until': now + GRACE, 'since': old.get('since', now), 'used': now, 'until': now + REFRESH_FOR,
        }
        self.save()
        return {'access_token': access, 'token_type': 'Bearer', 'expires_in': ACCESS_FOR, 'refresh_token': refresh, 'scope': 'planner'}

    def exchange(self, form):
        code = self.codes.pop(digest(form.get('code', '')), None)
        if not code or code['until'] < time.time():
            return None
        proof = b64(hashlib.sha256(form.get('code_verifier', '').encode()).digest())
        same = code['client'] == form.get('client_id') and code['redirect'] == form.get('redirect_uri')
        if not same or not hmac.compare_digest(proof, code['challenge']):
            return None
        return self.issue(secrets.token_hex(8), digest(code['client']))

    def renew(self, form):
        mark, now, client = digest(form.get('refresh_token', '')), time.time(), digest(form.get('client_id', ''))
        for key, x in list(self.links.items()):
            if x['until'] < now or x['client'] != client:
                continue
            if x['refresh'] == mark or (x['last'] == mark and x['last_until'] > now):
                return self.issue(key, client)
            if x['last'] == mark:
                log.warning('old refresh token used again, link removed')
                del self.links[key]
                self.save()
        return None

    def allows(self, token):
        mark, now = digest(token), time.time()
        for x in self.links.values():
            if hmac.compare_digest(x['access'], mark) and x['access_until'] > now:
                return True
        return False


BLOCK = {
    'type': 'object',
    'properties': {
        'title': {'type': 'string', 'description': '블록 이름'},
        'min': {'type': 'number', 'description': '목표 시간(분)'},
        'spent': {'type': 'number', 'description': '실제 공부한 시간(초). 새 블록은 0'},
        'type': {'type': 'string', 'enum': ['break'], 'description': '쉬는 시간일 때만 적는다. 이때 items는 [], score는 null'},
        'start': {'type': 'string', 'description': '예정 시작 HH:MM. end, mode와 함께 적는다'},
        'end': {'type': 'string', 'description': '예정 종료 HH:MM'},
        'mode': {'type': 'string', 'enum': ['start-length', 'length-end', 'start-end']},
        'score': {'type': ['object', 'null'], 'description': '{"right":"","total":""} 또는 점수 칸이 없으면 null'},
        'items': {
            'type': 'array',
            'items': {'type': 'object', 'properties': {'t': {'type': 'string'}, 'done': {'type': 'boolean'}}, 'required': ['t', 'done']},
        },
    },
    'required': ['title', 'min', 'items'],
}
DAY_IN = {'type': 'string', 'description': 'YYYY-MM-DD. 하루는 새벽 4시에 시작한다', 'pattern': '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'}


def tool(name, title, text, props, need, **hints):
    return {
        'name': name, 'title': title, 'description': text,
        'inputSchema': {'type': 'object', 'properties': props, 'required': need, 'additionalProperties': False},
        'annotations': {'title': title, 'openWorldHint': False, **hints},
    }


TOOLS = [
    tool('planner_guide', '플래너 안내 읽기', '플래너의 공유 문서(AGENTS.md)를 읽는다. 시험 정보, 다른 에이전트의 전달 사항, 기록 구조, 작업 규칙이 있다. 계획을 만들거나 고치기 전에 먼저 읽는다. 이 문서의 day.py와 SSH 설명 대신 이 커넥터의 도구를 쓰면 된다.', {}, [], readOnlyHint=True),
    tool('planner_list_days', '날짜 목록', '저장된 날짜와 날짜별 요약(목표 시간, 실제 시간, 끝낸 할 일 수)을 본다. 오늘 날짜도 함께 알려 준다.', {}, [], readOnlyHint=True),
    tool('planner_get_day', '하루 기록 읽기', '하루의 계획과 기록 전체를 rev와 함께 읽는다. 파일이 없으면 저장 기록 없음이며, 공부를 안 했다는 뜻은 아니다.', {'date': DAY_IN}, ['date'], readOnlyHint=True),
    tool('planner_create_day', '새 날짜 계획 만들기', '아직 기록이 없는 날짜의 계획을 만든다. 이미 있으면 실패하고 아무것도 바꾸지 않는다.', {
        'date': DAY_IN, 'blocks': {'type': 'array', 'items': BLOCK}, 'note': {'type': 'string', 'description': '그날의 메모'},
    }, ['date', 'blocks'], readOnlyHint=False, destructiveHint=False, idempotentHint=False),
    tool('planner_replace_day', '기존 날짜 고치기', '이미 있는 날짜를 고친다. 사용자가 그 날짜를 고쳐 달라고 요청했을 때만 쓴다. planner_get_day로 읽은 day 전체에서 필요한 부분만 바꿔 rev와 함께 보낸다. 그사이 파일이 바뀌었거나 타이머 기록이 빠지면 실패한다. 이전 내용은 서버에 남는다.', {
        'date': DAY_IN, 'rev': {'type': 'string', 'description': 'planner_get_day가 준 rev'}, 'day': {'type': 'object', 'description': '그날 기록 전체'},
    }, ['date', 'rev', 'day'], readOnlyHint=False, destructiveHint=True, idempotentHint=False),
]
SCHEMAS = {t['name']: t['inputSchema'] for t in TOOLS}


def today():
    return time.strftime('%Y-%m-%d', time.gmtime(time.time() + 5 * 3600))


def summary(file):
    data = json.loads(file.read_text(encoding='utf-8-sig'))
    study = [b for b in data.get('blocks', []) if b.get('type') != 'break' and not b.get('moved')]
    items = [x for b in study for x in b.get('items', [])]
    return {
        'date': file.stem, 'blocks': len(study), 'planned_min': sum(b.get('min') or 0 for b in study),
        'spent_min': round(sum(b.get('spent') or 0 for b in study) / 60), 'done': sum(bool(x.get('done')) for x in items), 'items': len(items),
    }


def run(name, args):
    schema = SCHEMAS[name]
    if set(args) - set(schema['properties']) or set(schema['required']) - set(args):
        raise ValueError('필요한 값: ' + (', '.join(schema['required']) or '없음'))
    if name == 'planner_guide':
        return (PLANNER / 'AGENTS.md').read_text(encoding='utf-8')
    if name == 'planner_list_days':
        return {'today': today(), 'days': [summary(f) for f in sorted(planner.DATA.glob('????-??-??.json'))]}
    date = args['date']
    if not isinstance(date, str) or not DATE.fullmatch(date):
        raise ValueError('날짜는 YYYY-MM-DD로 적으십시오')
    if name == 'planner_get_day':
        file = planner.DATA / (date + '.json')
        if not file.exists():
            return {'date': date, 'saved': False, 'message': '저장 기록 없음'}
        raw = file.read_bytes()
        return {'date': date, 'saved': True, 'rev': planner.rev_of(raw), 'day': json.loads(raw.decode('utf-8-sig'))}
    if name == 'planner_create_day':
        blocks = args['blocks']
        if isinstance(blocks, list):
            blocks = [{**b, 'spent': b.get('spent', 0), 'score': b.get('score')} if isinstance(b, dict) else b for b in blocks]
        raw = planner.check({'date': date, 'blocks': blocks, 'wrong': [], 'note': args.get('note', '')}, date)
        return {'date': date, 'created': True, 'rev': planner.create(date, raw)}
    return {'date': date, 'replaced': True, 'rev': planner.replace(date, str(args['rev']), planner.check(args['day'], date))}


def call_tool(params):
    name, args = params.get('name'), params.get('arguments') or {}
    if name not in SCHEMAS or not isinstance(args, dict):
        return None
    try:
        got, bad = run(name, args), False
    except (SystemExit, ValueError) as e:
        got, bad = str(e), True
    except Exception:
        log.exception('tool failed')
        got, bad = '서버에서 처리하지 못했습니다', True
    log.info('%s %s %s', name, args.get('date', '') if isinstance(args.get('date', ''), str) else '', 'error' if bad else 'ok')
    text = got if isinstance(got, str) else json.dumps(got, ensure_ascii=False)
    return {'content': [{'type': 'text', 'text': text}], 'isError': bad}


def rpc(msg):
    method, params = msg.get('method'), msg.get('params') or {}
    if not isinstance(params, dict):
        return {'error': {'code': -32602, 'message': 'Invalid params'}}
    if method == 'initialize':
        asked = params.get('protocolVersion')
        return {'result': {
            'protocolVersion': asked if asked in VERSIONS else VERSIONS[0], 'capabilities': {'tools': {'listChanged': False}},
            'serverInfo': {'name': 'planner', 'title': '플래너', 'version': '1.0.0'},
            'instructions': '공부 플래너. 계획을 만들거나 고치기 전에 planner_guide를 읽는다. 기존 날짜는 사용자가 요청했을 때만 고친다.',
        }}
    if method == 'ping':
        return {'result': {}}
    if method == 'tools/list':
        return {'result': {'tools': TOOLS}}
    if method == 'tools/call':
        got = call_tool(params)
        return {'result': got} if got else {'error': {'code': -32602, 'message': 'Unknown tool'}}
    return {'error': {'code': -32601, 'message': 'Method not found'}}


def reply(data, status=200, **more):
    return web.json_response(data, status=status, headers={**NO_STORE, **more})


async def protected(request):
    base = request.app['public']
    return reply({'resource': base + '/mcp', 'authorization_servers': [base], 'scopes_supported': ['planner'], 'bearer_methods_supported': ['header'], 'resource_name': '플래너'})


async def server_info(request):
    base = request.app['public']
    return reply({
        'issuer': base, 'authorization_endpoint': request.app['approve'] + '/authorize', 'token_endpoint': base + '/token', 'registration_endpoint': base + '/register',
        'response_types_supported': ['code'], 'grant_types_supported': ['authorization_code', 'refresh_token'], 'token_endpoint_auth_methods_supported': ['none'],
        'code_challenge_methods_supported': ['S256'], 'scopes_supported': ['planner'], 'authorization_response_iss_parameter_supported': True,
    })


async def register(request):
    try:
        data = json.loads(await request.read())
        uris = data['redirect_uris']
        if not isinstance(uris, list) or not uris or not set(uris) <= CALLBACKS:
            return reply({'error': 'invalid_redirect_uri'}, 400)
    except (ValueError, KeyError, TypeError):
        return reply({'error': 'invalid_client_metadata'}, 400)
    uris = sorted(set(uris))
    client = request.app['store'].sign('client', {'r': uris})
    return reply({
        'client_id': client, 'client_id_issued_at': int(time.time()), 'client_name': 'Claude', 'redirect_uris': uris, 'token_endpoint_auth_method': 'none',
        'grant_types': ['authorization_code', 'refresh_token'], 'response_types': ['code'], 'scope': 'planner',
    }, 201)


async def token(request):
    if request.content_type != 'application/x-www-form-urlencoded':
        return reply({'error': 'invalid_request'}, 400)
    form = {k: v for k, v in (await request.post()).items() if isinstance(v, str)}
    if form.get('resource', request.app['public'] + '/mcp').rstrip('/') != request.app['public'] + '/mcp':
        return reply({'error': 'invalid_target'}, 400)
    store, kind = request.app['store'], form.get('grant_type')
    if kind not in ('authorization_code', 'refresh_token'):
        return reply({'error': 'unsupported_grant_type'}, 400)
    got = store.exchange(form) if kind == 'authorization_code' else store.renew(form)
    log.info('token %s %s', kind, 'ok' if got else 'refused')
    return reply(got) if got else reply({'error': 'invalid_grant'}, 400)


async def mcp(request):
    base = request.app['public']
    origin = request.headers.get('Origin')
    if origin and origin not in ORIGINS:
        return reply({'error': 'origin'}, 403)
    kind, _, bearer = request.headers.get('Authorization', '').partition(' ')
    if kind.lower() != 'bearer' or not request.app['store'].allows(bearer.strip()):
        extra = ', error="invalid_token"' if bearer else ''
        return reply({'error': 'unauthorized'}, 401, **{'WWW-Authenticate': f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource/mcp", scope="planner"{extra}'})
    if request.method != 'POST':
        return web.Response(status=405, headers={'Allow': 'POST'})
    try:
        msg = json.loads(await request.read())
    except ValueError:
        return reply({'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'Parse error'}}, 400)
    if not isinstance(msg, dict) or msg.get('jsonrpc') != '2.0':
        return reply({'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': 'Invalid Request'}}, 400)
    if 'method' not in msg or 'id' not in msg:
        return web.Response(status=202)
    async with request.app['lock']:
        return reply({'jsonrpc': '2.0', 'id': msg['id'], **rpc(msg)})


def page(title, body, status=200):
    text = (
        '<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>' + title + '</title>'
        '<style>:root{color-scheme:light dark}body{font:17px/1.6 system-ui,sans-serif;max-width:30rem;margin:12vh auto;padding:0 20px}h1{font-size:1.5rem;line-height:1.3}'
        'button{font:inherit;font-weight:600;min-height:48px;padding:0 22px;border:0;border-radius:10px;background:#1c1b1a;color:#fff}'
        '@media(prefers-color-scheme:dark){button{background:#ece9e4;color:#161514}}</style><h1>' + title + '</h1>' + body
    )
    return web.Response(text=text, status=status, content_type='text/html', headers={
        **NO_STORE, 'X-Frame-Options': 'DENY', 'Referrer-Policy': 'no-referrer', 'X-Content-Type-Options': 'nosniff',
        'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; form-action 'self' https://claude.ai https://claude.com; frame-ancestors 'none'; base-uri 'none'",
    })


def me(request):
    login = request.headers.get('Tailscale-User-Login', '').lower()
    allow = [str(x).lower() for x in json.loads((ROOT.parent / 'gateway' / 'apps.json').read_text(encoding='utf-8-sig')).get('allow', [])]
    return login if login and login in allow else ''


async def ask(request):
    login = me(request)
    if not login:
        return page('승인할 수 없습니다', '<p>플래너 주인의 Tailscale 기기에서만 승인할 수 있습니다.</p>', 403)
    q, store = request.query, request.app['store']
    client = store.unsign('client', q.get('client_id', ''))
    if not client or q.get('redirect_uri') not in client['r']:
        return page('요청이 올바르지 않습니다', '<p>Claude에서 연결을 다시 시작해 주십시오.</p>', 400)
    fine = q.get('response_type') == 'code' and q.get('code_challenge_method') == 'S256' and re.fullmatch(r'[A-Za-z0-9_-]{43}', q.get('code_challenge', ''))
    if not fine or q.get('resource', request.app['public'] + '/mcp').rstrip('/') != request.app['public'] + '/mcp' or len(q.get('state', '')) > 4096:
        return page('요청이 올바르지 않습니다', '<p>Claude에서 연결을 다시 시작해 주십시오.</p>', 400)
    form = store.sign('form', {'c': q['client_id'], 'r': q['redirect_uri'], 'h': q['code_challenge'], 's': q.get('state', ''), 'u': login, 't': int(time.time())})
    host = html.escape(urlsplit(q['redirect_uri']).hostname)
    return page('Claude에 플래너를 연결할까요?', (
        f'<p><b>{host}</b>의 Claude 계정이 플래너 기록을 읽고, 새 날짜 계획을 만들고, 기존 날짜를 고칠 수 있게 됩니다. 삭제는 할 수 없습니다.</p>'
        '<p>방금 본인이 Claude에서 연결을 누른 경우에만 승인해 주십시오. 다른 사람이 보낸 링크로 들어오셨다면 이 창을 닫으십시오.</p>'
        f'<form method="post" action="authorize"><input type="hidden" name="form" value="{html.escape(form)}"><button>승인하기</button></form>'
    ))


async def approve(request):
    login = me(request)
    origin = request.headers.get('Origin')
    if not login or request.headers.get('Sec-Fetch-Site', 'same-origin') != 'same-origin' or (origin and origin not in ('null', request.app['approve_origin'])):
        return page('승인할 수 없습니다', '<p>이 화면에서 다시 시도해 주십시오.</p>', 403)
    store = request.app['store']
    x = store.unsign('form', (await request.post()).get('form', ''))
    if not x or x['u'] != login or time.time() - x['t'] > 600:
        return page('시간이 지났습니다', '<p>Claude에서 연결을 다시 시작해 주십시오.</p>', 400)
    now = time.time()
    store.codes = {k: v for k, v in store.codes.items() if v['until'] > now}
    code = secrets.token_urlsafe(32)
    store.codes[digest(code)] = {'client': x['c'], 'redirect': x['r'], 'challenge': x['h'], 'until': now + CODE_FOR}
    log.info('approved by %s', login)
    back = {'code': code, 'iss': request.app['public'], **({'state': x['s']} if x['s'] else {})}
    return web.Response(status=303, headers={**NO_STORE, 'Location': x['r'] + '?' + urlencode(back)})


@web.middleware
async def host_only(request, handler):
    if request.host.lower() not in request.app['hosts']:
        return web.Response(status=421, text='unknown host\n')
    return await handler(request)


def make(store, public, approve_at, hosts, extra):
    app = web.Application(client_max_size=512 * 1024, middlewares=[host_only])
    parts = urlsplit(approve_at)
    app.update({'store': store, 'public': public, 'approve': approve_at, 'approve_origin': f'{parts.scheme}://{parts.netloc}', 'hosts': hosts, 'lock': asyncio.Lock()})
    app.add_routes(extra)
    return app


async def serve(args):
    store = Store(Path(args.state))
    path = urlsplit(args.approve).path
    outside = make(store, args.public, args.approve, {urlsplit(args.public).netloc.lower()}, [
        web.get('/.well-known/oauth-protected-resource', protected), web.get('/.well-known/oauth-protected-resource/mcp', protected),
        web.get('/.well-known/oauth-authorization-server', server_info), web.post('/register', register), web.post('/token', token), web.route('*', '/mcp', mcp),
    ])
    inside = make(store, args.public, args.approve, {urlsplit(args.approve).netloc.lower()}, [web.get(path + '/authorize', ask), web.post(path + '/authorize', approve)])
    for app, port in ((outside, args.port), (inside, args.port + 1)):
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, '127.0.0.1', port).start()
    log.info('ready %s', args.public)
    await asyncio.Event().wait()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--public', required=True)
    ap.add_argument('--approve', required=True)
    ap.add_argument('--port', type=int, default=8740)
    ap.add_argument('--state', default=str(Path.home() / '.local/state/planner-connector'))
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    try:
        asyncio.run(serve(args))
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
