"""Turns ci/bench.json into the job lists of the workflow. A build is named by its full commit, and `release` is what it
must tell the hub: the Tico release that a Rust build is stamped and tagged with, or what Blood says of itself.

`old` names the build the others are judged against, and `again` a second copy of it. How far the two copies differ is
the noise. `hub` is the one Tico server for every build. `machines` says which parts share a machine, one after another,
and how many machines do the same. Every machine runs all builds, so a comparison never crosses machines. A multiple of
four gives four builds every place in the order equally often.

The head commit message, in MESSAGE, asks for a run: "[full bench]", or "[small bench]" for `small` of the file, or
"[small bench PART PART]" for some parts of that. No such words, no run."""
import json
import os
import re

import settings

# Each part, the program that measures it, and whether it needs the published Codex.
PARTS = dict(tico=("tico", 0), hour=("cases", 0), busy=("cases", 0), home=("cases", 0), things=("cases", 0), rush=("rush", 1),
             bursts=("rush", 1), steady=("rush", 1), faults=("faults", 0), trial=("trial", 0))

asked = re.findall(r"\[(full|small) bench((?: [a-z]+)*)\]", os.environ["MESSAGE"])
assert len(asked) == 1 and not (asked[0][0] == "full" and asked[0][1]), f"the commit message asks for one run, not {asked}"
size, only = asked[0][0], asked[0][1].split()
config = settings.load(size)
labels = [build["label"] for build in config["builds"]]
assert len(set(labels)) == len(labels) and 2 <= len(labels) <= 8, "two to eight builds, each with its own label"
for build in config["builds"]:
    assert re.fullmatch(r"[a-z0-9-]{1,20}", build["label"]), build
    assert re.fullmatch(r"[0-9a-f]{40}", build["sha"]) and build["kind"] in ("rust", "blood"), build
    assert re.fullmatch(r"\d+\.\d+\.\d+", build["release"]) or build["kind"] == "blood" and build["release"] == "dev", build
assert all(pair[0] in labels and pair[1] in labels for pair in config["compare"]), "a comparison names an unknown build"
old, again = (next(build for build in config["builds"] if build["label"] == config[key]) for key in ("old", "again"))
assert old is not again and all(old[key] == again[key] for key in ("kind", "sha", "release")), "`again` is a second copy of `old`"
assert re.fullmatch(r"[0-9a-f]{40}", config["hub"]), "one hub commit serves every build"
releases = {}
for build in config["builds"]:
    assert releases.setdefault(build["sha"], build["release"]) == build["release"], "one commit has one release"
machines, tico, cases, pings, faults = (config[key] for key in ("machines", "tico", "cases", "pings", "faults"))
if only:
    assert set(only) <= PARTS.keys(), only
    machines = {" ".join(only): 1}
assert machines and sum(machines.values()) <= 60, "too many hosted machines at once"
named = [part for group in machines for part in group.split()]
assert set(named) <= PARTS.keys() and len(set(named)) == len(named), "every part once"
assert only or set(named) == PARTS.keys(), f"no machine does {PARTS.keys() - set(named)}"
assert 20 <= cases["turns"] <= 60 and 40 <= cases["seconds"] <= 180 and 1 <= cases["things"] <= 5, cases
assert 20 <= pings["count"] <= 240 and 1 <= pings["turns"] <= 6, pings
assert 1 <= tico["rounds"] <= 4 and tico["turns"].keys() <= {"short", "long", "tools", "file", "cut", "back"}, tico
assert all(1 <= n <= 50 for n in tico["turns"].values()) and tico["turns"].get("back", 1) <= 12, "`back` has twelve agents, and each has one turn that counts"
assert 1 <= config["passes"] <= 2 and 1 <= faults["agents"] <= 12 and 1 <= faults["rounds"] <= 2, (config["passes"], faults)
jobs = []
for group, count in machines.items():
    parts, programs = group.split(), {}
    for part in parts:
        programs.setdefault(PARTS[part][0], []).append(part)
    jobs += [dict(name=group.replace(" ", "-"), worker=worker, codex=any(PARTS[part][1] for part in parts),
                  # program:part,part ...
                  run=" ".join(f"{program}:{','.join(each)}" for program, each in programs.items())) for worker in range(count)]
print("size=" + size)
print("sources=" + json.dumps([dict(sha=sha, kind=kind) for sha, kind in {build["sha"]: build["kind"] for build in config["builds"]}.items()]))
print("rust=" + " ".join(f"{build['label']}={build['sha']}={build['release']}" for build in config["builds"] if build["kind"] == "rust"))
print("jobs=" + json.dumps(jobs))
print("hub=" + config["hub"])
