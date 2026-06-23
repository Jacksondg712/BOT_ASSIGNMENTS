import sys
import os
import traceback as _tb

# Agrega la raíz del proyecto al path antes de cualquier otro import
_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _root not in sys.path:
    sys.path.insert(0, _root)

_import_error_tb: str = ""

try:
    from main import app  # noqa: F401
except Exception:
    _import_error_tb = _tb.format_exc()

# Si la importación falló, exponemos el error directamente en la respuesta
# para facilitar el diagnóstico desde el navegador o Vercel logs.
if _import_error_tb:
    from fastapi import FastAPI as _FastAPI
    from fastapi.responses import PlainTextResponse as _Plain

    app = _FastAPI()
    _tb_snapshot = _import_error_tb

    @app.api_route("/", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def _show_error(path: str = ""):
        return _Plain(f"IMPORT ERROR\n\n{_tb_snapshot}", status_code=500)
