import sys
import os
import json as _json
import traceback as _tb

# Agrega la raíz del proyecto al path antes de cualquier otro import
_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _root not in sys.path:
    sys.path.insert(0, _root)

_import_error_tb: str = ""
_real_app = None

try:
    from main import app as _real_app  # noqa: F401
except Exception:
    _import_error_tb = _tb.format_exc()


class _VercelPathFix:
    """Restores the original request path from Vercel rewrite headers.

    When vercel.json uses rewrites, Vercel passes the rewrite destination
    (/api/index) as the ASGI path instead of the original request path
    (/slack/events, /health, etc.).  The original path is recoverable from
    the x-now-route-matches header that Vercel includes automatically.

    source "/(.*)" -> group "1" captures everything after the leading slash.
    """

    def __init__(self, asgi_app):
        self._app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            headers = {k.lower(): v for k, v in scope.get("headers", [])}
            raw_matches = headers.get(b"x-now-route-matches", b"")
            if raw_matches:
                try:
                    matches = _json.loads(raw_matches.decode("utf-8"))
                    captured = matches.get("1", "")
                    fixed_path = "/" + captured.lstrip("/") if captured else "/"
                    scope = {**scope, "path": fixed_path,
                             "raw_path": fixed_path.encode("utf-8")}
                except Exception:
                    pass
        await self._app(scope, receive, send)


if _import_error_tb:
    from fastapi import FastAPI as _FastAPI
    from fastapi.responses import PlainTextResponse as _Plain

    _err_app = _FastAPI()
    _tb_snapshot = _import_error_tb

    @_err_app.api_route("/", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    @_err_app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def _show_error(path: str = ""):
        return _Plain(f"IMPORT ERROR\n\n{_tb_snapshot}", status_code=500)

    app = _VercelPathFix(_err_app)
else:
    app = _VercelPathFix(_real_app)
