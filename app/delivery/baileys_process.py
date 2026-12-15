"""Supervisa el proceso Node y su protocolo por tuberías privadas."""
from __future__ import annotations

import asyncio
from concurrent.futures import Future
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import threading
import uuid
import re

from app.core.runtime_paths import playwright_node_path, resource_path

MAX_FRAME = 1024 * 1024


class BridgeError(RuntimeError):
    def __init__(self, code, stage="pre_dispatch", retryable=False):
        super().__init__(code)
        self.code = code
        self.stage = stage
        self.retryable = retryable


class Bridge:
    def __init__(self, session_dir, *, fake=False, executable=None, diagnostic_path=None):
        bundle = resource_path("whatsapp_bridge")
        executable = executable or playwright_node_path()
        if not Path(executable).is_file():
            raise BridgeError("ENGINE_MISSING")
        self._pending = {}
        self._reader_closed = False
        self._events = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._close_lock = threading.Lock()
        self._closed = False
        self.session_dir = Path(session_dir).resolve()
        self.fake = fake
        self.diagnostic_path = Path(diagnostic_path) if diagnostic_path and not fake else None
        from app.delivery.gateway import file_lock
        self._lease = file_lock(self.session_dir.parent / (self.session_dir.name + ".node.lock"))
        self._lease.__enter__()
        try:
            self.process = subprocess.Popen(
                [str(executable), str(bundle / "bridge.mjs")],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                shell=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except BaseException:
            self._lease.__exit__(None, None, None)
            raise
        self._reader = threading.Thread(target=self._read, daemon=True, name="smartpost-whatsapp")
        self._reader.start()

    def _read(self):
        try:
            while raw := self.process.stdout.readline(MAX_FRAME + 1):
                if len(raw) > MAX_FRAME:
                    break
                frame = json.loads(raw)
                if frame.get("v") != 1:
                    break
                if "event" in frame:
                    payload = frame["data"]
                    if frame['event'] == 'session.diagnostic':
                        self._record_diagnostic(payload)
                        continue
                    key = (frame["event"], payload.get("attempt_id"))
                    with self._lock:
                        if frame["event"] == "session.status" and payload["estado"] != "esperando_qr":
                            self._events.pop(("session.qr", key[1]), None)
                        if len(self._events) >= 32:
                            self._events.pop(next(iter(self._events)))
                        self._events[key] = payload
                    continue
                with self._lock:
                    future = self._pending.pop(frame["id"], None)
                if future is None or not future.set_running_or_notify_cancel():
                    continue
                if frame.get("ok"):
                    future.set_result(frame["result"])
                else:
                    err = frame["error"]
                    future.set_exception(BridgeError(err["code"], err["stage"], err["retryable"]))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        finally:
            with self._lock:
                self._reader_closed = True
                pending, self._pending = self._pending, {}
            for future in pending.values():
                if future.set_running_or_notify_cancel():
                    future.set_exception(BridgeError("BRIDGE_CLOSED", "unknown"))

    def _record_diagnostic(self, payload):
        path = self.diagnostic_path
        if path is None or not isinstance(payload, dict):
            return
        action = payload.get('action')
        code = payload.get('status_code')
        if not isinstance(action, str) or not re.fullmatch(r'[A-Z_]{1,40}', action):
            return
        if type(code) is not int:
            code = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size >= 256 * 1024:
                path.replace(path.with_suffix('.previous.log'))
            with path.open('a', encoding='utf-8') as handle:
                handle.write(json.dumps({'date': datetime.now().astimezone().isoformat(timespec='seconds'),
                                         'action': action, 'status_code': code}) + '\n')
        except OSError:
            # El diagnóstico nunca puede cerrar la comunicación ni revelar datos de sesión.
            pass

    def take_link_events(self, attempt):
        with self._lock:
            status = self._events.pop(("session.status", attempt), None)
            qr = self._events.pop(("session.qr", attempt), None)
            return status, qr

    def _request(self, method, params):
        request_id = uuid.uuid4().hex
        line = json.dumps({"v": 1, "id": request_id, "method": method, "params": params},
                          ensure_ascii=False).encode("utf-8") + b"\n"
        if len(line) > MAX_FRAME:
            raise BridgeError("BAD_REQUEST")
        future = Future()
        with self._lock:
            if self._reader_closed:
                raise BridgeError("BRIDGE_CLOSED", "unknown")
            self._pending[request_id] = future
        try:
            with self._write_lock:
                self.process.stdin.write(line)
                self.process.stdin.flush()
        except (OSError, ValueError) as exc:
            with self._lock:
                self._pending.pop(request_id, None)
            raise BridgeError("BRIDGE_CLOSED", "unknown") from exc
        return request_id, future

    async def call(self, method, params=None, timeout=30):
        request_id, future = self._request(method, params or {})
        try:
            return await asyncio.wait_for(asyncio.wrap_future(future), timeout)
        except TimeoutError as exc:
            raise BridgeError("BRIDGE_TIMEOUT", "unknown") from exc
        finally:
            with self._lock:
                self._pending.pop(request_id, None)

    async def hello(self):
        return await self.call("hello", {
            "mode": "fake" if self.fake else "live",
            "session_dir": str(self.session_dir), "app_pid": os.getpid(),
        # First launch on a clean PC can be delayed by antivirus scanning the
        # JavaScript and WASM files. A warm start still returns immediately.
        }, timeout=75)

    def close(self):
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
            def close_pipe(pipe):
                try:
                    pipe.close()
                except (OSError, ValueError):
                    pass
            try:
                if self.process.poll() is None:
                    try:
                        _, future = self._request("shutdown", {})
                        future.result(timeout=3)
                    except (RuntimeError, TimeoutError, OSError):
                        pass
                    close_pipe(self.process.stdin)
                    try:
                        self.process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        self.process.kill()
                        self.process.wait()
                self._reader.join(timeout=1)
            finally:
                close_pipe(self.process.stdin)
                close_pipe(self.process.stdout)
                self._lease.__exit__(None, None, None)
