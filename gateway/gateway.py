import argparse
import asyncio
import ctypes
import html
import json
import logging
import logging.handlers
import os
import re
import subprocess
from ctypes import wintypes
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import aiohttp
from aiohttp import WSMsgType, web
from multidict import CIMultiDict

import profiles

HERE = Path(__file__).resolve().parent
ID_RE = re.compile(r'^[a-z0-9][a-z0-9-]{0,30}$')
HOST_RE = re.compile(r'^(localhost|127\.0\.0\.1|\[::1\]|([a-z0-9-]+\.)+ts\.net)(:\d+)?$')
RESERVED = {'_gw'}
COOKIE = 'gw_app'
SAFE = {'GET', 'HEAD', 'OPTIONS'}
HOP = {'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'te', 'trailer', 'transfer-encoding', 'upgrade'}
WS_SKIP = {'sec-websocket-key', 'sec-websocket-version', 'sec-websocket-extensions', 'sec-websocket-protocol', 'sec-websocket-accept'}


def is_allowed(login, via_tailscale, allow):
    if not via_tailscale:
        return True
    return bool(login) and login in allow


class Registry:
    def __init__(self, path):
        self.path = path
        self.stamp = None
        self.apps = {}
        self.allow = []
        self.hours = 12.0
        self.error = ''

    def refresh(self):
        try:
            stamp = self.path.stat().st_mtime_ns
        except OSError as e:
            self.error = str(e)
            return
        if stamp == self.stamp:
            return
        self.stamp = stamp
        try:
            data = json.loads(self.path.read_text(encoding='utf-8-sig'))
            apps = {}
            for a in data.get('apps', []):
                key = str(a['id'])
                if not ID_RE.match(key) or key in RESERVED or key in apps:
                    raise ValueError('invalid or duplicate id: ' + key)
                t = urlsplit(a['target'])
                if t.scheme not in ('http', 'https') or not t.netloc:
                    raise ValueError('invalid target for ' + key)
                start = a.get('start')
                if start is not None:
                    cmd = start['cmd']
                    if not isinstance(cmd, list) or not cmd or not all(isinstance(x, str) for x in cmd):
                        raise ValueError('invalid start for ' + key)
                    start = {'cmd': cmd, 'cwd': str(start.get('cwd') or '.')}
                apps[key] = {
                    'id': key,
                    'name': str(a.get('name') or key),
                    'desc': str(a.get('desc') or ''),
                    'target': a['target'].rstrip('/'),
                    'split': t,
                    'start': start,
                }
            allow = [str(x).lower() for x in data.get('allow', [])]
            hours = float(data.get('session_hours', 12))
            if not 0 < hours <= 720:
                raise ValueError('session_hours must be between 0 and 720')
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            self.error = str(e)
            return
        self.apps, self.allow, self.hours, self.error = apps, allow, hours, ''


def seg_of(path):
    parts = path.split('/', 2)
    return parts[1] if len(parts) > 1 else ''


def hosts_of(request):
    forwarded = request.headers.get('X-Forwarded-Host', '').lower()
    return {request.host.lower(), forwarded} - {''}


def same_origin(request):
    origin = request.headers.get('Origin')
    if not origin:
        return True
    return urlsplit(origin).netloc.lower() in hosts_of(request)


def resolve(request, apps):
    raw = request.rel_url.raw_path
    seg = seg_of(raw)
    if seg in apps:
        return apps[seg], raw[len(seg) + 1:], 'prefix'
    ref = request.headers.get('Referer')
    if ref:
        r = urlsplit(ref)
        if r.netloc.lower() in hosts_of(request):
            hit = seg_of(r.path)
            if hit in apps:
                return apps[hit], raw, 'referer'
    if raw != '/':
        hit = request.cookies.get(COOKIE)
        if hit in apps:
            return apps[hit], raw, 'cookie'
    return None


def rewrite_location(loc, app):
    t = app['split']
    p = urlsplit(loc)
    if p.scheme or p.netloc:
        if p.netloc.lower() != t.netloc.lower():
            return loc
    elif not p.path.startswith('/'):
        return loc
    return urlunsplit(('', '', '/' + app['id'] + (p.path or '/'), p.query, p.fragment))


def rewrite_referer(ref, app, origin):
    r = urlsplit(ref)
    path = r.path
    pre = '/' + app['id']
    if path == pre or path.startswith(pre + '/'):
        path = path[len(pre):] or '/'
    return origin + path + ('?' + r.query if r.query else '')


def upstream_headers(request, app, ws):
    t = app['split']
    origin = t.scheme + '://' + t.netloc
    out = CIMultiDict()
    for k, v in request.headers.items():
        lk = k.lower()
        if lk in HOP or lk in ('host', 'x-profile') or (ws and lk in WS_SKIP):
            continue
        if lk == 'cookie':
            kept = [c for c in v.split('; ') if not c.startswith((COOKIE + '=', profiles.COOKIE + '=', profiles.OLD_COOKIE + '='))]
            if kept:
                out[k] = '; '.join(kept)
            continue
        if lk == 'origin':
            out[k] = origin
        elif lk == 'referer':
            out[k] = rewrite_referer(v, app, origin)
        else:
            out[k] = v
    out['Host'] = t.netloc
    out['X-Forwarded-Prefix'] = '/' + app['id']
    out[profiles.HEADER] = request['profile']['id']
    out.setdefault('X-Forwarded-Host', request.host)
    out.setdefault('X-Forwarded-Proto', request.scheme)
    out.setdefault('X-Forwarded-For', request.remote or '')
    return out


def page(status, title, text):
    body = (
        '<!doctype html><html lang="ko"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>' + html.escape(title) + '</title>'
        '<style>body{font:16px/1.6 system-ui,sans-serif;max-width:32rem;margin:15vh auto;padding:0 16px;'
        'background:#fff;color:#1c1b1a}@media(prefers-color-scheme:dark){body{background:#161514;color:#ece9e4}}'
        'a{color:inherit}</style>'
        '<h1>' + html.escape(title) + '</h1><p>' + html.escape(text) + '</p><p><a href="/">앱 목록으로 가기</a></p>'
    )
    return web.Response(status=status, text=body, content_type='text/html', charset='utf-8', headers={'Cache-Control': 'no-store'})


def bad_gateway(app):
    return page(502, app['name'] + ' 앱에 연결하지 못했습니다', '앱이 꺼져 있거나 아직 시작 중일 수 있습니다. 앱을 켠 뒤 새로고침해 주세요.')


async def relay_ws(request, app, url):
    protos = [p.strip() for p in request.headers.get('Sec-WebSocket-Protocol', '').split(',') if p.strip()]
    headers = upstream_headers(request, app, True)
    session = request.app['session']
    try:
        async with session.ws_connect('ws' + url[4:], headers=headers, protocols=protos, max_msg_size=0) as up:
            server = web.WebSocketResponse(protocols=[up.protocol] if up.protocol else (), max_msg_size=0)
            await server.prepare(request)

            async def pump(src, dst):
                async for msg in src:
                    if msg.type == WSMsgType.TEXT:
                        await dst.send_str(msg.data)
                    elif msg.type == WSMsgType.BINARY:
                        await dst.send_bytes(msg.data)
                    else:
                        break
                await dst.close()

            tasks = [asyncio.create_task(pump(server, up)), asyncio.create_task(pump(up, server))]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await server.close()
            return server
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
        return bad_gateway(app)


async def proxy(request, app, path, how):
    ws = request.headers.get('Upgrade', '').lower() == 'websocket'
    if (request.method not in SAFE or ws) and not same_origin(request):
        return page(403, '요청을 처리할 수 없습니다', '다른 사이트에서 보낸 요청이라 막았습니다.')
    qs = request.rel_url.raw_query_string
    url = app['target'] + path + ('?' + qs if qs else '')
    if ws:
        return await relay_ws(request, app, url)
    headers = upstream_headers(request, app, False)
    session = request.app['session']
    resp = None
    try:
        async with session.request(
            request.method, url, headers=headers,
            data=request.content if request.can_read_body else None,
            allow_redirects=False,
        ) as up:
            resp = web.StreamResponse(status=up.status, reason=up.reason)
            for k, v in up.headers.items():
                lk = k.lower()
                if lk in HOP:
                    continue
                resp.headers.add(k, rewrite_location(v, app) if lk == 'location' else v)
            if how == 'prefix' and request.cookies.get(COOKIE) != app['id']:
                resp.set_cookie(COOKIE, app['id'], path='/', samesite='Lax', httponly=True)
            await resp.prepare(request)
            if request.method != 'HEAD':
                async for chunk in up.content.iter_any():
                    await resp.write(chunk)
            await resp.write_eof()
            return resp
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
        if resp is None or not resp.prepared:
            return bad_gateway(app)
        if request.transport:
            request.transport.close()
        return resp


async def probe(app):
    t = app['split']
    port = t.port or (443 if t.scheme == 'https' else 80)
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(t.hostname, port, happy_eyeballs_delay=0.05), 2.0)
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    return True


