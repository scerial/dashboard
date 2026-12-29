import base64
import hashlib
import re

from aiohttp import web

COLORS = ('#2f6fc2', '#c8590b', '#7a55c7', '#0f7d74', '#b93d62', '#55702a')


class Refused(Exception):
    def __init__(self, status, text):
        super().__init__(text)
        self.status = status


def hash_of(text):
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode() + "'"


def policy(scripts, form="'self'"):
    return (
        "default-src 'none'; script-src " + scripts + "; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; "
        "img-src 'self' data:; connect-src 'self'; form-action " + form + "; frame-ancestors 'none'; base-uri 'none'"
    )


def text_of(data, name, most):
    value = data.get(name)
    if not isinstance(value, str) or len(value) > most:
        raise Refused(400, '입력한 내용을 확인해 주세요.')
    return value


def reply(code, data):
    return web.json_response(data, status=code, headers={'Cache-Control': 'no-store'})


def ip_of(request):
    return request.headers.get('X-Forwarded-For', request.remote or '').split(',')[-1].strip()[:64]


def from_here(request):
    origin = request.headers.get('Origin')
    return request.headers.get('Sec-Fetch-Site', 'same-origin') in ('same-origin', 'none') and (not origin or origin == request.app['site'])


def html_page(text, status=200, own='', form="'self'"):
    scripts = re.findall(r'<script>(.*?)</script>', text, re.S)
    return web.Response(text=text, status=status, content_type='text/html', headers={'Cache-Control': 'no-store', 'Content-Security-Policy': policy(' '.join([own, *map(hash_of, scripts)]).strip() or "'none'", form)})


def face(color, size=30):
    return (
        f'<svg viewBox="0 0 64 64" width="{size}" height="{size}" aria-hidden="true"><circle cx="32" cy="32" r="32" fill="{color}"/><g fill="#fff"><circle cx="22.4" cy="27.5" r="3.5"/><circle cx="41.6" cy="27.5" r="3.5"/></g>'
        '<path d="M20.5 37.8Q32 48.6 43.5 37.8" fill="none" stroke="#fff" stroke-width="3.9" stroke-linecap="round"/></svg>'
    )
