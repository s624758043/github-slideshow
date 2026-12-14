"""Check the signed-in viewer on API routes. Uses the generated helper; do not reimplement it."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from fastapi import HTTPException, Request

_APP_ROOT = Path(__file__).resolve().parents[3]
_CURSOR = _APP_ROOT / "cursor"
_CHECK = r"""
import { getIdentity } from "./identity.js";
const raw = await new Promise((resolve, reject) => {
  const chunks = [];
  process.stdin.on("data", (c) => chunks.push(c));
  process.stdin.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
  process.stdin.on("error", reject);
});
const headers = JSON.parse(raw || "{}");
const identity = await getIdentity({ headers });
process.stdout.write(JSON.stringify({
  verified: Boolean(identity && identity.verified),
  reason: identity && identity.verified ? null : (identity && identity.reason) || "unauthorized",
}));
"""


def require_viewer(request: Request) -> None:
    """401 unless the request has a verified viewer. Locally that is the simulated dev viewer."""
    headers = {
        "x-cursor-identity-v2": request.headers.get("x-cursor-identity-v2", ""),
        "x-cursor-identity": request.headers.get("x-cursor-identity", ""),
    }
    try:
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", _CHECK],
            input=json.dumps(headers).encode(),
            capture_output=True,
            cwd=_CURSOR,
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HTTPException(status_code=401, detail="unauthorized") from exc
    if proc.returncode != 0:
        raise HTTPException(status_code=401, detail="unauthorized")
    try:
        parsed = json.loads(proc.stdout.decode() or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=401, detail="unauthorized") from exc
    if not parsed.get("verified"):
        raise HTTPException(status_code=401, detail="unauthorized")


def data_root() -> Path:
    return (_APP_ROOT / "data").resolve()


def path_inside_data(path: Path) -> Path:
    """Reject a folder outside this app's data directory."""
    resolved = path.resolve()
    root = data_root()
    if resolved != root and root not in resolved.parents:
        raise HTTPException(status_code=400, detail="path must stay inside the app data folder")
    return resolved


def relative_data_path(path: Path) -> str:
    return str(path.resolve().relative_to(data_root()))
