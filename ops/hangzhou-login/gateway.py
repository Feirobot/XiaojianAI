"""WSGI gateway for the Hangzhou admin namespace. No device routes."""
import base64
import hashlib
import html
import http.client
import json
import os
import secrets
import sqlite3
import time
from http import HTTPStatus
from http.cookies import SimpleCookie, CookieError
from pathlib import Path
from urllib.parse import parse_qs

PAGE = Path(__file__).with_name("login.html").read_text(encoding="utf-8")
COOKIE = "__Host-xj_admin"
MAX_LOGIN = 4096
MAX_API = 64 * 1024
MAX_REPLY = 2 * 1024 * 1024
SESSION_SECONDS = 8 * 60 * 60
SAFE = [('Cache-Control','no-store'),('X-Content-Type-Options','nosniff'),
        ('Referrer-Policy','same-origin'),('X-Frame-Options','DENY')]


def reply(start, code, body=b'', content='text/plain; charset=utf-8', extra=()):
    if isinstance(body, str):
        body = body.encode("utf-8")
    start(f'{code} {HTTPStatus(code).phrase}',
          SAFE + [('Content-Type', content), ('Content-Length',str(len(body)))] + list(extra))
    return [body]


def redirect(start, path, extra=()):
    return reply(start, 303, extra=[('Location',path), *extra])


def login_page(start, code=200, message=''):
    status = ('<p id="status" class="message" role="alert">' + html.escape(message) + '</p>'
              if message else '<span id="status" hidden></span>')
    return reply(start,code,PAGE.replace('<!-- XJ_ERROR -->',status),
                 'text/html; charset=utf-8')


def session_cookie(value, lifetime):
    return (COOKIE + '=' + value + '; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age='
            + str(lifetime))


def bounded_body(env, maximum):
    length = env.get('CONTENT_LENGTH','')
    if not length.isdecimal() or len(length) > 9 or int(length) > maximum:
        raise ValueError
    data = env['wsgi.input'].read(int(length))
    if len(data) != int(length):
        raise ValueError
    return data


