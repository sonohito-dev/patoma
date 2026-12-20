"""PATOMA household web app. Start with python3 -m app.server --help."""
import argparse
from contextlib import closing
from datetime import date, datetime
from getpass import getpass
import hashlib
import hmac
from http import HTTPStatus
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import ssl
import time
import uuid

from . import proposals

ROOT = Path(__file__).resolve().parent
DEFAULT_DB = ROOT.parent / 'data' / 'patoma.sqlite3'
SESSION_SECONDS = 7 * 86400
SCHEMA = """
CREATE TABLE users (
 id INTEGER PRIMARY KEY CHECK(id IN (1,2)), name TEXT NOT NULL UNIQUE,
 salt BLOB NOT NULL, password_hash BLOB NOT NULL, failures INTEGER DEFAULT 0,
 retry_after INTEGER DEFAULT 0);
CREATE TABLE sessions (
 token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires INTEGER NOT NULL);
CREATE TABLE messages (
 id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), body TEXT NOT NULL,
 created INTEGER NOT NULL);
CREATE TABLE items (
 id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('event','task')), title TEXT NOT NULL,
 day TEXT NOT NULL, clock TEXT NOT NULL, note TEXT NOT NULL, done INTEGER NOT NULL,
 version INTEGER NOT NULL);
"""


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, maxmem=64 << 20)


def connection(path):
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    return db


def initialize(path, accounts):
    if len(accounts) != 2 or accounts[0][0] == accounts[1][0]:
        raise ValueError('異なる2名のログイン名を指定してください。')
    rows = []
    for name, password in accounts:
        if not name.strip() or len(name) > 40 or not 12 <= len(password) <= 256:
            raise ValueError('名前は1〜40文字、パスワードは12〜256文字です。')
        salt = secrets.token_bytes(16)
        rows.append((name.strip(), salt, password_hash(password, salt)))
    path.parent.mkdir(parents=True, exist_ok=True)
    # Reserve the name exclusively, including on repeated setup.
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    try:
        with closing(connection(path)) as db, db:
            db.executescript(SCHEMA)
            db.executemany('INSERT INTO users(name,salt,password_hash) VALUES(?,?,?)', rows)
    except Exception:
        path.unlink()
        raise


