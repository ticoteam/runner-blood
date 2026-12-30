"""ci/bench.json, as every part of the benchmark reads it. With BENCH_SIZE=small its `small` replaces what it names: that
run proves the harness on one machine and says nothing about the runners."""
import json
import os
from pathlib import Path


def load(size=None):
    config = json.loads((Path(__file__).resolve().parent.parent / "bench.json").read_text())
    small, size = config.pop("small"), size or os.environ.get("BENCH_SIZE", "full")
    assert size in ("full", "small"), size
    if size == "small":
        for name, value in small.items():
            config[name] = config[name] | value if isinstance(value, dict) and name != "machines" else value
    return config
