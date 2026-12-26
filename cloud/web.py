"""The web core: routing, login, role checks, browser rules, static files.

App is a WSGI callable. Every request must pass the login check, before
anything else is looked at. The routes come from other modules; each is
(method, pattern, role, handler). A pattern may hold <name>, which matches
digits only and reaches the handler as an integer in request.params.

A handler returns a dict, or (status, dict), or raises Error. Any other
exception becomes a plain 500: its text could hold a setting, so neither the
answer nor the log repeats it.
"""
import http.client
import json
import logging
import math
import os
import re
import socket
import socketserver
import sys
import traceback
from typing import NamedTuple
from urllib.parse import parse_qsl, urlsplit
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer

from cloud import auth
from cloud.config import LOOPBACK_HOSTS

BODY_MAX_BYTES = 16 * 1024
QUERY_MAX_FIELDS = 50
SOCKET_LIMIT_S = 30

HEADERS = (
    ("Content-Security-Policy",
     "default-src 'self'; frame-ancestors 'none'"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
)

# Fixed here, because the mimetypes module reads files of the host system.
CONTENT_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".ico": "image/x-icon",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".webmanifest": "application/manifest+json",
    ".woff2": "font/woff2",
}

_log = logging.getLogger(__name__)


class Request(NamedTuple):
    method: str
    path: str
    params: dict  # from the pattern: name to integer
    query: dict   # name to text; the last one of a repeated name
    body: dict    # the JSON object of a POST, else empty
    email: str
    role: str


class Error(Exception):
    """An answer other than success. `extra` adds fields beside `error`."""

    def __init__(self, status, word, extra=None):
        super().__init__(word)
        self.status = status
        self.word = word
        self.extra = extra


def _compile(pattern):
    if not pattern.startswith("/api/"):
        raise ValueError("a route must start with /api/")
    # At most 18 digits, so that the number always fits a database integer.
    return re.compile("".join(
        "(?P<%s>[0-9]{1,18})" % part[1:-1] if part.startswith("<")
        else re.escape(part)
        for part in re.split(r"(<[a-z_]+>)", pattern)))


def _read_static(static_dir):
    """All files by URL path, read once. Hidden files and links are left out."""
    files = {}
    for folder, folders, names in os.walk(static_dir):
        folders[:] = [f for f in folders if not f.startswith(".")]
        for name in names:
            full = os.path.join(folder, name)
            if name.startswith(".") or os.path.islink(full):
                continue
            kind = CONTENT_TYPES.get(os.path.splitext(name)[1].lower(),
                                     "application/octet-stream")
            with open(full, "rb") as file:
                url = "/" + os.path.relpath(full, static_dir).replace(
                    os.sep, "/")
                files[url] = (kind, file.read())
    if "/index.html" in files:
        files["/"] = files["/index.html"]
    return files


def _headers(environ):
    """The request headers with lower-case names, as auth.Gate wants them."""
    return {name[5:].replace("_", "-").lower(): value
            for name, value in environ.items() if name.startswith("HTTP_")}


def _query(environ):
    try:
        return dict(parse_qsl(environ.get("QUERY_STRING", ""),
                              keep_blank_values=True,
                              max_num_fields=QUERY_MAX_FIELDS))
    except ValueError:
        raise Error(400, "bad_request") from None


def _same_host(origin, host):
    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    return (parts.scheme in ("http", "https") and bool(host)
            and parts.netloc.lower() == host.lower())