class Problem(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def field(data, key, maximum, required=True):
    value = data.get(key)
    if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
        raise Problem(400, '入力内容を確認してください。')
    return value.strip()


def item_values(data):
    kind = data.get('kind')
    day = field(data, 'day', 10, kind == 'event')
    clock = field(data, 'clock', 5, False)
    done = data.get('done')
    try:
        if day and date.fromisoformat(day).isoformat() != day:
            raise ValueError
        if clock and datetime.strptime(clock, '%H:%M').strftime('%H:%M') != clock:
            raise ValueError
    except ValueError:
        raise Problem(400, '日付または時刻を確認してください。') from None
    if kind not in ('event', 'task') or type(done) is not bool or (kind == 'event' and done) or (clock and not day):
        raise Problem(400, '種別・日付・完了状態を確認してください。')
    return kind, field(data, 'title', 160), day, clock, field(data, 'note', 2000, False), int(done)


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def setup(self):
        # A slow TLS client must not block other devices in the accept loop.
        self.request.settimeout(self.timeout)
        self.request = self.server.tls.wrap_socket(self.request, server_side=True)
        super().setup()

    def finish(self):
        try:
            super().finish()
        finally:
            try:
                self.connection.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            self.connection.close()

    def log_message(self, *args):
        pass  # Household content, tokens and network addresses stay out of logs.

    def respond(self, status, body, content_type='application/json', cookie=None):
        if content_type == 'application/json':
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        if cookie is not None:
            self.send_header('Set-Cookie', f'{self.server.cookie_name}={cookie}; Max-Age={SESSION_SECONDS if cookie else 0}; Path=/; HttpOnly; Secure; SameSite=Strict')
        self.end_headers()
        self.wfile.write(body)

    def session_key(self):
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get('Cookie', ''))
        except CookieError:
            return ''
        token = jar.get(self.server.cookie_name)
        return hashlib.sha256(token.value.encode()).hexdigest() if token else ''

    def login(self, db, data):
        name = field(data, 'name', 40)
        password = data.get('password')
        if not isinstance(password, str) or len(password) > 256:
            raise Problem(400, '入力内容を確認してください。')
        db.execute('BEGIN IMMEDIATE')
        user = db.execute('SELECT * FROM users WHERE name=?', (name,)).fetchone()
        now = int(time.time())
        if user and user['retry_after'] > now:
            raise Problem(429, 'しばらく待ってからログインしてください。')
        digest = password_hash(password, user['salt'] if user else bytes(16))
        if not user or not hmac.compare_digest(digest, user['password_hash']):
            if user:
                failures = user['failures'] + 1
                db.execute('UPDATE users SET failures=?,retry_after=? WHERE id=?',
                           (failures, now + (60 if failures >= 5 else 0), user['id']))
                db.commit()
            raise Problem(401, '名前またはパスワードを確認してください。')
        token = secrets.token_urlsafe(32)
        db.execute('UPDATE users SET failures=0,retry_after=0 WHERE id=?', (user['id'],))
        db.execute('DELETE FROM sessions WHERE expires<=? OR token=?', (now, self.session_key()))
        db.execute('INSERT INTO sessions VALUES(?,?,?)',
                   (hashlib.sha256(token.encode()).hexdigest(), user['id'], now + SESSION_SECONDS))
        return {'name': name}, token

    def api(self, db, data):
        if self.command == 'POST' and self.path == '/api/login':
            return self.login(db, data)
        user = db.execute('SELECT u.id,u.name FROM sessions s JOIN users u ON s.user_id=u.id WHERE token=? AND expires>?',
                          (self.session_key(), int(time.time()))).fetchone()
        if not user:
            raise Problem(401, 'ログインしてください。')
        if self.command == 'GET' and self.path == '/api/state':
            db.execute('BEGIN')
            messages = db.execute('SELECT m.id,u.name,m.body,m.created FROM messages m JOIN users u ON u.id=m.user_id ORDER BY m.rowid DESC LIMIT 200')
            chat = list(reversed([dict(row) for row in messages]))
            items = [dict(row) for row in db.execute('SELECT * FROM items ORDER BY day,clock,title,id')]
            return {'name': user['name'], 'messages': chat, 'items': items, 'user_id':user['id'],
                    'users':[dict(r) for r in db.execute('SELECT id,name FROM users ORDER BY id')],
                    'proposals':proposals.pending(db)}, None
        if self.command == 'POST' and self.path == '/api/proposals':
            proposals.decide(db,user['id'],data,item_values,Problem)
            return {}, None
        if self.command != 'POST':
            raise Problem(404, '画面が見つかりません。')
        if self.path == '/api/logout':
            db.execute('DELETE FROM sessions WHERE token=?', (self.session_key(),))
            return {}, ''
        if self.path not in ('/api/messages', '/api/items'):
            raise Problem(404, '操作が見つかりません。')
        try:
            key = str(uuid.UUID(field(data, 'id', 36)))
        except ValueError:
            raise Problem(400, 'IDを確認してください。') from None
        if self.path == '/api/messages':
            body = field(data, 'body', 4000)
            inserted = db.execute('INSERT INTO messages VALUES(?,?,?,?) ON CONFLICT(id) DO NOTHING',
                       (key, user['id'], body, int(time.time())))
            if inserted.rowcount:
                proposals.enqueue(db,key,body)
            existing = db.execute('SELECT user_id,body FROM messages WHERE id=?', (key,)).fetchone()
            if tuple(existing) != (user['id'], body):
                raise Problem(409, '送信内容が競合しました。')
        else:
            if data.get('owner') is not None:
                current = db.execute('SELECT owner FROM items WHERE id=?',(key,)).fetchone()
                if not current or data['owner'] != current['owner']:
                    raise Problem(403,'担当の確定には本人の承認が必要です。')
            values = item_values(data)
            version = data.get('version')
            if type(version) is not int or not 0 <= version < 2**63-1:
                raise Problem(400, '版番号を確認してください。')
            if version == 0:
                inserted = db.execute('INSERT INTO items(id,kind,title,day,clock,note,done,version) VALUES(?,?,?,?,?,?,?,1) ON CONFLICT(id) DO NOTHING',
                                      (key, *values))
                if not inserted.rowcount:
                    row = db.execute('SELECT kind,title,day,clock,note,done,version FROM items WHERE id=?', (key,)).fetchone()
                    if tuple(row) != (*values, 1):
                        raise Problem(409, '別の変更があります。一覧を確認してください。')
            else:
                result = db.execute('UPDATE items SET title=?,day=?,clock=?,note=?,done=?,version=version+1 WHERE id=? AND version=? AND kind=?',
                                    (*values[1:], key, version, values[0]))
                if not result.rowcount:
                    raise Problem(409, '他の端末で更新されました。一覧から開き直してください。')
        return {}, None

    def dispatch(self):
        try:
            if self.command == 'GET' and self.path in ('/', '/app.js', '/style.css'):
                filename, mime = {'/': ('index.html','text/html; charset=utf-8'), '/app.js': ('app.js','text/javascript'), '/style.css': ('style.css','text/css')}[self.path]
                self.respond(200, (ROOT/'static'/filename).read_bytes(), mime)
                return
            data = {}
            if self.command == 'POST':
                if self.headers.get('Origin') != self.server.origin or self.headers.get_content_type() != 'application/json':
                    raise Problem(403, 'この接続からは更新できません。')
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 < size <= 32768:
                        raise ValueError
                    data = json.loads(self.rfile.read(size))
                    if not isinstance(data, dict):
                        raise ValueError
                except (ValueError, UnicodeError, RecursionError):
                    raise Problem(400, '入力形式を確認してください。') from None
            with closing(connection(self.server.db_path)) as db, db:
                payload, cookie = self.api(db, data)
            self.respond(200, payload, cookie=cookie)
        except Problem as exc:
            self.respond(exc.status, {'error': str(exc)})
        except sqlite3.Error:
            self.respond(HTTPStatus.SERVICE_UNAVAILABLE, {'error': '保存先を確認できません。もう一度お試しください。'})

    do_GET = dispatch
    do_POST = dispatch