async def status(request):
    registry = request.app['registry']
    apps = list(registry.apps.values())
    ups = await asyncio.gather(*(probe(a) for a in apps))
    rows = [{'id': a['id'], 'name': a['name'], 'desc': a['desc'], 'icon': icon_url(a['id']), 'up': up} for a, up in zip(apps, ups)]
    me = profiles.current(request)
    return web.json_response({'apps': rows, 'error': registry.error, 'me': me and request.app['profiles'].view(me)}, headers={'Cache-Control': 'no-store'})


def icon_url(key):
    try:
        return '/_gw/icon/' + key + '?v=' + str((HERE / 'icons' / (key + '.svg')).stat().st_mtime_ns)
    except OSError:
        return ''


async def icon(request):
    key = request.match_info['id']
    if not ID_RE.match(key):
        raise web.HTTPNotFound()
    try:
        body = (HERE / 'icons' / (key + '.svg')).read_bytes()
    except OSError:
        raise web.HTTPNotFound()
    return web.Response(body=body, content_type='image/svg+xml', headers={
        'Cache-Control': 'private, max-age=86400', 'X-Content-Type-Options': 'nosniff',
        'Content-Security-Policy': "default-src 'none'; sandbox",
    })


async def touch_icon(request):
    key = request.match_info.get('id', '_gw')
    if key not in RESERVED and not ID_RE.match(key):
        raise web.HTTPNotFound()
    try:
        body = (HERE / 'icons' / (key + '.png')).read_bytes()
    except OSError:
        raise web.HTTPNotFound()
    return web.Response(body=body, content_type='image/png', headers={'Cache-Control': 'no-cache', 'X-Content-Type-Options': 'nosniff'})


