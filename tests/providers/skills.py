"""Synthetic company skill contracts, using only the integration fixture's private hub."""
import hashlib
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-skills")


def canonical(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def digest(body):
    return hashlib.sha256(body).hexdigest()


def listing(version):
    files = [{"path": "references/notes.txt", "content": "notes"}, {"path": "SKILL.md", "content": "café\n" + version}]
    sha = digest(canonical(sorted(files, key=lambda f: f["path"])))
    return sha, files


def exercise(symlink):
    prompts = ["blocked"] if symlink else ["v1", "v1-again", "v2", "bad", "absent", "offline"]
    with integration.fixture(prompts) as hub:
        original = hub.handle
        calls = []
        versions = dict(listing(v) for v in ("v1", "v2"))
        a, b = versions
        wrong = "0" * 64
        if symlink:
            target = hub.root / "untouched"
            target.mkdir()
            (hub.root / "skill-sessions").symlink_to(target, target_is_directory=True)

        def handle(path, data, key):
            if path == "jobs/claim":
                if "fixture" in data["busy_bots"] or any(x.startswith("fixture|") for x in data.get("busy_lanes", [])):
                    return 200, {"attempt": None}
                status, payload = original(path, data, key)
                if payload["attempt"]:
                    payload["attempt"]["bot"] = "fixture"
                return status, payload
            if path.startswith("skills/bundles/"):
                sha = path.split("/")[-1]
                calls.append(sha)
                return 200, {"files": versions[a if sha == wrong else sha]}
            if path.endswith("/skills") or path.endswith("/skills/receipt"):
                aid = path.split("/")[1]
                word = prompts[int(aid[1:]) - 1]
                if word in ("absent", "offline"):
                    return (404 if word == "absent" else 503), {}
                sha = {"v2": b, "bad": wrong}.get(word, a)
                entry = {"name": "example", "sha256": sha}
                if path.endswith("/receipt"):
                    assert word in ("v1", "v1-again", "v2") and data == {"staged": [entry]}
                    assert key == f"skills-receipt:{aid}:{digest(canonical(data))[:16]}"
                    (hub.root / ("receipt-" + word)).touch()
                    return 200, {}
                return 200, {"skills": [entry, entry, {"name": "../bad", "sha256": b}]}
            return original(path, data, key)

        hub.handle = handle
        integration.run(hub)
        assert len(hub.completions) == len(prompts)
        assert all(row["outcome"] == "completed" for row in hub.completions.values())
        observed = [line.split() for line in (hub.root / "observed-skills").read_text().splitlines()]
        assert [row[1] for row in observed] == prompts
        if symlink:
            assert not list(target.iterdir()) and observed[0][2] == "None"
        else:
            assert calls == [a, b, wrong]
            assert observed[0][0] == observed[1][0] != observed[2][0]
            assert observed[0][2] == observed[1][2] != observed[2][2]
            assert all(row[2] == "None" for row in observed[3:])
            assert len(list((hub.root / "skill-sessions").iterdir())) == 2
            assert sorted(x.stem for x in (hub.root / "skill-bundles").glob("*.json")) == sorted((a, b))


exercise(False)
exercise(True)
print("PASS canonical skill SHA, cache hits, verified layout and receipt order, changed versions, missing routes and links")
