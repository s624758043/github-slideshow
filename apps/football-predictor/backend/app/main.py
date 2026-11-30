"""ASGI entrypoint for local development."""

from __future__ import annotations

import os

from app.api.routes import create_app

app = create_app(database_url=os.environ.get("FP_DATABASE_URL", "sqlite:///./football_predictor_m1.db"))