async def health(request):
    return web.Response(text='ok\n')


async def landing(request):
    return web.Response(text=LANDING, content_type='text/html', charset='utf-8', headers={'Cache-Control': 'no-store'})


async def entry(request):
    apps = request.app['registry'].apps
    raw = request.rel_url.raw_path
    seg = seg_of(raw)
    if seg in apps and raw == '/' + seg:
        qs = request.rel_url.raw_query_string
        raise web.HTTPTemporaryRedirect(raw + '/' + ('?' + qs if qs else ''))
    hit = resolve(request, apps)
    home = raw == '/' and request.method in ('GET', 'HEAD')
    request['profile'] = profiles.current(request)
    if (hit or home) and request['profile'] is None:
        return profiles.ask(request) if home or profiles.navigating(request) else profiles.missing()
    if hit:
        profiles.touch(request)
        return await proxy(request, *hit)
    if home:
        if not profiles.arrived(request):
            return profiles.ask(request)
        profiles.touch(request)
        return await landing(request)
    return page(404, '찾을 수 없는 주소입니다', '등록되지 않은 앱이거나 없는 경로입니다.')


@web.middleware
async def guard(request, handler):
    request.app['registry'].refresh()
    request.app['profiles'].refresh()
    if not HOST_RE.match(request.host.lower()):
        return web.Response(status=421, text='unknown host\n')
    login = request.headers.get('Tailscale-User-Login', '').lower()
    via = 'X-Forwarded-For' in request.headers
    if not is_allowed(login, via, request.app['registry'].allow):
        return page(403, '접근할 수 없습니다', '이 게이트웨이는 허용된 계정만 쓸 수 있습니다.')
    return await handler(request)