def make_server(path, host, port, cert, key):
    if not path.is_file():
        raise ValueError('先にinitを実行してください。')
    address = ipaddress.IPv4Address(host)
    if not any(address in ipaddress.ip_network(net) for net in ('127.0.0.0/8','10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')):
        raise ValueError('ループバックまたは家庭内LANのIPv4を指定してください。')
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    with closing(connection(path)) as db, db:
        proposals.migrate(db)
    server = ThreadingHTTPServer((host, port), Handler)
    server.tls = tls
    # Cookies are shared across ports. Keep independent household/trial databases separate.
    namespace = hashlib.sha256(os.fsencode(path.resolve())).hexdigest()[:16]
    server.cookie_name = f'__Host-patoma-{namespace}'
    server.db_path = path
    server.origin = f'https://{host}' + (f':{server.server_port}' if server.server_port != 443 else '')
    return server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', type=Path, default=DEFAULT_DB)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('init')
    serve = sub.add_parser('serve')
    serve.add_argument('--host', default='127.0.0.1')
    serve.add_argument('--port', type=int, default=8443)
    serve.add_argument('--cert', type=Path, required=True)
    serve.add_argument('--key', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'init':
        accounts = []
        for n in (1, 2):
            name = input(f'{n}人目のログイン名: ').strip()
            password = getpass('パスワード（12文字以上）: ')
            if password != getpass('もう一度入力: '):
                parser.exit(1, 'パスワードが一致しません。\n')
            accounts.append((name, password))
        initialize(args.db, accounts)
        print('2名のアカウントを作成しました。')
    else:
        with make_server(args.db, args.host, args.port, args.cert, args.key) as server:
            print(server.origin, flush=True)
            server.serve_forever()


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError) as error:
        raise SystemExit(str(error))
