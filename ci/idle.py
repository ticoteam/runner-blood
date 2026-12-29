"""Measure one idle runner separately from the Python loopback hub."""
from pathlib import Path
import json
import sys

from meter import measure

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from integration import fixture, RUNNER

with fixture() as hub:
    path = hub.root / "runner.json"
    data = json.loads(path.read_text())
    data["idle_exit_ms"] = 5000
    path.write_text(json.dumps(data))
    proc, row = measure("idle", [RUNNER, "run"], **hub.options)
    assert proc.returncode == 0 and hub.heartbeat and not hub.starts and not hub.errors
    assert row["wall_s"] >= 4.99 and row["rss_kib"] > 0 and row["voluntary_switches"] > 0
