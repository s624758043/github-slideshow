"""ASGI entrypoint for local use. Serves the built frontend (frontend/dist) when present."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import create_app

app = create_app(database_url=os.environ.get("FP_DATABASE_URL", "sqlite:///./football_predictor_m1.db"))

_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if (_DIST / "index.html").is_file():
    app.mount("/assets", StaticFiles(directory=_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path.startswith("data") or ".." in path.split("/"):
            return FileResponse(_DIST / "index.html")
        target = (_DIST / path).resolve()
        if path and target.is_file() and _DIST.resolve() in target.parents:
            return FileResponse(target)
        return FileResponse(_DIST / "index.html")
