"""Live / sandbox path isolation helpers."""

from __future__ import annotations

from pathlib import Path

from app.adapters.dtos import DataTier

SANDBOX_MARKERS = ("/sandbox/", "/fixtures/tests/", "\\sandbox\\", "\\fixtures\\tests\\")


def is_sandbox_path(path: str | Path) -> bool:
    normalized = str(Path(path).resolve()).replace("\\", "/").lower()
    return any(
        m.strip("/").replace("\\", "/") in normalized
        for m in ("sandbox", "fixtures/tests")
    )


def resolve_import_root(data_root: str | Path, *, sandbox: bool) -> Path:
    root = Path(data_root)
    if sandbox:
        return (root / "imports" / "sandbox").resolve()
    return (root / "imports" / "live").resolve()


def forced_tier_for_path(path: str | Path) -> DataTier:
    return DataTier.SIMULATED if is_sandbox_path(path) else DataTier.MANUAL
