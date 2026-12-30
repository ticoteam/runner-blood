"""Turns ci/bench.json into the job lists of the workflow. A build is named by its full commit, and `release` is what it
must tell the hub: the Tico release that a Rust build is stamped and tagged with, or what Blood says of itself.

`old` names the build that no other may be worse than, and `again` a second copy
of it. How far the two copies differ is the noise that table.py allows for.
`tico` is the part through a real hub, `cases` the use cases through the same hub, `rush` the headline case, and
`workers` that of the runner alone; each may be left out or have 0 workers. A rush is short, so it runs after `tico` on
the same machine, and takes one of its own only where `tico` has fewer. `pings` come after the rushes there: `count`
messages in the steady stream, which lasts as long as `turns` coding turns."""
import json
from pathlib import Path
import re

config = json.loads((Path(__file__).resolve().parent.parent / "bench.json").read_text())
labels = [build["label"] for build in config["builds"]]
assert len(set(labels)) == len(labels) and 1 <= len(labels) <= 8, "two to eight builds, each with its own label"
for build in config["builds"]:
    assert re.fullmatch(r"[a-z0-9-]{1,20}", build["label"]), build
    assert re.fullmatch(r"[0-9a-f]{40}", build["sha"]) and build["kind"] in ("rust", "blood"), build
    assert re.fullmatch(r"\d+\.\d+\.\d+", build["release"]) or build["kind"] == "blood" and build["release"] == "dev", build
assert all(pair[0] in labels and pair[1] in labels for pair in config["compare"]), "a comparison names an unknown build"
if "old" in config or "again" in config:
    old, again = (next((build for build in config["builds"] if build["label"] == config.get(key)), None) for key in ("old", "again"))
    assert old and again, "`old` and `again` name two of the builds, both or neither"
    assert old is not again and all(old[key] == again[key] for key in ("kind", "sha", "release")), "`again` is a second copy of `old`"
# Its bootstrap sets the compiler for the whole build job.
assert len({build["sha"] for build in config["builds"] if build["kind"] == "blood"}) <= 1, "one Blood revision at a time"
# Other branches need the hosted machines too.
tico = config.get("tico") or dict(workers=0, hub="")
cases = config.get("cases") or dict(workers=0)
rush = config.get("rush") or dict(workers=0)
assert config["workers"] + max(tico["workers"], rush["workers"]) + cases["workers"] <= 18, "too many hosted machines at once"
if cases["workers"]:
    assert re.fullmatch(r"[0-9a-f]{40}", tico["hub"]), "the use cases run on the hub of `tico`"
    assert 20 <= cases["turns"] <= 60 and 40 <= cases["seconds"] <= 180 and 1 <= cases["things"] <= 5, cases
if pings := config.get("pings"):
    assert rush["workers"] and pings.keys() == {"count", "turns"}, "the pings follow the rush, on its machines"
    assert 20 <= pings["count"] <= 240 and 1 <= pings["turns"] <= 6, pings
if rush["workers"]:
    assert re.fullmatch(r"[0-9a-f]{40}", tico["hub"]), "the rush runs on the hub of `tico`"
if tico["workers"]:
    assert re.fullmatch(r"[0-9a-f]{40}", tico["hub"]) and 1 <= tico["rounds"] <= 4, "one hub commit serves every build"
    assert tico["turns"].keys() <= {"short", "long", "tools", "file", "cut", "back"} and all(1 <= n <= 50 for n in tico["turns"].values())
    assert tico["turns"].get("back", 1) <= 12, "`back` has twelve agents, and each has one turn that counts"
assert 0 <= config["workers"] <= 10 and 1 <= config["passes"] <= 2 and 1 <= config["build_repeats"] <= 5
sources = " ".join(sorted({f"{build['kind']}={build['sha']}" for build in config["builds"]}))
rust = " ".join(f"{build['label']}={build['sha']}={build['release']}" for build in config["builds"] if build["kind"] == "rust")
print("repeats=" + json.dumps(list(range(1, config["build_repeats"] + 1))))
print("sources=" + sources)
print("workers=" + json.dumps(list(range(config["workers"]))))
print("rust=" + rust)
jobs = [dict(part="cases", parts="cases", worker=worker) for worker in range(cases["workers"])]
for worker in range(max(tico["workers"], rush["workers"])):
    parts = [part for part, count in (("tico", tico["workers"]), ("rush", rush["workers"])) if worker < count]
    jobs.append(dict(part=parts[0], parts=" ".join(parts), worker=worker))
print("tico_jobs=" + json.dumps(jobs))
print("hub=" + tico["hub"])
