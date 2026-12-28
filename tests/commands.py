"""Exercise the public CLI entirely in temporary synthetic state."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time

from integration import fixture as hub_fixture


def check_build_id(stamp):
    """Recompute from the source tree without invoking the bootstrap script."""
    assert len(stamp) == 16 and set(stamp) <= set("0123456789abcdef")
    root = Path(__file__).resolve().parents[1]
    names = ["package.blood", "ci/bootstrap.sh"]
    for folder, _, files in os.walk(root / "src"):
        names.extend((Path(folder) / name).relative_to(root).as_posix() for name in files)
    chunks = []
    for name in sorted(names):
        data = (root / name).read_bytes()
        if name == "src/main.blood":
            declaration = f'priv const BUILD_ID: str = "{stamp}"'.encode()
            assert data.count(declaration) == 1
            data = data.replace(declaration, b'priv const BUILD_ID: str = "unstamped"')
        chunks.extend([f"{name}\0{len(data)}\0".encode(), data])
    assert hashlib.sha256(b"".join(chunks)).digest()[:8].hex() == stamp


def hub_commands(binary):
    with hub_fixture() as hub:
        assignments = [dict(bot="here", runner_id="test")]
        eligible = [
            dict(bot="first", team="eng", runner_id="other", generation=7),
            dict(bot="here", team="eng", runner_id="test", generation=2),
            dict(bot="last", team="ops", runner_id="other", generation=8),
        ]
        calls = []
        refuse = ""

        def handle(path, data, key):
            calls.append((path, data, key))
            if path == refuse and (not data or data["bot"] == "last"):
                return 409, {"error": {"detail": "hidden-synthetic-value"}}
            if path == "runners/assignments":
                return 200, assignments
            if path == "runners/eligible":
                return 200, eligible
            assert path == "runners/adopt"
            return 200, {}

        hub.handle = handle

        def invoke(*args, expected=0):
            calls.clear()
            proc = subprocess.run([binary, *args], **hub.options, capture_output=True,
                                  text=True, timeout=8, stdin=subprocess.DEVNULL)
            assert proc.returncode == expected, (args[0], proc.returncode, expected)
            assert "hidden-synthetic-value" not in proc.stdout + proc.stderr
            if expected:
                assert not proc.stdout and "tico-runner:" in proc.stderr
            return proc.stdout

        assert json.loads(invoke("status", "--config=runner.json")) == dict(
            runner_id="test", assignments=assignments, eligible=eligible)
        assert [path for path, _, _ in calls] == ["runners/assignments", "runners/eligible"]
        refuse = "runners/assignments"
        for command in ("status", "doctor"):
            invoke(command, expected=1)
            assert [path for path, _, _ in calls] == [refuse]
        refuse = ""
        for words in [
            ("run", "--extra"), ("status", "extra"), ("doctor", "--extra"),
            ("--config", "runner.json", "status", "--config", "runner.json"),
            ("adopt",), ("adopt", "--team", ""), ("adopt", "--bot"),
            ("adopt", "--bot", "--team", "eng"), ("adopt", "--team", "eng", "--team", "ops"),
            ("adopt", "--bot", "first", "--unknown", "last"),
        ]:
            invoke(*words, expected=2)
            assert not calls
        invoke("adopt", "--bot", "absent", expected=2)
        assert [path for path, _, _ in calls] == ["runners/eligible"]
        assert invoke("adopt", "--bot=here") == ""
        assert [path for path, _, _ in calls] == ["runners/eligible"]
        result = invoke("adopt", "--bot=last", "--team", "eng", "--bot", "first")
        assert result.splitlines() == ["Assigned first to this machine", "Assigned last to this machine"]
        assert [path for path, _, _ in calls] == ["runners/eligible", "runners/adopt", "runners/adopt"]
        assert [data for _, data, _ in calls[1:]] == [
            dict(bot="first", expected_generation=7), dict(bot="last", expected_generation=8)]
        assert calls[1][2] and calls[2][2] and calls[1][2] != calls[2][2]
        refuse = "runners/adopt"
        invoke("adopt", "--bot", "first", "--bot", "last", expected=1)
        assert len(calls) == 3


def main(binary):
    hub_commands(binary)
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as work:
        root = Path(work)
        (root / ".synthetic").touch()
        config = root / "runner.json"
        sentinel = "hidden-synthetic-value"
        data = dict(runner_id="test", token="synthetic", url="http://127.0.0.1:41001",
                    projects_dir="projects", future=sentinel, capacity=4,
                    synthetic=dict(cpus=8, memory_mb=4096, logins={"codex": {"state": "ready"}}))

        def update(**changed):
            state = json.loads(config.read_text())
            state.update(changed)
            config.write_text(json.dumps(state))

        def fixture(**changed):
            setup = json.loads(config.read_text())["synthetic"]
            setup.update(changed)
            update(synthetic=setup)

        def run(*args, expected=0, stdin=""):
            proc = subprocess.run([binary, *args], input=stdin, text=True, cwd=root, capture_output=True,
                                  timeout=15, env={"HOME": work, "PATH": "/usr/bin:/bin"})
            assert sentinel not in proc.stdout + proc.stderr
            assert proc.returncode == expected, (args[0], proc.returncode, expected)
            return proc.stdout

        def obj(*args, expected=0):
            return json.loads(run(*args, expected=expected))

        assert run("--release") == "dev\n"
        check_build_id(run("--build-id").strip())
        assert run("--version").startswith("tico-runner 0.5.4")
        assert "--team TEAM" in run("adopt", "--help")
        assert "profile add NAME" in run("help", "profile", "add")
        assert "--since" in run("flight", "summary", "-h")
        assert run("git-credential", "store") == ""
        assert run("git-credential", "--socket", "unused", "erase", "--bot", "demo") == ""
        run("git-credential", "get", expected=2)
        run("git-credential", "store", "erase", expected=2)
        run("git-credential", "--bot", "a", "--bot", "b", "erase", expected=2)
        run("worktree", "add", "fixture/project", "--task", expected=2)
        run("worktree", "add", "fixture/project", "--task", "one", "extra", expected=2)
        archive = root / "archive"
        archive.mkdir()
        (archive / "flight.ndjson").write_text(json.dumps(dict(ts=time.time(), kind="runner.start")))
        assert "Runner starts: 1" in run("flight", "summary", "--since=1h", "--dir", "archive")
        assert "Runner starts: 1" in run("flight", "summary", "--dir=archive")
        (root / "alias").symlink_to(archive)
        for option in [("--dir", "alias"), ("--dir", ".."), ("--dir", "--since"),
                       ("--dir", "archive", "--dir", "archive"),
                       ("--since", "1m", "--dir", "archive", "--since", "2m")]:
            run("flight", "summary", *option, expected=2)
        run("flight", "summary", expected=2)
        assert not config.exists()
        config.write_text(json.dumps(data))
        config.chmod(0o600)

        assert obj("config", "status") == dict(machine_capacity=4, turn_limit=4, routine_limit=3)
        assert obj("config", "migrate")["machine_capacity"] == 12
        update(capacity=4, turn_limit=0)
        assert obj("config", "migrate") == dict(machine_capacity=4, turn_limit=0, routine_limit=0)
        update(capacity="400", turn_limit=400)
        assert obj("config", "status") == dict(machine_capacity=256, turn_limit=256, routine_limit=255)
        assert obj("profile", "list") == dict(profiles={}, default_profile="")
        for name in ["", "../path", "a--b", "A", "a-", "a" * 81]:
            run("profile", "add", name, expected=2)
        added = obj("--config", "runner.json", "profile", "add", "test-1")
        assert added == dict(profile="test-1", default_profile="test-1", dir="profiles/test-1",
                             share_operator=False)
        folder = root / "profiles/test-1"
        assert (folder / "claude/.claude").is_dir() and (folder / "codex").is_dir()
        assert stat.S_IMODE((folder / "profile.json").stat().st_mode) == 0o600
        assert obj("profile", "add", "other", "--share-operator")["default_profile"] == "test-1"
        assert set(obj("profile", "list")["profiles"]) == {"test-1", "other"}
        assert "Synthetic login ready" in run("profile", "login", "test-1", "codex")
        run("profile", "login", "other", "codex", expected=2)
        run("profile", "login", "test-1", "pi", expected=2)
        run("profile", "assign", "test-1", expected=2)
        run("profile", "remove", "test-1", expected=2)
        obj("profile", "add", "server")
        obj("profile", "add", "--share-operator", "unused")
        update(bot_profiles={"ops": "other", "demo": "unused"})
        local = dict(bot="ops", config=dict(runtime="codex"))
        assigned = dict(local, profile="server")
        for current in (False, True, False):
            fixture(computer_logins=current, assignment=dict(assigned, computer_logins_v1=current))
            row = obj("profile", "select")
            name = "test-1" if current else "server"
            assert row["name"] == name and row["environment"] == {"CODEX_HOME": f"profiles/{name}/codex"}
            binding = json.dumps([f"profiles/{name}", False]).encode()
            assert row["binding"] == hashlib.sha256(binding).hexdigest()
        fixture(computer_logins=True, assignment=local)
        assert obj("profile", "select")["environment"] == {}
        fixture(assignment=dict(assigned, config=dict(runtime="claude")))
        assert obj("profile", "select")["environment"] == {"HOME": "profiles/server/claude"}
        fixture(assignment=dict(assigned, profile="gone"))
        assert obj("profile", "select") is None
        assert obj("profile", "remove", "unused") == {"removed": True}
        assert obj("profile", "remove", "server") == {"removed": True}
        assert not (root / "profiles/server").exists() and not (root / "profiles/unused").exists()
        assert json.loads(config.read_text())["bot_profiles"] == {"ops": "other"}
        registered = json.loads(config.read_text())["profiles"]
        registered["foreign"] = {"dir": "profiles/test-1"}
        update(profiles=registered)
        assert obj("profile", "remove", "foreign") == {"removed": False}
        assert folder.is_dir() and "foreign" not in obj("profile", "list")["profiles"]
        obj("profile", "add", "recover")
        previous = json.loads(config.read_text())["profiles"]
        update(profiles={k: v for k, v in previous.items() if k != "recover"})
        previous["unsafe"] = dict(dir="profiles/unsafe")
        previous["foreign"] = dict(dir="../elsewhere")
        fixture(previous_registration=dict(profiles=previous, bot_profiles={"ops": "recover", "new": "recover"},
                                           default_profile="recover", runner_id="old", url="https://example.invalid"))
        assert obj("config", "restore") == dict(restored=1)
        assert obj("config", "restore") == dict(restored=0)
        restored = json.loads(config.read_text())
        assert restored["default_profile"] == "test-1" and restored["runner_id"] == "test"
        assert set(restored["profiles"]) == {"test-1", "other", "recover"}
        assert restored["bot_profiles"] == {"ops": "other", "new": "recover"}
        assert restored["url"] == data["url"] and restored["future"] == sentinel

        uid = "0123456789abcdef0123456789abcdef"
        expected_id = hashlib.sha256(b"tico:device-id:v1\0" + bytes.fromhex(uid)).hexdigest()
        for raw in [uid, uid.upper() + "\n", "01234567-89AB-CDEF-0123-456789ABCDEF"]:
            fixture(device=dict(uuid=raw))
            assert obj("config", "device")["device_id"] == expected_id
        fixture(device=dict(uuid="1" + uid[1:]))
        assert obj("config", "device")["device_id"] not in (None, expected_id)
        for raw in ["", "uninitialized", "0" * 32, "f" * 32, "x" * 32]:
            fixture(device=dict(uuid=raw))
            assert obj("config", "device")["device_id"] is None
        serial = f'"IOPlatformSerialNumber" = "{uid}"'
        fixture(device=dict(ioreg=serial))
        assert obj("config", "device")["device_id"] is None
        fixture(device=dict(ioreg=serial + f'\n"IOPlatformUUID" = "{uid}"'))
        assert obj("config", "device")["device_id"] == expected_id
        fixture(kind="docker")
        assert obj("config", "device")["device_id"] is None
        fixture(kind="fixture", migration=dict(pending=True, runtime="claude", own=["OWN", "HUB_TOKEN"],
                process=["SEARCH_KEY"], shared=["CERT", "SHARED", "OPENAI_API_KEY", "OWN"], files=["CERT"],
                declared=[{"env": "SEARCH_KEY"}], team=["ANTHROPIC_API_KEY"]))
        assert obj("config", "grants") == [
            dict(env="OWN", kind="api_key", source="own"),
            dict(env="SEARCH_KEY", kind="api_key", source="process"),
            dict(env="CERT", kind="file", source="shared"),
            dict(env="SHARED", kind="api_key", source="shared"),
            dict(env="ANTHROPIC_API_KEY", kind="api_key", source="team"),
        ]
        fixture(migration=dict(pending=False, own=["OWN"]))
        assert obj("config", "grants") == []
        (root / "profiles/unsafe").symlink_to(folder)
        run("profile", "add", "unsafe", expected=2)
        fixture(logins={"antigravity": {"state": "starting", "elapsed_s": 30},
                        "codex": {"state": "waiting", "elapsed_s": 900}})
        assert obj("login", "status", "antigravity")["state"] == "unreachable"
        assert obj("login", "status", "codex")["state"] == "expired"
        run("profile", "login", "test-1", "codex", expected=1)

        assert obj("screen", "status") == dict(screen="off", set_by="runner config")
        fixture(cloud=True)
        assert obj("screen", "status")["set_by"] == "cloud machine"
        assert obj("screen", "off")["screen"] == "off"
        assert obj("screen", "on")["available"] is False
        fixture(screen_env="yes", screen_tools={"Xvfb": True, "x11vnc": True, "openbox": True})
        override = obj("screen", "off")
        assert override["screen"] == "on" and override["set_by"] == "TICO_SCREEN"
        assert (override["width"], override["height"]) == (1440, 900)
        assert json.loads(config.read_text())["screen"] is False
        assert stat.S_IMODE(config.stat().st_mode) == 0o600
        assert json.loads(config.read_text())["future"] == sentinel

        request = "protocol=https\nhost=git.invalid\npath=example/project.git\n\n"
        fixture(git_host="git.invalid")
        assert run("git-credential", "get", stdin=request) == "quit=true\n"
        fixture(git_grant="example/project")
        assert run("git-credential", "--bot", "test", "get", stdin=request) == (
            "username=x-access-token\npassword=synthetic\n")
        assert run("git-credential", "store", stdin=request) == ""
        assert run("git-credential", "get", stdin=request.replace("https", "http")) == ""
        assert run("git-credential", "get", stdin=request.replace("git.invalid", "other.invalid")) == ""

        fixture(assignments=[dict(bot="demo", config=dict(runtime="codex", harness="hermes"))],
                repositories={"repositories": [{"full_name": "Org/Repo"}, {"full_name": "../bad"}]})
        doctor = obj("doctor", expected=1)
        assert list(doctor) == ["runner_id", "checks", "readiness", "repositories", "credentials_directory", "note"]
        assert doctor["checks"][0]["ready"] is False
        assert "does not run the hermes harness" in doctor["checks"][0]["problems"][0]
        assert doctor["credentials_directory"] == "projects/secrets"
        assert doctor["repositories"] == [dict(full_name="Org/Repo", state="cloning", size_mb=0, last_fetch=None)]
        fixture(assignments=[dict(bot="demo", config=dict(runtime="codex"))],
                installed={"codex": True}, logins={"codex": {"state": "ready"}})
        assert obj("doctor")["readiness"]["bots"]["demo"]["ready"] is True
        login = dict(op="login", reply={"account": {"type": "chatgpt", "email": "demo@example.invalid"}})
        fixture(accounts=dict(operations=[login, dict(op="reject"), dict(op="logout", profile="test-1")]))
        assert obj("login", "status", "codex")["state"] == "rejected"
        report = obj("doctor", expected=1)
        assert report["checks"][0]["sign_in"] == "failed" and "example.invalid" not in json.dumps(report)
        assert "signed_out" in run("profile", "login", "test-1", "codex", expected=1)
        fixture(accounts=dict(operations=[login, dict(op="reject"), dict(op="report", now=1800000300)]))
        assert obj("doctor")["readiness"]["bots"]["demo"]["ready"] is True

        run("flight", "summary", "--since", "-3m", expected=2)
        run("flight", "summary", "--dir", "..", expected=2)
        assert "No flight file" in run("flight", "summary")
        state = root / "state-test"
        state.mkdir()
        stamp = time.time()
        records = [
            dict(ts=stamp - 3600, kind="runner.turn"),
            dict(ts=datetime.now(timezone.utc).isoformat(), kind="runner.start"),
            dict(ts=stamp, kind="runner.turn", bot="demo", runtime="codex", outcome="completed",
                 total_ms=1700, phases={"claimed": 0, "acknowledged": 500, "done": 1700}),
            dict(ts=stamp, kind="runner.heartbeat", ok=False, status=503, ms=1900, tries=2),
            dict(ts=stamp, kind="runner.git", verb="fetch", ms=4300, argv=[sentinel]),
            dict(ts=stamp, kind="runner.process", rss_bytes=123 * 1048576, dropped=7),
        ]
        (state / "flight.ndjson.1").write_text("\n".join(map(json.dumps, records[:3])))
        (state / "flight.ndjson").write_text("invalid\n" + "\n".join(map(json.dumps, records[3:])))
        report = run("flight", "summary", "--since", "1.5m")
        for expected in ["Runner starts: 1", "Turns: 1", "demo codex completed 1.7s",
                         "acknowledged -> done: 1.2s max", "1 failed", "git fetch", "123 MB peak",
                         "Dropped records: 7"]:
            assert expected in report, expected

        state.chmod(0o700)
        current = state / "flight.ndjson"
        current.unlink()
        (state / "flight.ndjson.1").unlink()
        git = dict(kind="runner.git", argv=["git", "-C", "projects/demo", "-c", sentinel,
                                             "log", "-p", "--since=" + sentinel], ms=2000)
        fixture(flight=True, flight_bytes=128, flight_rows=[git] * 7 + [dict(git, ms=1999)])
        assert obj("flight", "record") == {"written": 7}
        files = sorted(state.glob("flight.ndjson*"))
        assert len(files) == 5 and files[-1].name == "flight.ndjson.4"
        for path in files:
            assert path.stat().st_mode & 0o077 == 0
            content = path.read_text()
            assert sentinel not in content and len(content.splitlines()) == 1
            row = json.loads(content)
            assert row["verb"] == "log" and row["repo"] == "demo" and "argv" not in row
        previous = current.read_bytes()
        files[-1].unlink()
        files[-1].mkdir()
        assert obj("flight", "record") == {"written": 0} and current.read_bytes() == previous


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
