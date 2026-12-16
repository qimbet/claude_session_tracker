"""M9 HTTP server: loopback-only ThreadingHTTPServer, CSRF guard, static files, SSE."""
from __future__ import annotations

import http.server
import ipaddress
import json
import mimetypes
import queue
import threading
import urllib.parse

from .routes import ApiError, Ctx, Raw, dispatch, enriched_board

MAX_BODY = 5 * 1024 * 1024
MUTATING = ("POST", "PATCH", "PUT", "DELETE")


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def make_handler(ctx: Ctx):
    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "SessionTracker/0.1"

        def log_message(self, *a):  # quiet; daemon logs elsewhere
            pass

        # -- helpers
        def _port(self):
            return self.server.server_address[1]

        def _allowed_hosts(self):
            p = self._port()
            return {f"127.0.0.1:{p}", f"localhost:{p}", f"[::1]:{p}"}

        def _send(self, status, body: bytes, ctype: str, extra=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status, obj):
            self._send(status, json.dumps(obj).encode(), "application/json; charset=utf-8")

        def _err(self, status, code, msg):
            self._json(status, {"error": {"code": code, "message": msg}})

        def _guard(self) -> bool:
            host = self.headers.get("Host")
            if host is not None and host.lower() not in self._allowed_hosts():
                self._err(403, "forbidden", "bad Host header")
                return False
            if self.command in MUTATING:
                if not (self.headers.get("X-Tracker-Client") or "").strip():
                    self._err(403, "forbidden", "X-Tracker-Client header required")
                    return False
                origin = self.headers.get("Origin")
                if origin is not None:
                    p = self._port()
                    if origin not in (f"http://127.0.0.1:{p}", f"http://localhost:{p}"):
                        self._err(403, "forbidden", "cross-origin request rejected")
                        return False
            return True

        def _handle(self):
            try:
                if not self._guard():
                    return
                u = urllib.parse.urlsplit(self.path)
                path = u.path
                query = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
                if self.command == "GET" and path == "/api/events":
                    return self._sse()
                if path.startswith("/api/"):
                    body = self._read_body()
                    status, out = dispatch(ctx, self.command, path, query, body)
                    if isinstance(out, Raw):
                        return self._send(out.status or status, out.body, out.content_type)
                    return self._json(status, out)
                if self.command == "GET" or self.command == "HEAD":
                    return self._static(path)
                raise ApiError(404, "not_found", "not found")
            except ApiError as e:
                self._err(e.status, e.code, e.message)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:  # noqa: BLE001
                try:
                    self._err(500, "internal", f"{type(e).__name__}: {e}")
                except Exception:
                    pass
            finally:
                # D1: ThreadingHTTPServer uses one thread per connection; release its sqlite conn.
                try:
                    ctx.repo.release_thread_conn()
                except Exception:  # noqa: BLE001
                    pass

        do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = do_HEAD = _handle

        def _read_body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise ApiError(400, "bad_request", "body too large")
            if n <= 0:
                return {} if self.command in MUTATING else None
            raw = self.rfile.read(n)
            try:
                return json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise ApiError(400, "bad_request", "invalid JSON body")

        # -- static
        def _static(self, path):
            root = ctx.web_root
            if path == "/":
                rel = "index.html"
            elif path.startswith("/static/"):
                rel = urllib.parse.unquote(path[len("/static/"):])
            elif path.startswith("/theme/"):
                root = ctx.cfg.theme_path
                rel = urllib.parse.unquote(path[len("/theme/"):])
            else:
                raise ApiError(404, "not_found", "not found")
            parts = rel.split("/")
            if not rel or "\x00" in rel or ".." in parts or rel.startswith(("/", "\\")) or "\\" in rel:
                raise ApiError(404, "not_found", "not found")
            f = (root / rel)
            try:
                f_res, root_res = f.resolve(), root.resolve()
                f_res.relative_to(root_res)
            except (ValueError, OSError):
                raise ApiError(404, "not_found", "not found")
            if not f_res.is_file():
                raise ApiError(404, "not_found", "not found")
            ctype = mimetypes.guess_type(f_res.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            self._send(200, f_res.read_bytes(), ctype)

        # -- SSE
        def _sse(self):
            q = ctx.bus.subscribe()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self._emit("retry: 3000\n\n")
                self._emit(self._frame("board", enriched_board(ctx)))
                ctx.repo.release_thread_conn()  # idle SSE streams hold no DB handle
                while not getattr(self.server, "stopping", False):
                    try:
                        ev, data = q.get(timeout=ctx.ping_s)
                        self._emit(self._frame(ev, data))
                    except queue.Empty:
                        self._emit(": ping\n\n")
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                ctx.bus.unsubscribe(q)
                self.close_connection = True

        @staticmethod
        def _frame(event, data):
            return f"event: {event}\ndata: {json.dumps(data)}\n\n"

        def _emit(self, text):
            self.wfile.write(text.encode())
            self.wfile.flush()

    return Handler


class ApiServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    stopping = False

    def __init__(self, ctx: Ctx, host: str | None = None, port: int | None = None):
        host = host if host is not None else ctx.cfg.server.host
        port = ctx.cfg.server.port if port is None else port
        if not is_loopback(host):
            raise ValueError(f"refusing to bind non-loopback host: {host!r}")
        self.ctx = ctx
        super().__init__((host, port), make_handler(ctx))

    def shutdown(self):
        self.stopping = True
        super().shutdown()


def create_server(ctx: Ctx, host=None, port=None) -> ApiServer:
    return ApiServer(ctx, host, port)


def serve_in_thread(srv: ApiServer) -> threading.Thread:
    t = threading.Thread(target=srv.serve_forever, name="api", daemon=True)
    t.start()
    return t