class _Basic(ctypes.Structure):
    _fields_ = [
        ('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
        ('LimitFlags', wintypes.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
        ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
        ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD), ('SchedulingClass', wintypes.DWORD),
    ]


class _IO(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in (
        'ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
        'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]


class _Ext(ctypes.Structure):
    _fields_ = [
        ('BasicLimitInformation', _Basic), ('IoInfo', _IO), ('ProcessMemoryLimit', ctypes.c_size_t),
        ('JobMemoryLimit', ctypes.c_size_t), ('PeakProcessMemoryUsed', ctypes.c_size_t),
        ('PeakJobMemoryUsed', ctypes.c_size_t),
    ]


def make_job():
    if os.name != 'nt':
        return None
    try:
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        job = k.CreateJobObjectW(None, None)
        info = _Ext()
        info.BasicLimitInformation.LimitFlags = 0x2000
        if not job or not k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
    except (OSError, AttributeError) as e:
        logging.warning('job object unavailable, child apps will outlive the gateway: %s', e)
        return None
    return k, job


def spawn(app, base, job):
    spec = app['start']
    logs = HERE / 'logs'
    logs.mkdir(exist_ok=True)
    with open(logs / (app['id'] + '.log'), 'ab') as out:
        try:
            proc = subprocess.Popen(
                spec['cmd'], cwd=(base / spec['cwd']).resolve(),
                stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                creationflags=0x08000000 if os.name == 'nt' else 0,
            )
        except OSError as e:
            logging.warning('could not start %s: %s', app['id'], e)
            return
    if job:
        job[0].AssignProcessToJobObject(job[1], int(proc._handle))
    logging.info('started %s (pid %s)', app['id'], proc.pid)


async def launch_ctx(app):
    if app['autostart']:
        registry = app['registry']
        job = make_job()
        for a in list(registry.apps.values()):
            if not a['start']:
                continue
            if await probe(a):
                logging.info('%s is already running, leaving it alone', a['id'])
            else:
                spawn(a, registry.path.parent, job)
        app['job'] = job
    yield


async def session_ctx(app):
    app['session'] = aiohttp.ClientSession(
        auto_decompress=False,
        cookie_jar=aiohttp.DummyCookieJar(),
        timeout=aiohttp.ClientTimeout(total=None, connect=5),
        skip_auto_headers=('Accept', 'Accept-Encoding', 'User-Agent', 'Content-Type'),
        connector=aiohttp.TCPConnector(limit=0),
    )
    yield
    await app['session'].close()
    app['sessions'].save()


def build(config, autostart=True):
    app = web.Application(middlewares=[guard])
    app['registry'] = Registry(config)
    app['registry'].refresh()
    app['profiles'] = profiles.Profiles(config.resolve().parent)
    app['sessions'] = profiles.Sessions(config.resolve().parent, lambda: app['registry'].hours)
    app['autostart'] = autostart
    app.cleanup_ctx.append(session_ctx)
    app.cleanup_ctx.append(launch_ctx)
    app.router.add_get('/_gw/health', health)
    app.router.add_get('/_gw/status', status)
    app.router.add_get('/_gw/icon/{id}', icon)
    app.router.add_get('/_gw/touch/{id}.png', touch_icon)
    app.router.add_get(r'/apple-touch-icon{size:[0-9a-z-]*}.png', touch_icon)
    app.router.add_routes(profiles.routes(same_origin))
    app.router.add_route('*', '/{tail:.*}', entry)
    return app


LANDING = r'''<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>앱 게이트웨이</title>
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Cdefs%3E%3ClinearGradient id='ddg' x1='0' y1='0' x2='0' y2='1'%3E%3Cstop offset='0' stop-color='%23fff7e8'/%3E%3Cstop offset='1' stop-color='%23ffc777'/%3E%3C/linearGradient%3E%3ClinearGradient id='ddd' x1='0' y1='0' x2='1' y2='0'%3E%3Cstop offset='0' stop-color='%23e07f1b'/%3E%3Cstop offset='1' stop-color='%23f7a144'/%3E%3C/linearGradient%3E%3ClinearGradient id='ddf' x1='0' y1='0' x2='0' y2='1'%3E%3Cstop offset='0' stop-color='%235b606b'/%3E%3Cstop offset='1' stop-color='%2325272b'/%3E%3C/linearGradient%3E%3C/defs%3E%3Crect x='8' y='3' width='48' height='58' rx='7' fill='url(%23ddf)'/%3E%3Crect x='8.8' y='3.8' width='46.4' height='56.4' rx='6.4' fill='none' stroke='%23ffffff' stroke-opacity='0.3' stroke-width='1.6'/%3E%3Cpolygon points='16,11 48,11 48,61 16,61' fill='url(%23ddg)'/%3E%3Cpolygon points='16,11 35,17 35,63.5 16,61' fill='url(%23ddd)'/%3E%3Cpolygon points='35,17 38,16.4 38,61.8 35,63.5' fill='%238a4405'/%3E%3Ccircle cx='30' cy='40' r='2.8' fill='%23fff6e6'/%3E%3C/svg%3E">
<link rel="apple-touch-icon" href="/_gw/touch/_gw.png">
<style>
:root{--bg:#faf8f5;--card:#fff;--ink:#1c1b1a;--mute:#6b665f;--line:#e4dfd7;--up:#15803d;--down:#9a948a;--accent:#c2410c}
@media(prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#161514;--card:#1f1d1b;--ink:#ece9e4;--mute:#a09a90;--line:#33302c;--up:#4ade80;--down:#6f6a62;--accent:#fb923c}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 system-ui,-apple-system,"Segoe UI","Malgun Gothic",sans-serif}
main{max-width:44rem;margin:0 auto;padding:48px 16px 64px}
h1{margin:0 0 4px;font-size:1.5rem;letter-spacing:-.01em}
.sub{word-break:keep-all}
.head{display:flex;align-items:flex-start;justify-content:space-between;gap:16px}
#me{flex:none;display:flex;align-items:center;gap:10px;min-height:44px;max-width:45%;color:var(--mute);text-decoration:none;font-size:.94rem}
#me[hidden]{display:none}
#me span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#me img{flex:none;width:44px;height:44px;border-radius:50%;object-fit:cover}
#me:hover,#me:focus-visible{color:var(--ink);outline:none}
#me:hover img,#me:focus-visible img{box-shadow:0 0 0 2px var(--bg),0 0 0 4px var(--accent)}
.sub{margin:0 0 28px;color:var(--mute);font-size:.94rem}
#list{display:grid;gap:12px}
a.card{display:grid;grid-template-columns:1fr auto;gap:2px 16px;padding:16px 18px;background:var(--card);border:1px solid var(--line);border-radius:12px;color:inherit;text-decoration:none;transition:border-color .15s,transform .15s}
a.card:hover,a.card:focus-visible{border-color:var(--accent);transform:translateY(-1px);outline:none}
.name{font-weight:600}
a.card.pic{grid-template-columns:48px 1fr auto}
.pic img{grid-column:1;grid-row:1/span 3;align-self:center;width:48px;height:48px}
.pic .name{grid-column:2}
.desc{grid-column:1;color:var(--mute);font-size:.9rem}
.path{grid-column:1;color:var(--mute);font:.8rem ui-monospace,Consolas,monospace}
.state{grid-row:1;grid-column:2;display:flex;align-items:center;gap:7px;font-size:.85rem;color:var(--mute)}
.dot{width:9px;height:9px;border-radius:50%;background:var(--down)}
.pic .desc,.pic .path{grid-column:2}
.pic .state{grid-column:3}
.up .dot{background:var(--up)}
.up .state{color:var(--up)}
#note{margin-top:20px;color:var(--mute);font-size:.9rem}
#note.err{color:#b91c1c}
#edge{position:fixed;top:0;left:0;right:0;z-index:15;height:calc(env(safe-area-inset-top,0px) + 12px);background-color:var(--bg)}#edge[hidden]{display:none}
</style>
<div id="edge" aria-hidden="true" hidden></div><script>document.getElementById('edge').hidden=!navigator.standalone</script>
<main>
<div class="head"><div>
<h1>앱 게이트웨이</h1>
<p class="sub">이 PC에서 돌아가는 앱을 한곳에서 엽니다.</p>
</div><a id="me" href="/_gw/profiles" hidden><span></span><img alt=""></a></div>
<div id="list"></div>
<p id="note"></p>
</main>
<script>
const list=document.getElementById('list'),note=document.getElementById('note');
const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e};
async function load(){
  try{
    const r=await fetch('/_gw/status',{cache:'no-store'});
    const d=await r.json();
    if(!d.me)return location.replace('/_gw/profiles');
    const me=document.getElementById('me'),pic=me.querySelector('img');
    me.hidden=false;me.setAttribute('aria-label',d.me.name+' 프로필, 눌러서 바꾸기');me.querySelector('span').textContent=d.me.name;
    if(pic.getAttribute('src')!==d.me.avatar)pic.src=d.me.avatar;
    list.replaceChildren();
    for(const a of d.apps){
      const c=el('a','card'+(a.up?' up':''));
      c.href='/'+a.id+'/';
      if(a.icon){const i=el('img');i.src=a.icon;i.alt='';c.classList.add('pic');c.append(i)}
      c.append(el('span','name',a.name));
      const s=el('span','state');
      s.append(el('span','dot'),el('span','',a.up?'실행 중':'꺼져 있음'));
      c.append(s);
      if(a.desc)c.append(el('span','desc',a.desc));
      c.append(el('span','path','/'+a.id+'/'));
      list.append(c);
    }
    if(d.error){note.className='err';note.textContent='apps.json을 읽지 못해 이전 목록을 보여 드립니다: '+d.error}
    else{note.className='';note.textContent=d.apps.length?'':'등록된 앱이 없습니다. apps.json에 앱을 추가해 주세요.'}
  }catch(e){note.className='err';note.textContent='목록을 불러오지 못했습니다.'}
}
load();setInterval(load,5000);
</script>
</html>'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=8707)
    ap.add_argument('--config', default=str(HERE / 'apps.json'))
    ap.add_argument('--no-start', action='store_true')
    args = ap.parse_args()
    (HERE / 'logs').mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format='%(asctime)s %(message)s',
        handlers=[
            logging.StreamHandler(),
            logging.handlers.RotatingFileHandler(HERE / 'logs' / 'gateway.log', maxBytes=1_000_000, backupCount=3, encoding='utf-8'),
        ],
    )
    web.run_app(
        build(Path(args.config), not args.no_start), host=args.host, port=args.port,
        access_log_format='%{Tailscale-User-Login}i "%r" %s %Tfs',
    )


if __name__ == '__main__':
    main()
