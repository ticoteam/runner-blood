"""Turns ci/bench.json into the job lists of the workflow. A build is named by its full commit.

`old` names the build that no other may be worse than, and `again` a second copy
of it. How far the two copies differ is the noise that table.py allows for."""
import json
from pathlib import Path
import re

config = json.loads((Path(__file__).resolve().parent.parent / "bench.json").read_text())
labels = [build["label"] for build in config["builds"]]
assert len(set(labels)) == len(labels) and 2 <= len(labels) <= 8, "two to eight builds, each with its own label"
for build in config["builds"]:
    assert re.fullmatch(r"[a-z0-9-]{1,20}", build["label"]), build
    assert re.fullmatch(r"[0-9a-f]{40}", build["sha"]) and build["kind"] in ("rust", "blood"), build
assert all(pair[0] in labels and pair[1] in labels for pair in config["compare"]), "a comparison names an unknown build"
if "old" in config or "again" in config:
    old, again = (next(build for build in config["builds"] if build["label"] == config[key]) for key in ("old", "again"))
    assert old is not again and (old["kind"], old["sha"]) == (again["kind"], again["sha"]), "`again` is a second copy of `old`"
# Its bootstrap sets the compiler for the whole build job.
assert len({build["sha"] for build in config["builds"] if build["kind"] == "blood"}) <= 1, "one Blood revision at a time"
# Other branches need the hosted machines too.
assert 1 <= config["workers"] <= 10 and 1 <= config["passes"] <= 2 and 1 <= config["build_repeats"] <= 5
sources = " ".join(sorted({f"{build['kind']}={build['sha']}" for build in config["builds"]}))
rust = " ".join(f"{build['label']}={build['sha']}" for build in config["builds"] if build["kind"] == "rust")
print("repeats=" + json.dumps(list(range(1, config["build_repeats"] + 1))))
print("sources=" + sources)
print("workers=" + json.dumps(list(range(config["workers"]))))
print("rust=" + rust)
