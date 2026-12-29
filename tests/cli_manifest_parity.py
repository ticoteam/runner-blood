"""Exercise flight redaction, extended git/merge-abort records, and manifest version ranges."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.parse

BINARY = Path(sys.argv[1]).resolve(strict=True)


def run_cli(cwd, *args, stdin="", expected=0):
    proc = subprocess.run(
        [str(BINARY), *args],
        cwd=cwd,
        input=stdin,
        text=True,
        capture_output=True,
        timeout=15,
        env={"HOME": str(cwd), "PATH": os.defpath},
    )
    assert proc.returncode == expected, (args, proc.returncode, proc.stdout, proc.stderr)
    return proc.stdout


def test_flight_redaction_and_records():
    with tempfile.TemporaryDirectory(prefix="blood-runner-cli-parity-", dir="/tmp") as tmp:
        root = Path(tmp)
        (root / ".synthetic").touch()
        state = root / "state-r2"
        state.mkdir(mode=0o700)
        secret = 'acct:p@ss/w"ord 99'
        url_pct = urllib.parse.quote(secret, safe="")
        url_plus = urllib.parse.quote_plus(secret)
        b64_std = base64.b64encode(secret.encode()).decode()
        b64_nopad = b64_std.rstrip("=")
        b64_url = base64.urlsafe_b64encode(secret.encode()).decode().rstrip("=")
        json_esc = secret.replace('"', '\\"').replace("/", "\\/")
        raw_text = (
            f"raw={secret} pct={url_pct} plus={url_plus} b64={b64_std} "
            f"nopad={b64_nopad} b64url={b64_url} jesc={json_esc} "
            f"half=p@ss/w\"ord 99 tok=tpx1.eyJhIjoiMSJ9.sig ant=sk-ant-api03-abcd "
            f"safe=localhost"
        )
        cfg = dict(
            runner_id="r2",
            token="synthetic",
            url="http://127.0.0.1:41002",
            projects_dir="projects",
            synthetic=dict(
                flight=True,
                redact_text=raw_text,
                redact_secrets=[secret, "localhost"],
                flight_rows=[
                    dict(kind="runner.start", version="0.5.4", build="sk-ant-secret99999"),
                    dict(kind="runner.git", ms=450, fault="timeout",
                         argv=["git", "-C", "repos/fixture_ops", "merge-tree", "--write-tree", "HEAD", "MERGE_HEAD"]),
                    dict(kind="runner.git", ms=2500,
                         argv=["git", "-C", "repos/sk-ant-leak123", "fsck"]),
                    dict(kind="runner.worktree_merge_aborted", link="fixture_ops", conflicted_paths=3),
                    dict(kind="runner.worktree_merge_aborted", link="fixture_web", conflicted_paths=2),
                ],
            ),
        )
        cfg_path = root / "runner.json"
        cfg_path.write_text(json.dumps(cfg))
        cfg_path.chmod(0o600)

        redacted = json.loads(run_cli(root, "flight", "redact"))["redacted"]
        for leaked in (secret, url_pct, url_plus, b64_std, b64_nopad, b64_url, json_esc,
                       "p@ss", "tpx1.", "sk-ant-"):
            assert leaked not in redacted, (leaked, redacted)
        assert "safe=localhost" in redacted

        rec = json.loads(run_cli(root, "flight", "record"))
        assert rec == {"written": 5}, rec
        lines = [json.loads(l) for l in (state / "flight.ndjson").read_text().splitlines() if l.strip()]
        assert lines[0]["kind"] == "runner.start" and lines[0]["version"] == "0.5.4" and "build" not in lines[0]
        assert lines[1]["verb"] == "merge-tree" and lines[1]["repo"] == "fixture_ops" and lines[1]["fault"] == "timeout"
        assert lines[2]["verb"] == "fsck" and lines[2]["repo"] == ""
        assert lines[3]["kind"] == "runner.worktree_merge_aborted" and lines[3]["conflicted_paths"] == 3

        summary = run_cli(root, "flight", "summary")
        assert "git merge-tree fixture_ops 0.5s timeout" in summary, summary
        assert "Worktree merge aborts: 2 (5 conflicted paths)" in summary, summary
        assert "sk-ant-" not in summary


def test_manifest_version_ranges():
    with tempfile.TemporaryDirectory(prefix="blood-runner-manifest-parity-", dir="/tmp") as tmp:
        (Path(tmp) / ".synthetic").touch()
        def catalog(payload):
            return json.loads(run_cli(tmp, "catalog", stdin=json.dumps(payload)))

        for latest, broken, expected_state, expected_update in [
            ("v0.153.2", [">=0.153.0, <0.154.0"], "broken", False),
            ("v0.154.0", [">=0.153.0, <0.154.0"], "ok", True),
            ("v0.153.2", ["==v0.153.2"], "broken", False),
            ("v0.153.2", [">=0.153.0, !=0.153.2"], "ok", True),
            ("v0.153.2", ["~0.153.0"], "ok", True),
        ]:
            row = catalog(dict(action="update", harness="codex", version="codex v0.140.0",
                               latest=latest, broken=broken))
            assert row == dict(compatibility=expected_state, would_update=expected_update, installed=False), (
                latest, broken, row)


if __name__ == "__main__":
    test_flight_redaction_and_records()
    test_manifest_version_ranges()
    print("PASS flight redaction, extended git/merge-abort telemetry, and manifest version ranges")
