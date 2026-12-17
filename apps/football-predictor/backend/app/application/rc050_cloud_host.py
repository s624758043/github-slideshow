"""Classify whether this Linux host can carry a formal RC deployment.

The current Cursor agent VM is a development container. A formal deployment
needs a persistent host that is still there after the agent exits.
"""

import os
from pathlib import Path

ROLES = ("fixtures", "predict", "results", "quality", "evaluate", "sync")
HEALTH_HOURS = {"fixtures": 36, "predict": 3, "results": 36, "quality": 6, "evaluate": 36, "sync": 6}
LAYOUT = ("raw_sources", "fixtures", "predictions", "settlements", "evaluations", "ledger",
          "manifests", "logs", "backups", "private/htft")


def classify(facts):
    reasons = []
    if facts.get("pid1") != "systemd":
        reasons.append("pid1_is_not_systemd")
    if not facts.get("systemd_running"):
        reasons.append("systemd_unavailable")
    if not facts.get("persistent_data_volume"):
        reasons.append("no_persistent_data_volume")
    if not facts.get("clock_synchronized"):
        reasons.append("clock_sync_not_verified")
    kind = "PERSISTENT_LINUX_HOST" if not reasons else "EPHEMERAL_AGENT"
    return {"environment_class": kind, "formal_production": False, "reasons": reasons}


def live_facts():
    pid1 = Path("/proc/1/comm").read_text().strip() if Path("/proc/1/comm").is_file() else None
    systemd = os.path.exists("/run/systemd/system")
    return {
        "pid1": pid1,
        "systemd_running": systemd,
        "persistent_data_volume": False,
        "clock_synchronized": False,
        "uid": os.geteuid(),
        "user": os.environ.get("USER"),
    }


def assert_production_layout(root, facts):
    """Refuse to treat an agent container or a temporary directory as production storage."""
    if classify(facts)["environment_class"] != "PERSISTENT_LINUX_HOST":
        raise RuntimeError("EPHEMERAL_AGENT_IS_NOT_PRODUCTION_STORAGE")
    root = Path(root)
    if not root.is_absolute() or root == Path("/tmp") or str(root).startswith("/tmp/"):
        raise RuntimeError("TEMPORARY_DIRECTORY_IS_NOT_FORMAL_STORAGE")
    return root
