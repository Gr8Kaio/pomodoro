"""Pomodoro relay: runs the timer on the PC so the phone can use it with the page closed (stdlib only, runs with pythonw).

PhoneBox refuses requests from web pages, so everything meets here:
  POST /cmd   a button, body = 1 start/pause, 2 finish block, 3 restart, 4 work, 5 break, 6 long break
              from the phone (PhoneBox shortcut "pomo", curl) or from the page
  POST /sync  the page, every second: sends its settings, task and today's totals, gets the timer and the blocks
              logged while it was closed ("after" = the last one it already has)
The relay pushes the timer to PhoneBox as "pomodoro" for the phone widget. The page keeps the log; the relay only
holds blocks until the page picks them up. Without the relay the page runs the timer itself, as before.
"""
import json
import os
import random
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8790
PHONEBOX = 'http://127.0.0.1:8765/api/push/pomodoro?ttl=30'  # gone 30 s after the relay stops
STATE = os.path.join(os.environ.get('LOCALAPPDATA', '.'), 'pomodoro-bridge.json')
ORIGINS = {'https://gr8kaio.github.io', 'null'}  # 'null' = the page opened from disk
NAMES = {'work': 'Trabajo', 'short': 'Descanso', 'long': 'Descanso largo'}


def now():
    return int(time.time() * 1000)


def min_txt(m):
    return f'{int(m // 60)} h {round(m % 60)} min' if m >= 60 else f'{round(m)} min'


class Timer:
    """The page's timer rules (start, pause, advance), ported from index.html."""

    def __init__(self, saved=None):
        s = saved or {}
        self.fresh = saved is None  # adopts the page's timer on the first sync
        self.cfg = {'work': 25, 'short': 5, 'long': 15, 'every': 3, 'auto': True, **s.get('cfg', {})}
        self.st = {'mode': 'work', 'running': False, 'endAt': 0, 'remaining': self.dur('work'), 'count': 0, 'task': '',
                   **s.get('st', {})}
        self.log = s.get('log', [])  # blocks the page has not picked up yet
        self.seq = s.get('seq', 0)
        self.totals = s.get('totals', {'day': '', 'focus': 0, 'blocks': 0})  # today, as the page last reported it

    def dur(self, m):
        return self.cfg[m] * 60000

    def left(self, t):
        return self.st['endAt'] - t if self.st['running'] else self.st['remaining']

    def start(self, t):
        self.st.update(running=True, endAt=t + self.st['remaining'])

    def pause(self, t):
        self.st.update(running=False, remaining=max(0, self.st['endAt'] - t))

    def set_mode(self, m):
        self.st.update(mode=m, running=False, remaining=self.dur(m))

    def advance(self, t, auto=True):
        st = self.st
        elapsed = self.dur(st['mode']) - max(0, self.left(t))
        if elapsed >= 30000:
            self.seq += 1
            self.log.append({'seq': self.seq, 'id': t + random.random(), 'type': st['mode'], 'start': t - elapsed, 'end': t,
                             'mins': round(elapsed / 6000) / 10,
                             'label': (st['task'] or 'Sin etiqueta') if st['mode'] == 'work' else NAMES[st['mode']]})
        if st['mode'] == 'work':
            st['count'] += 1
            nxt = 'long' if st['count'] % self.cfg['every'] == 0 else 'short'
        else:
            if st['mode'] == 'long':
                st['count'] = 0
            nxt = 'work'
        was = st['running']
        self.set_mode(nxt)
        if auto and self.cfg['auto'] and was:
            self.start(t)

    def tick(self, t):
        if self.st['running'] and t >= self.st['endAt']:
            # a block that ended long ago (PC asleep) does not start the next one, like the page on load
            self.advance(self.st['endAt'], auto=t - self.st['endAt'] < 60000)

    def command(self, n, t):
        if n == 1:
            self.pause(t) if self.st['running'] else self.start(t)
        elif n == 2:
            self.advance(t)
        elif n == 3:
            self.set_mode(self.st['mode'])
        elif n in (4, 5, 6):
            self.set_mode(('work', 'short', 'long')[n - 4])

    def sync(self, body):
        if self.fresh and isinstance(body.get('st'), dict):
            self.st.update({k: body['st'][k] for k in ('mode', 'running', 'endAt', 'remaining', 'count') if k in body['st']})
        self.fresh = False
        after = body.get('after') or 0
        self.log = [e for e in self.log if e['seq'] > after]
        cfg = body.get('cfg')
        if isinstance(cfg, dict):
            for k in ('work', 'short', 'long', 'every'):
                v = max(1, int(cfg.get(k) or self.cfg[k]))
                if v != self.cfg[k]:
                    self.cfg[k] = v
                    if k == self.st['mode'] and not self.st['running']:
                        self.st['remaining'] = self.dur(k)
            self.cfg['auto'] = bool(cfg.get('auto', self.cfg['auto']))
        if isinstance(body.get('task'), str):
            self.st['task'] = body['task'][:200]
        if isinstance(body.get('day'), str):
            self.totals = {'day': body['day'], 'focus': float(body.get('focus') or 0), 'blocks': int(body.get('blocks') or 0)}
        return {'st': self.st, 'log': self.log}

    def phone(self, t):
        today = time.strftime('%Y-%m-%d')
        base = self.totals if self.totals['day'] == today else {'focus': 0, 'blocks': 0}
        mine = [e for e in self.log if e['type'] == 'work' and time.strftime('%Y-%m-%d', time.localtime(e['start'] / 1000)) == today]
        st = self.st
        return {'mode': st['mode'], 'label': NAMES[st['mode']], 'running': st['running'], 'left': max(0, self.left(t)),
                'total': self.dur(st['mode']), 'block': st['count'] % self.cfg['every'] + 1, 'every': self.cfg['every'],
                'task': st['task'], 'focus': min_txt(base['focus'] + sum(e['mins'] for e in mine)),
                'blocks': base['blocks'] + len(mine)}

    def saved(self):
        return {'cfg': self.cfg, 'st': self.st, 'log': self.log, 'seq': self.seq, 'totals': self.totals}