def _finite(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("not a finite number")
    return value


def _body(environ, headers):
    """The JSON object of a POST that a page of this site has sent."""
    if "origin" in headers and not _same_host(headers["origin"],
                                              headers.get("host")):
        raise Error(403, "forbidden")
    kind = environ.get("CONTENT_TYPE", "").split(";")[0].strip().lower()
    length = environ.get("CONTENT_LENGTH", "")
    if (headers.get("x-tm-request") != "1" or kind != "application/json"
            or not re.fullmatch(r"[0-9]{1,9}", length)
            or int(length) > BODY_MAX_BYTES):
        raise Error(400, "bad_request")
    try:
        data = environ["wsgi.input"].read(int(length))
        if len(data) != int(length):
            raise ValueError("the body is cut short")
        # _finite also gets NaN and Infinity, which are not JSON.
        body = json.loads(data.decode("utf-8"), parse_float=_finite,
                          parse_constant=_finite)
    except (OSError, ValueError, RecursionError):
        body = None
    if not isinstance(body, dict):
        raise Error(400, "bad_request")
    return body


def _log_failure(where):
    """Log the type and place of the current exception, never its text."""
    kind, _, trace = sys.exc_info()
    frame = traceback.extract_tb(trace)[-1]
    _log.error("%s: %s at %s:%d", where, kind.__name__,
               os.path.basename(frame.filename), frame.lineno)


class App:
    """The WSGI application."""

    def __init__(self, routes, gate, static_dir):
        self._routes = []
        for method, pattern, role, handler in routes:
            if method not in ("GET", "POST"):
                raise ValueError("a route must be GET or POST")
            if role not in (auth.VIEW, auth.CONTROL):
                raise ValueError("unknown role in a route")
            self._routes.append((method, _compile(pattern), role, handler))
        self._gate = gate
        self._static = _read_static(static_dir)

    def __call__(self, environ, start_response):
        # The edge and the browser may keep a static file, but must ask again.
        cache = "no-store"
        kind = "application/json"
        try:
            status, answer = self._answer(environ)
            if isinstance(answer, tuple):
                cache = "no-cache"
                kind, data = answer
            else:
                data = self._encode(answer)
        except auth.Denied as denied:
            status = 401 if denied.word == "no_login" else 403
            data = self._encode({"error": denied.word})
        except Exception:
            _log_failure("request failed")
            status, data = 500, self._encode({"error": "internal"})
        start_response(
            "%d %s" % (status, http.client.responses.get(status, "Other")),
            [("Content-Type", kind), ("Content-Length", str(len(data))),
             ("Cache-Control", cache)] + list(HEADERS))
        return [] if environ["REQUEST_METHOD"] == "HEAD" else [data]

    @staticmethod
    def _encode(answer):
        return json.dumps(answer, allow_nan=False).encode("ascii")

    def _answer(self, environ):
        """(status, dict), or (status, (content type, bytes)) for a file."""
        try:
            return self._dispatch(environ)
        except Error as error:
            return error.status, dict(error.extra or {}, error=error.word)

    def _dispatch(self, environ):
        headers = _headers(environ)
        identity = self._gate.identify(headers)
        method = environ["REQUEST_METHOD"]
        if method == "HEAD":  # a GET without the body
            method = "GET"
        path = environ.get("PATH_INFO") or "/"
        for route_method, pattern, role, handler in self._routes:
            match = pattern.fullmatch(path)
            if match is None or route_method != method:
                continue
            self._gate.require(identity, role)
            result = handler(Request(
                method=method,
                path=path,
                params={k: int(v) for k, v in match.groupdict().items()},
                query=_query(environ),
                body=_body(environ, headers) if method == "POST" else {},
                email=identity.email,
                role=identity.role))
            status, answer = (result if isinstance(result, tuple)
                              else (200, result))
            if not isinstance(answer, dict):
                raise TypeError("a handler must return a dict")
            return status, answer
        if method == "GET" and path in self._static:
            return 200, self._static[path]
        raise Error(404, "not_found")


class _Handler(WSGIRequestHandler):
    timeout = SOCKET_LIMIT_S  # a silent client must not hold a thread

    def log_message(self, format, *args):
        pass  # the default writes every address and path to stderr


class _Server(socketserver.ThreadingMixIn, WSGIServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        _log_failure("connection failed")


class _Server6(_Server):
    address_family = socket.AF_INET6


def serve(app, host, port):
    """A bound, threaded server. The caller runs its serve_forever()."""
    if host not in LOOPBACK_HOSTS:
        raise ValueError("the web server must use a loopback host")
    server = (_Server6 if ":" in host else _Server)((host, port), _Handler)
    server.set_app(app)
    return server
