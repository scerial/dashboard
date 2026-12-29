import argparse
import json
import os
import re
import threading
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent
STATE = ROOT / 'state'
LOCK = threading.Lock()
MARKS = re.compile(r'^/api/marks/([a-z0-9-]{1,40})(?:/(\d{1,4}))?$')
PAGES = re.compile(r'^/(index\.html|(ui|data)/[^\\]+\.(css|js|json|png))?$')
VALUES = ('again', 'cue', 'known', None)
PICKS = (1, 2, 3, 4, 5, None)
WHO = re.compile(r'^[a-z0-9]{1,20}$')


def folder(who):
    return STATE if who == 'main' else STATE / 'profiles' / who


def load(who, exam):
    path = folder(who) / f'{exam}.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def save(who, exam, marks):
    folder(who).mkdir(parents=True, exist_ok=True)
    path = folder(who) / f'{exam}.json'
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(marks, indent=1), encoding='utf-8')
    os.replace(tmp, path)


class Handler(SimpleHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    extensions_map = {
        '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
        '.json': 'application/json; charset=utf-8', '.png': 'image/png', '': 'application/octet-stream',
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        self.send_header('Cache-Control', 'no-cache')
        super().end_headers()

    def hosts(self):
        port = self.server.server_address[1]
        return {f'localhost:{port}', f'127.0.0.1:{port}'}

    def reply(self, code, data):
        self.write(code, 'application/json; charset=utf-8', json.dumps(data).encode())

    def write(self, code, kind, body):
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def route(self):
        path = unquote(urlsplit(self.path).path)
        if self.headers.get('Host', '').lower() not in self.hosts():
            self.close_connection = True
            self.reply(421, {'error': 'host'})
            return None
        self.who = self.headers.get('X-Profile') or 'main'
        if not WHO.match(self.who):
            self.close_connection = True
            self.reply(400, {'error': 'profile'})
            return None
        return path

    def do_GET(self):
        path = self.route()
        if path is None:
            return
        hit = MARKS.match(path)
        if hit and not hit[2]:
            with LOCK:
                marks = load(self.who, hit[1])
            self.reply(200, marks)
        elif path in ('/', '/index.html') and self.headers.get('X-Profile'):
            page = (ROOT / 'index.html').read_text(encoding='utf-8')
            self.write(200, 'text/html; charset=utf-8', page.replace('<html lang="ko">', f'<html lang="ko" data-profile="{self.who}">', 1).encode())
        elif path == '/data/exams.json' and self.who != 'main':
            exams = json.loads((ROOT / 'data' / 'exams.json').read_text(encoding='utf-8'))
            self.reply(200, [{k: v for k, v in x.items() if k != 'attempt'} for x in exams])
        elif PAGES.match(path) and '..' not in path:
            super().do_GET()
        else:
            self.reply(404, {'error': 'not found'})

    def do_HEAD(self):
        path = self.route()
        if path is None:
            return
        if PAGES.match(path) and '..' not in path:
            super().do_HEAD()
        else:
            self.send_error(404)

    def do_PUT(self):
        path = self.route()
        if path is None:
            return
        size = int(self.headers.get('Content-Length') or 0)
        hit = MARKS.match(path)
        origin = self.headers.get('Origin')
        if not hit or not hit[2] or not 0 < size < 1000 or (origin and urlsplit(origin).netloc.lower() not in self.hosts()):
            self.close_connection = True
            self.reply(400, {'error': 'request'})
            return
        try:
            data = json.loads(self.rfile.read(size))
            value, at = data['v'], int(data['at'])
            if value not in VALUES or ('pick' in data and data['pick'] not in PICKS) or not isinstance(data.get('guess', False), bool):
                raise ValueError
        except (ValueError, KeyError, TypeError, OverflowError):
            self.reply(400, {'error': 'json'})
            return
        with LOCK:
            marks = load(self.who, hit[1])
            was = marks.get(hit[2], {})
            if at >= was.get('at', 0):
                marks[hit[2]] = {'v': value, 'pick': data.get('pick', was.get('pick')), 'guess': data.get('guess', was.get('guess', False)), 'at': at}
                save(self.who, hit[1], marks)
        self.reply(200, {'ok': True})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8730)
    ap.add_argument('--open', action='store_true')
    args = ap.parse_args()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    url = f'http://localhost:{args.port}/'
    print(url, flush=True)
    if args.open:
        webbrowser.open(url)
    server.serve_forever()


if __name__ == '__main__':
    main()
