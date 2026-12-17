import json
import os
import subprocess
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[2]
SCRIPT = APP / "scripts/linux/rc050-cloud/dev_enable.py"


def test_dev_enable_stays_synthetic_and_refuses_production(tmp_path):
    env = {**os.environ, "PYTHONPATH": "/tmp/football-rc050-deps:backend"}
    enabled = subprocess.run([sys.executable, str(SCRIPT), "enable", "--root", str(tmp_path / "dev")],
                             cwd=APP, env=env, check=True, capture_output=True, text=True)
    marker = json.loads(enabled.stdout)
    assert marker["formal_production"] is False
    assert marker["formal_collection"] is False
    assert marker["gate"] == "BLOCKED"
    assert marker["htft_private_storage"] == "disabled"
    assert marker["mode"] == "synthetic"
    assert [row["task"] for row in marker["tasks"]] == ["fixtures", "predict", "results", "quality", "evaluate", "sync"]
    assert os.environ.get("FOOTBALL_RC050_ENABLED") != "1"
    refused = subprocess.run([sys.executable, str(SCRIPT), "enable", "--root", str(tmp_path / "other"), "--production"],
                             cwd=APP, env=env, capture_output=True, text=True)
    assert refused.returncode == 2
    assert "DEV_ENABLE_CANNOT_AUTHORIZE_PRODUCTION" in refused.stdout