def load():
    try:
        with open(STATE, encoding='utf-8') as f:
            return Timer(json.load(f))
    except (OSError, ValueError):
        return Timer()


timer = load()
lock = threading.Lock()
kick = threading.Event()


def allowed(origin):
    return origin in ORIGINS or (origin or '').startswith('http://localhost')


class H(BaseHTTPRequestHandler):
    def _send(self, code, body=b''):
        self.send_response(code)
        if allowed(self.headers.get('Origin')):
            self.send_header('Access-Control-Allow-Origin', self.headers['Origin'])
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        origin = self.headers.get('Origin')
        body = self.rfile.read(min(int(self.headers.get('Content-Length') or 0), 65536))
        if self.path == '/cmd':
            if origin is not None and not allowed(origin):  # no Origin = the phone's shortcut (curl)
                return self._send(403)
            try:
                n = int(body.strip())
            except ValueError:
                return self._send(400)
            with lock:
                timer.command(n, now())
            kick.set()
            return self._send(204)
        if self.path == '/sync':
            if not allowed(origin):
                return self._send(403)
            try:
                data = json.loads(body)
            except ValueError:
                return self._send(400)
            with lock:
                out = json.dumps(timer.sync(data)).encode()
            kick.set()
            return self._send(200, out)
        self._send(404)

    def log_message(self, *a):
        pass


def loop():
    last, sent = None, 0
    while True:
        kick.wait(1)
        kick.clear()
        t = now()
        with lock:
            timer.tick(t)
            state = json.dumps(timer.saved())
            phone = json.dumps(timer.phone(t)).encode()
        if state != last:
            last = state
            tmp = STATE + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                f.write(state)
            os.replace(tmp, STATE)
            sent = 0
        if t - sent >= 10000:  # on every change, and every 10 s so the push does not expire
            try:
                urllib.request.urlopen(urllib.request.Request(PHONEBOX, data=phone, method='POST',
                                                              headers={'Content-Type': 'application/json'}), timeout=3).close()
                sent = t
            except Exception:
                pass  # PhoneBox not running: try again next second


if __name__ == '__main__':
    threading.Thread(target=loop, daemon=True).start()
    ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()
