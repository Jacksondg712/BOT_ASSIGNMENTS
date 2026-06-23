import sys
import os

# Agrega la raíz del proyecto al path para que las importaciones funcionen
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from main import app  # noqa: F401  — Vercel detecta 'app' como el handler ASGI