class Gateway:
    def __init__(self, db, origin='https://admin.example.invalid', verify_port=18100, app_port=18099):
        self.db, self.origin, self.verify_port, self.app_port = db, origin, verify_port, app_port
        fd = os.open(self.db, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        with sqlite3.connect(self.db,timeout=3) as c:
            c.execute('CREATE TABLE IF NOT EXISTS sessions (sid BLOB PRIMARY KEY, expires INTEGER NOT NULL)')

    def lookup(self, env):
        try:
            cookies = SimpleCookie(env.get('HTTP_COOKIE',''))
            value = cookies[COOKIE].value
            if not 42 <= len(value) <= 44 or not value.isascii():
                return None
        except (KeyError, CookieError, ValueError):
            return None
        digest = hashlib.sha256(value.encode('ascii')).digest()
        with sqlite3.connect(self.db,timeout=3) as c:
            present = c.execute('SELECT 1 FROM sessions WHERE sid=? AND expires>?',(digest,time.time())).fetchone()
        return digest if present else None

    def mint(self, old):
        value = secrets.token_urlsafe(32)
        now = int(time.time())
        with sqlite3.connect(self.db,timeout=3) as c:
            c.execute('DELETE FROM sessions WHERE expires<=?',(now,))
            if old:
                c.execute('DELETE FROM sessions WHERE sid=?',(old,))
            if c.execute('SELECT COUNT(*) FROM sessions').fetchone()[0] >= 512:
                raise RuntimeError('session capacity')
            c.execute('INSERT INTO sessions VALUES (?,?)',(hashlib.sha256(value.encode('ascii')).digest(),now+SESSION_SECONDS))
        return value

    def verify(self, username, password):
        # Existing Nginx Basic Auth: no password-file access, no credential storage.
        raw = (username + ':' + password).encode('utf-8')
        credential = 'Basic ' + base64.b64encode(raw).decode('ascii')
        conn = http.client.HTTPConnection('127.0.0.1',self.verify_port,timeout=4)
        try:
            conn.request('GET','/admin/',headers={'Host':'127.0.0.1','Authorization':credential})
            res = conn.getresponse()
            if res.status not in (200,401):
                raise RuntimeError('credential verifier returned unexpected status')
            return res.status == 200
        finally:
            conn.close()

    def proxy(self, env, start, path, method, body):
        # These are the only paths that can reach the unauthenticated loopback app.
        headers = {'Host':'127.0.0.1','Accept-Encoding':'identity'}
        if method == 'POST':
            headers.update({'X-XJ':'1','Content-Type':'application/json'})
        conn = http.client.HTTPConnection('127.0.0.1',self.app_port,timeout=8)
        try:
            conn.request(method,path,body=body,headers=headers)
            res = conn.getresponse()
            data = res.read(MAX_REPLY+1)
            code, content = res.status, res.getheader('Content-Type','application/octet-stream')
            if len(data)>MAX_REPLY or code not in HTTPStatus._value2member_map_ or (300<=code<400):
                raise RuntimeError('unexpected app reply')
        finally:
            conn.close()
        if path=='/admin/' and code==200:
            if not content.lower().startswith('text/html') or b'</header>' not in data:
                raise RuntimeError('unexpected console template')
            data = data.replace(b'</header>', ('<form method="post" action="/admin/logout">'
                '<button type="submit">退出登录</button></form></header>').encode('utf-8'),1)
        return reply(start,code,data,content)

    def __call__(self, env, start):
        path, method = env.get('PATH_INFO',''), env.get('REQUEST_METHOD','')
        if path not in ('/admin/','/admin/api','/admin/login','/admin/logout'):
            return reply(start,404,'Not found')
        try:
            current = self.lookup(env)
            if path=='/admin/login' and method=='GET':
                return redirect(start,'/admin/') if current else login_page(start)
            if path=='/admin/' and method=='GET':
                if not current:
                    return redirect(start,'/admin/login')
                return self.proxy(env,start,path,method,None)
            if path=='/admin/api' and not current:
                return reply(start,401,'{"error":"需要登录"}','application/json; charset=utf-8')
            if method=='POST' and env.get('HTTP_ORIGIN')!=self.origin:
                return reply(start,403,'Invalid origin')
            if path=='/admin/login' and method=='POST':
                if env.get('CONTENT_TYPE','').split(';')[0].strip()!='application/x-www-form-urlencoded':
                    return reply(start,415,'Unsupported content type')
                try:
                    items = parse_qs(bounded_body(env,MAX_LOGIN).decode('utf-8'),keep_blank_values=True,max_num_fields=2,strict_parsing=True,errors='strict')
                    if set(items)!={'account','password'} or any(len(v)!=1 for v in items.values()):
                        raise ValueError
                    user, pw = items['account'][0].strip(), items['password'][0]
                    if not(0<len(user)<=80 and 0<len(pw)<=128) or ':' in user or any(ord(ch)<32 or ord(ch)==127 for ch in user+pw):
                        raise ValueError
                except (ValueError, UnicodeError):
                    return login_page(start,400,'请输入有效的管理员账号和密码。')
                if not self.verify(user,pw):
                    return login_page(start,401,'账号或密码不正确，请重试。')
                value = self.mint(current)
                return redirect(start,'/admin/',[('Set-Cookie',session_cookie(value,SESSION_SECONDS))])
            if path=='/admin/logout' and method=='POST':
                if current:
                    with sqlite3.connect(self.db,timeout=3) as c:
                        c.execute('DELETE FROM sessions WHERE sid=?',(current,))
                return redirect(start,'/admin/login',[('Set-Cookie',session_cookie('',0))])
            if path=='/admin/api' and method in ('GET','POST'):
                body = None
                if method=='POST':
                    if (env.get('HTTP_X_XJ')!='1' or
                        env.get('CONTENT_TYPE','').split(';')[0].strip()!='application/json'):
                        return reply(start,403,'Unexpected request headers')
                    try:
                        body = bounded_body(env,MAX_API)
                        if not isinstance(json.loads(body),dict): raise ValueError
                    except (ValueError,UnicodeError):
                        return reply(start,400,'Invalid request body')
                return self.proxy(env,start,path,method,body)
            return reply(start,405,'Method not allowed')
        except (OSError,sqlite3.Error,http.client.HTTPException,RuntimeError):
            if path=='/admin/login':
                return login_page(start,503,'登录服务暂时不可用，请稍后再试。')
            return reply(start,503,'Service temporarily unavailable')


def create_app():
    return Gateway(os.environ.get('XJ_SESSION_DB','/var/lib/xiaojian-login/sessions.sqlite3'),
                   origin=os.environ.get('XJ_ADMIN_ORIGIN','https://admin.example.invalid').rstrip('/'))
