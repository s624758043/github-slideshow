"""Fail-closed capability for the private HTFT root.

A role string is not access. Synthetic tests use a dedicated directory mode.
Formal use additionally requires the independent enable flags, an externally
supplied grant digest, and a verified OS ACL. This Linux runtime cannot verify
a Windows DACL, so formal private storage stays unavailable here.
"""

import os
import stat
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.application.rc050_phase2_storage import checked_child, digest, load_json

ROLES = ("predict", "evaluate", "backup")


@dataclass(frozen=True)
class PrivateAccess:
    root: Path
    shared_root: Path
    role: str
    mode: str
    protocol_sha: str
    grant_sha: str

    def require(self, *roles):
        if self.role not in roles:
            raise PermissionError("HTFT_ROLE_DENIED")

    def path(self, *parts):
        return checked_child(self.root, *parts)


def _flags(mode):
    if mode == "synthetic":
        return
    if os.environ.get("FOOTBALL_RC050_ENABLED") != "1" or os.environ.get("FOOTBALL_RC050_HTFT_ENABLED") != "1":
        raise PermissionError("HTFT_PRIVATE_STORAGE_DISABLED")


def _mode_0700(root):
    info = root.stat()
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise PermissionError("HTFT_DIRECTORY_NOT_OWNER_ONLY")
    if info.st_uid != os.geteuid():
        raise PermissionError("HTFT_DIRECTORY_OWNER_MISMATCH")


def synthetic_access(root, *, shared_root, protocol_sha, role, approved=False):
    """Test-only capability. It cannot authorize a formal ledger."""
    if role not in ROLES or not approved:
        raise PermissionError("HTFT_PRIVATE_STORAGE_NOT_APPROVED")
    root, shared = Path(root).resolve(), Path(shared_root).resolve()
    if root == shared or root.is_relative_to(shared) or shared.is_relative_to(root):
        raise PermissionError("HTFT_ROOT_NOT_SEPARATE")
    _mode_0700(root)
    marker = load_json(checked_child(root, "marker.json"))
    if marker.get("mode") != "synthetic" or marker.get("protocol_sha256") != protocol_sha:
        raise PermissionError("HTFT_MARKER_MISMATCH")
    return PrivateAccess(root, shared, role, "synthetic", protocol_sha, marker["grant_sha256"])


def authorize(grant_path, *, shared_root, protocol_sha, role, now=None):
    """Formal entry. Missing approval or an unverifiable OS ACL is a denial."""
    now = now or datetime.now(timezone.utc)
    _flags("formal")
    if role not in ROLES or os.name != "nt":
        raise PermissionError("HTFT_FORMAL_ACL_NOT_VERIFIED")
    raw = Path(grant_path).read_bytes()
    if digest(raw) != os.environ.get("FOOTBALL_RC050_HTFT_GRANT_SHA256"):
        raise PermissionError("HTFT_GRANT_DIGEST_MISMATCH")
    grant = load_json(Path(grant_path))
    if (grant.get("user_approval") is not True or grant.get("security_approval") is not True
            or grant.get("protocol_sha256") != protocol_sha):
        raise PermissionError("HTFT_PRIVATE_STORAGE_NOT_APPROVED")
    from app.application.rc050_inputs import clock
    if not clock(grant["effective_at"]) <= now < clock(grant["expires_at"]):
        raise PermissionError("HTFT_GRANT_NOT_IN_FORCE")
    # The Windows DACL inspection is intentionally not implemented on this host.
    raise PermissionError("HTFT_FORMAL_ACL_NOT_VERIFIED")
