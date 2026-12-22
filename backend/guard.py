"""Small public pilot safeguards. Quotas are per application process."""

import re
from collections import Counter, deque
from math import ceil
from threading import Lock
from time import monotonic

from fastapi import HTTPException
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse

TOO_LARGE = "Request too large. Send a smaller set of reports."
DASHBOARD_ORIGIN = "https://radhadevangam-ops.github.io"


class ResidentCors(CORSMiddleware):
    """Only the public dashboard can use these routes from a second origin."""

    routes = {
        "GET": re.compile(r"/(health|visits|localities|localities/[0-9]+/overview|push/key)"),
        "POST": re.compile(
            r"/(visits|reports|reports/[0-9]+/undo|localities/[0-9]+/estimates|"
            r"demo/replay|push/(subscribe|status|unsubscribe|test))"
        ),
    }

    def __init__(self, app):
        super().__init__(
            app, allow_origins=[DASHBOARD_ORIGIN], allow_methods=list(self.routes),
            allow_headers=["Content-Type"], allow_credentials=False,
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            method = scope["method"]
            if method == "OPTIONS":
                method = Headers(scope=scope).get("access-control-request-method")
            route = self.routes.get(method)
            if route and route.fullmatch(scope["path"]):
                return await super().__call__(scope, receive, send)
        # In particular, keep admin keys and locality management on the original host.
        return await self.app(scope, receive, send)


class Window:
    """One minute of accepted requests. Memory is bounded by the total quota."""

    def __init__(self, per_client, total):
        self.per_client, self.total = per_client, total
        self.events = deque()
        self.counts = Counter()
        self.lock = Lock()

    def retry_after(self, client):
        with self.lock:
            now = monotonic()
            while self.events and self.events[0][0] <= now - 60:
                _, expired = self.events.popleft()
                self.counts[expired] -= 1
                if not self.counts[expired]:
                    del self.counts[expired]
            if self.counts[client] >= self.per_client:
                oldest = next(t for t, host in self.events if host == client)
                return max(1, ceil(oldest + 60 - now))
            if len(self.events) >= self.total:
                return max(1, ceil(self.events[0][0] + 60 - now))
            self.events.append((now, client))
            self.counts[client] += 1
            return 0


class PublicGuard:
    def __init__(self, app):
        self.app = app
        self.reports = Window(30, 120)
        self.estimates = Window(12, 120)
        self.push_settings = Window(20, 180)
        self.push_tests = Window(4, 40)
        self.undo = Window(12, 60)
        self.demo = Window(60, 240)
        self.visits = Window(60, 300)
        self.visit_reads = Window(120, 600)
        self.admin = Window(24, 90)
        self.reads = Window(120, 600)

    def bucket(self, method, path):
        if path == "/push/test":
            return self.push_tests
        if path.startswith("/push/"):
            return self.reads if path in {"/push/key", "/push/status"} else self.push_settings
        if path == "/visits":
            return self.visits if method == "POST" else self.visit_reads
        if path.startswith("/admin/") or (method == "POST" and path == "/localities"):
            return self.admin
        if method == "POST" and path.startswith("/reports/") and path.endswith("/undo"):
            return self.undo
        if method == "POST" and path == "/reports":
            return self.reports
        if method == "POST" and path.startswith("/localities/") and path.endswith("/estimates"):
            return self.estimates
        if method == "POST" and path == "/demo/replay":
            return self.demo
        if path == "/reports" or path == "/localities" or path.startswith("/localities/"):
            return self.reads

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"].rstrip("/")
        method = scope["method"]

        async def protected_send(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=()"
                # FastAPI's bundled documentation loads its own external scripts.
                if path not in {"/docs", "/docs/oauth2-redirect", "/redoc"}:
                    headers["Content-Security-Policy"] = (
                        "default-src 'self'; base-uri 'none'; object-src 'none'; "
                        "frame-ancestors 'none'; form-action 'self'; img-src 'self' data:"
                    )
                if not path.startswith("/app/") or path == "/app/admin.html":
                    headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
            await send(message)

        async def reject(status, detail, headers=None):
            response = JSONResponse({"detail": detail}, status_code=status, headers=headers)
            await response(scope, receive, protected_send)

        limit = self.bucket(method, path)
        if limit:
            # Only the ASGI server may resolve trusted reverse proxies. Never read
            # a client-supplied forwarding header as a separate quota identity.
            host = (scope.get("client") or ("unknown",))[0]
            wait = limit.retry_after(host)
            if wait:
                return await reject(
                    429, f"Too many requests. Try again in {wait} seconds.",
                    {"Retry-After": str(wait)},
                )

        if method not in {"POST", "PATCH"}:
            return await self.app(scope, receive, protected_send)

        headers = Headers(scope=scope)
        size_limit = 65536 if path == "/demo/replay" else 4096
        try:
            size = int(headers.get("content-length", "0"))
            if size < 0:
                raise ValueError
        except ValueError:
            return await reject(400, "Invalid request length.")
        if size > size_limit:
            return await reject(413, TOO_LARGE)
        if headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            return await reject(415, "Send the request as application/json.")

        # Count bytes as they arrive, including streams with no Content-Length.
        received = 0

        async def bounded_receive():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > size_limit:
                raise HTTPException(413, TOO_LARGE)
            return message

        await self.app(scope, bounded_receive, protected_send)
