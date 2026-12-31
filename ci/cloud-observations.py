"""Run from the clean bench-final checkout after cloud-builds updates bench.json."""

import hashlib
from pathlib import Path


def prepare(name, blob, edits):
    path = Path("ci/bench") / name
    data = path.read_bytes()
    # Git blob IDs at 8a6100bca967779ff420b80dc93ae89ae293fcee, even in an exported tree.
    if hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() != blob:
        raise SystemExit(f"{path} differs from the pinned original")
    source = data.decode()
    for before, after in edits:
        if source.count(before) != 1:
            raise SystemExit(f"{path} expected exactly one occurrence of {before!r}")
        source = source.replace(before, after, 1)
    return path, source


def main():
    tico = prepare("tico.py", "9e4cbff7426b4f4236be5b3d5f61d293fd2f6050", [
        ('                        session.watch.close()\n                        if number == 0 and road == "near":',
         '                        session.watch.close()\n                        observations = {}\n                        if number == 0 and road == "near":'),
        ('                            bodies += extra.turn("tools", last="raw transcript")["bodies"]',
         '''                            result = extra.turn("tools", last="raw transcript")
                            bodies += result["bodies"]
                            observations["capture"] = dict(stored=result["times"]["stored"], refused=result["refused"],
                                                           wrong=result["wrong"], kept_provider=result["count"]["kept_provider"])
                            del result'''),
        ('rows.append(dict(where, kind="bodies", sizes=squeeze.sizes(bodies, using)))',
         'rows.append(dict(where, kind="bodies", sizes=squeeze.sizes(bodies, using), **observations))'),
    ])
    cases = prepare("cases.py", "db5ff79f5f7611505d1e46a07e3ccc4bfb9939fa", [
        ('again=len(later), runs=len(runs),',
         'again=len(later), runs=len(runs),\n                    run_states=[run["state"] for run in runs],'),
    ])
    # Match the current hub's empty install queue in the frozen scripted
    # benchmark. A missing route turns the idle test into a retry test.
    hub = prepare("hub.py", "67d31c7870adb59f86007b07bd0e79d721cd1fe7", [
        ('                 "runner-logins": dict(logins=[]),',
         '                 "runner-harness-actions": dict(actions=[], choices={}),\n'
         '                 "runner-logins": dict(logins=[]),'),
    ])
    trial = prepare("trial.py", "abb08dc02c5dc8786553d00cb275a1a5fda6309e", [
        ('            found[c.build["label"]] = dict(',
         """            missing = {route: n for route, n in requests.items() if route.endswith(" 404")}
            if missing:
                raise RuntimeError(f"{c.build['label']} idle hub missing routes: {missing}")
            found[c.build["label"]] = dict("""),
    ])
    # Validate all originals and edit sites before writing any files.
    for path, source in (tico, cases, hub, trial):
        path.write_text(source, encoding="utf-8")


if __name__ == "__main__":
    main()
