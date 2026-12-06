"""Relay between the Pomodoro page and PhoneBox (stdlib only, runs with pythonw).

PhoneBox refuses requests from other sites, so the page talks to this relay instead:
  POST /state  page -> relay -> PhoneBox push key "pomodoro" (the phone widget reads it)
  POST /cmd    phone button -> PhoneBox shortcut "pomo" (curl) -> relay, body = command number
  GET  /cmd    page picks up the queued commands
"""
import json
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8790
PHONEBOX = 'http://127.0.0.1:8765/api/push/pomodoro?ttl=30'  # stale after 30 s: page closed
ORIGINS = {'https://gr8kaio.github.io', 'null'}  # 'null' = the page opened from disk
cmds = []  # ponytail: in-memory queue, lost on restart; fine for button presses


class H(BaseHTTPRequestHandler):
    def _send(self, code, body=b''):
        self.send_response(code)
        origin = self.headers.get('Origin')
        if origin in ORIGINS or (origin or '').startswith('http://localhost'):
            self.send_header('Access-Control-Allow-Origin', origin)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != '/cmd':
            return self._send(404)
        out = json.dumps(cmds).encode()
        cmds.clear()
        self._send(200, out)

    def do_POST(self):
        body = self.rfile.read(min(int(self.headers.get('Content-Length') or 0), 8192))
        if self.path == '/cmd':
            # only the shortcut (curl, no Origin) may queue commands, not some web page
            if self.headers.get('Origin'):
                return self._send(403)
            try:
                n = int(body.strip())
            except ValueError:
                return self._send(400)
            if 1 <= n <= 6:
                cmds.append(n)
            return self._send(204)
        if self.path == '/state':
            if self.headers.get('Origin') not in ORIGINS and not (self.headers.get('Origin') or '').startswith('http://localhost'):
                return self._send(403)
            try:
                json.loads(body)
                req = urllib.request.Request(PHONEBOX, data=body, method='POST',
                                             headers={'Content-Type': 'application/json'})
                urllib.request.urlopen(req, timeout=3).close()
            except Exception:
                return self._send(502)
            return self._send(204)
        self._send(404)

    def log_message(self, *a):
        pass


if __name__ == '__main__':
    ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()
