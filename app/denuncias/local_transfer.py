"""Entrega temporal y de un solo uso para la extensión local."""
import hmac
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Transfer:
    def __init__(self, data, lifetime=600):
        token = secrets.token_urlsafe(32)
        payload = json.dumps(data, ensure_ascii=False).encode('utf-8')
        lock = threading.Lock()
        state = {'used': False, 'payload': payload}
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                auth = self.headers.get('Authorization', '')
                with lock:
                    valid = self.path == '/denuncia' and not state['used'] and hmac.compare_digest(auth, 'Bearer ' + token)
                    if valid:
                        state['used'] = True
                        body = state.pop('payload')
                if not valid:
                    self.send_error(403)
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                finally:
                    threading.Thread(target=owner.close, daemon=True).start()

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self._closed = threading.Event()
        self._close_lock = threading.Lock()
        self._state = state
        self._state_lock = lock
        self.clipboard = f'SMARTPOST_DENUNCIA_V1:{self.server.server_port}:{token}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.timer = threading.Timer(lifetime, self.close)
        self.timer.daemon = True
        self.timer.start()

    def close(self):
        with self._close_lock:
            if self._closed.is_set():
                return
            self._closed.set()
        with self._state_lock:
            self._state.pop('payload', None)
            self._state['used'] = True
        self.timer.cancel()
        self.server.shutdown()
        self.server.server_close()
