"""Synthetic disk survey, publication restart and diagnostics retries."""
from collections import deque
from contextlib import closing
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        assert self.path == "/api/v2/runner-credential-migration"
        self.server.queries += 1
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"bots":["demo","foreign","unassigned"]}')

    def do_POST(self):
        endpoint = urlsplit(self.path)
        data = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        key = self.headers.get("Idempotency-Key")
        server = self.server
        status = 200
        result = {}
        if endpoint.path == "/api/v2/runner-credential-migration":
            server.imports.append(json.loads(data))
        elif endpoint.path == "/api/v2/runners/idle-load":
            server.load.append(json.loads(data))
            if server.statuses:
                status = server.statuses.popleft()
        elif endpoint.path == "/api/v2/runners/errors":
            server.faults.append(json.loads(data))
        elif endpoint.path == "/api/v2/runners/heartbeat":
            assert len(data) <= 1_800_000
            server.beats.append(json.loads(data))
            if server.statuses:
                status = server.statuses.popleft()
        elif endpoint.path == "/api/v2/files/dates":
            body = json.loads(data)
            assert key.startswith("file-dates:demo:")
            assert all(set(file) == {"path", "digest", "modified"} for file in body["files"])
            server.dates.append(body)
            result["known"] = ["reports/known.txt"]
            result["known"].extend(f["path"] for f in body["files"] if f["path"].startswith("rotation/"))
        elif endpoint.path == "/api/v2/files/uploads":
            assert self.headers.get_content_type() == "application/octet-stream"
            server.posts.append((key, parse_qs(endpoint.query), data))
            if server.statuses:
                status = server.statuses.popleft()
        elif endpoint.path.startswith("/api/v2/attempts/") and endpoint.path.endswith("/diagnostics"):
            body = json.loads(data)
            server.diagnostics.append(body)
            server.diagnostic_ids.append(endpoint.path.split("/")[-2])
            if server.on_diagnostic:
                server.on_diagnostic(body)
            if server.statuses:
                status = server.statuses.popleft()
        else:
            status = 404
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())


def imports(run, fixture, hub):
    entry = dict(bot="demo", runner_id="test", config=dict(runtime="claude",
                 tools=[dict(env="SEARCH_KEY", credential_profile="team")]))
    fixture(assignments=[entry, entry, dict(entry, bot="foreign", runner_id="other"), dict(entry, bot="recent")],
            migration_by_bot=dict(demo=dict(own=["OWN", "HUB_TOKEN"], shared=["OPENAI_API_KEY", "SHARED"],
                team=["ANTHROPIC_API_KEY"], profiles=dict(team=["SEARCH_KEY"]), unknown="never-forward")))
    assert run("imports") == {"imports": 0} and hub.queries == 0
    fixture(credential_imports=True)
    assert run("imports") == {"imports": 1} and hub.queries == 1
    assert hub.imports == [dict(bot="demo", credentials=[
        dict(env="OWN", kind="api_key", source="own"),
        dict(env="SEARCH_KEY", kind="api_key", source="profile"),
        dict(env="SHARED", kind="api_key", source="shared"),
        dict(env="ANTHROPIC_API_KEY", kind="api_key", source="team")])]
    fixture(credential_imports=False)


def health(run, fixture, hub):
    processes = """ 72.46 2048 01:00 /fixture/bin/demo
        11.0 3145728 20:00 /else/demo
        75 2048 05:06 Browser Helper (Renderer)
        1400 4096 00:00 probe
        166 25600 00:59 recent
        100 3145728 03:00 claude
        99 2048 00:01:00 /fixture/Beta.v2_test-2
        50 1024 12-03:04:05 cpu
        49.9 2097151 12:30 quiet
        5 2097152 12:30 memory
        52 1024 12:30 é
        bad 2048 12:30 ignored
        ignored"""
    processes += "\n50 1024 04:00 " + "a" * 60
    containers = "web\t12.5%\t2.5GiB / 8GiB\ndb\t50.2%\t512MiB / 2GiB\nodd\tx%\t3GiB / 4GiB\nshort\t1%"
    one = dict(ps=processes, docker=containers)
    panics = [
        dict(file="src/runner.rs", line=812, message="never forward this"),
        dict(file="src/runner.rs", line=812),
        dict(file="runner-rs/src/hosts/mac.rs", line=7),
        dict(file="/fixture/dependencies/hidden.rs", line=11),
        dict(file="src/../foreign.rs", line=75),
        dict(file="src/runner.rs", line=812, at_ms=1000),
        dict(file="src/runner.rs", line=812, at_ms=3600000),
    ] + [dict(file="src/lanes.rs", line=i, at_ms=3600000) for i in range(100, 112)]
    fixture(health=dict(ticks=[0, 1000, 59999, 60000, 3599999, 3600000, 3659999, 3660000, 7260000, 10860000],
                        samples=[one, one, {}, one], panics=panics))
    hub.statuses.extend([404, 503, 429, 200])
    assert run("health") == dict(samples=4, fault_posts=2, refused=False)
    assert hub.faults == [
        dict(version="0.5.4", panics=[dict(file="src/runner.rs", line=812),
                                      dict(file="src/hosts/mac.rs", line=7), dict(file="", line=0)]),
        dict(version="0.5.4", panics=[dict(file="src/runner.rs", line=812)] +
             [dict(file="src/lanes.rs", line=n) for n in range(100, 104)])]
    assert hub.load[0] == dict(sampled_at="2027-01-15T08:01:00+00:00", busy=[])
    assert hub.load[1]["sampled_at"] == "2027-01-15T09:01:00+00:00"
    assert hub.load[1]["busy"] == [
        dict(name="process:Beta.v2_test-2", cpu=99, mb=2),
        dict(name="process:BrowserHelperRenderer", cpu=75, mb=2),
        dict(name="process:demo", cpu=72.5, mb=3072),
        dict(name="process:unknown", cpu=52, mb=1),
        dict(name="container:db", cpu=50.2, mb=512),
        dict(name="process:" + "a" * 40, cpu=50, mb=1),
        dict(name="process:cpu", cpu=50, mb=1),
        dict(name="container:web", cpu=12.5, mb=2560),
        dict(name="process:memory", cpu=5, mb=2048),
    ]
    assert not hub.load[2]["busy"] and not hub.load[3]["busy"]
    many = dict(ps="\n".join(f"{n} 0 04:00 demo-{n}" for n in range(10, 80)), cpu_threshold=10)
    fixture(health=dict(ticks=[0, 60000, 3660000], samples=[many, many]))
    hub.statuses.extend([200, 404])
    assert run("health") == dict(samples=2, fault_posts=0, refused=True)
    assert [entry["cpu"] for entry in hub.load[-1]["busy"]] == list(range(79, 29, -1))


def retirement(root, run, fixture):
    old = root / "retired-mail-fixture"
    mail = old / "projects/runtime/mail"
    mail.mkdir(parents=True)
    for name in ("mail.db", "mail.db-wal", "mail.db-shm", "mail.db-journal", "audit.jsonl"):
        (mail / name).write_text("synthetic")
    for folder in ("projects/secrets", "state-old", "state-new"):
        path = old / folder
        path.mkdir()
        for name in ("google-sa.json", "google-oauth.json.new", ".mail-key-carried", "unrelated"):
            (path / name).write_text("synthetic")
    target = old / "outside"
    target.write_text("untouched")
    link = old / "projects/secrets/google-oauth.json"
    link.symlink_to(target)
    (old / "state-link").symlink_to(old / "state-old")
    fixture(operator_files=["state-old/google-sa.json"])
    assert run("retire-mail")["removed"] == 15
    assert run("retire-mail")["removed"] == 0
    assert not mail.exists() and not link.is_symlink() and target.read_text() == "untouched"
    for folder in ("projects/secrets", "state-old", "state-new"):
        path = old / folder
        assert (path / "unrelated").read_text() == "synthetic"
        assert (path / "google-sa.json").exists() == (folder == "state-old")
        assert not (path / "google-oauth.json.new").exists() and not (path / ".mail-key-carried").exists()


def instructions(root, run, fixture, hub):
    base = root / "instructions"
    base.mkdir()
    items = []
    expected = {}
    for i in range(130):
        bot = f"demo-{i:03}"
        items.append(dict(bot=bot, runner_id="test", mail_agent=True))
        folder = base / bot
        folder.mkdir()
        expected[bot] = f"# Test {i}" if i < 129 else ""
        if i < 129:
            (folder / ("AGENT.md" if i == 0 else "AGENTS.md")).write_text(expected[bot])
    (base / "oversize").mkdir()
    (base / "oversize/AGENTS.md").write_text("x" * 100001)
    (base / "link").symlink_to(base / "demo-000")
    fixture(assignments=items + [dict(bot="oversize", runner_id="test"), dict(bot="link", runner_id="test"),
                                 dict(bot="not-ours", runner_id="other")])
    hub.statuses.extend([413, 413])
    assert run("instructions") == dict(accepted=True, more=False, published=130, attempts=5)
    assert [len(r["agent_instructions"]) for r in hub.beats] == [100, 50, 25, 100, 5]
    assert all(len(r["mail_agent_instructions"]) == 20 for r in hub.beats)
    received = {k: v for r in hub.beats[2:] for k, v in r["agent_instructions"].items()}
    assert received == expected
    hub.beats.clear()
    large = items[1:25]
    for item in large:
        (base / item["bot"] / "AGENTS.md").write_text("\n" * 50_000)
    fixture(assignments=large)
    assert run("instructions")["published"] == len(large)
    assert len(hub.beats) > 1 and all(len(r["mail_agent_instructions"]) == 5 for r in hub.beats)
    assert sum(len(r["agent_instructions"]) for r in hub.beats) == len(large)
    hub.beats.clear()
    fixture(assignments=items[:1])
    hub.statuses.extend([413, 413, 413])
    assert run("instructions") == dict(accepted=False, more=False, published=0, attempts=3)
    assert [(len(r["agent_instructions"]), len(r["mail_agent_instructions"])) for r in hub.beats] == [
        (1, 1), (0, 1), (0, 0)]
    hub.beats.clear()
    migrated = base / "demo-000/AGENTS.md"
    legacy = base / "demo-000/AGENT.md"
    migrated.write_text("Read AGENT.md\n")
    own = "Our own note about state.md in the archive.\n"
    legacy.write_text(own + "1. Read `state.md`, then the task.\n2. Read `state.md`.\n"
                      "3. Rewrite `state.md`.\n4. Record each answer in `state.md`.\n")
    fixture(assignments=items[:1], app="Tico", refresh_instructions=True)
    assert run("instructions")["published"] == 1
    original = migrated.read_text()
    assert original.startswith(own + "1. Read the task.\n3. Note progress on the task.\n"
                               "4. Record each answer in `knowledge/`.\n")
    assert not legacy.exists() and "Tico-Run" in original and "tico tool find" in original
    assert hub.beats[-1]["agent_instructions"]["demo-000"] == original
    stamp = migrated.stat().st_mtime_ns
    run("instructions")
    assert migrated.read_text() == original and migrated.stat().st_mtime_ns == stamp
    migrated.write_text(original.replace("Keep replies concise by default", "Reply in about 90 words")
                        + "\n## Later\n")
    fixture(assignments=[dict(items[0], stateless=True)], app="Acme")
    run("instructions")
    updated = migrated.read_text()
    assert updated.endswith("<!-- /tico:standing -->\n\n## Later\n")
    assert "## How you work in Acme" in updated and "## How you work in Tico" not in updated
    assert "90 words" not in updated and "You keep no memory" in updated and "Tico-Run" not in updated
    for version in (original, updated):
        assert version.count("<!-- tico:standing") == 1
        assert 'tico task comment <id> "@<person> <question>"' in version
        assert "--kind ok --show page:<id> --version N" in version and "concise by default" in version
        assert "--on-behalf-of turn" in version and "needs_confirm" in version and "ask them one question" in version


def space(root, run):
    assert run("sizes")["session_worktrees"]["bots"] == {}
    base = root / "sessions"
    first, second = base / "bot-alpha/a", base / "bot-alpha/b"
    first.mkdir(parents=True)
    second.mkdir()
    (base / "bot-.invalid/bad").mkdir(parents=True)
    sample = first / "sample"
    sample.write_bytes(b"x" * 8193)
    os.link(sample, second / "linked")
    (first / "link").symlink_to(second)
    (base / "bot-alpha/linked").symlink_to(first)
    expected = sum(path.stat().st_blocks * 512 for path in (first, second, sample))
    assert run("sizes")["session_worktrees"]["bots"] == {"alpha": {"count": 2, "bytes": expected}}
    if os.geteuid() != 0:
        second.chmod(0)
        try:
            sample.write_bytes(b"x" * 512)
            assert run("sizes")["session_worktrees"]["bots"]["alpha"]["bytes"] == expected
        finally:
            second.chmod(0o700)


def cleanup(root, run, fixture):
    gib = 1024 ** 3
    for volume, threshold in [(8, 2), (60, 10), (100, 15), (1024, 40)]:
        fixture(total_bytes=volume * gib, free_bytes=volume * gib)
        actual = run("clean")["cleanup"]["low_mark"]
        assert actual == min(volume * gib // 4, 40 * gib, max(10 * gib, volume * gib // 100 * 15))
        assert abs(actual - threshold * gib) < 100
    folder = root / "scratch"
    folder.mkdir()
    entries = []
    for name, age in (("six", 6), ("old", 25), ("fresh", 2), ("busy", 60), ("held", 60), ("link", 60)):
        path = folder / f"fixture-{name}.tmp"
        entries.append(dict(name=path.name, busy=name == "busy", held=name == "held"))
        if name == "link":
            path.symlink_to(root / "runner.sqlite")
            continue
        path.write_text("disposable")
        when = time.time() - age * 3600
        os.utime(path, (when, when))
    entries.append(dict(name="../runner.sqlite"))
    fixture(total_bytes=100 * gib, free_bytes=20 * gib, scratch=entries)
    first = run("clean")["cleanup"]
    assert first["removed"] == 1 and not first["still_low"]
    assert first["classes"] == [dict(kind="tmp", count=1, bytes=first["freed_bytes"])]
    assert first["free_after_bytes"] == first["free_before_bytes"] + first["freed_bytes"]
    assert (folder / "fixture-six.tmp").exists() and not (folder / "fixture-old.tmp").exists()
    fixture(free_bytes=gib)
    assert run("clean")["cleanup"]["removed"] == 1
    assert not (folder / "fixture-six.tmp").exists()
    for name in ["fresh", "busy", "held", "link"]:
        assert (folder / f"fixture-{name}.tmp").exists()
    assert (root / "runner.sqlite").is_file()
    tasks = ["done", "open", "unlisted", "live", "person", "veto", "reviewed", "locked"]
    links = [dict(path=f"tasks/{task}/repo", owner="bot:one", task_id=task,
                  task_status="doing" if task == "open" else "done",
                  state="removed" if task == "open" else "present")
             for task in tasks if task != "unlisted"]
    links.append(dict(path="tasks/person/owned", owner="person"))
    links.append(dict(path="tasks/veto/retained", owner="bot:two",
                      task_status="closed", detail_json={"cleanup_gave_up": True}))
    links.append(dict(path="tasks/locked/step", owner="bot:one", task_status="done", hub_step=True))
    files = []
    for task in tasks:
        path = folder / f"fixture-{task}.tmp"
        path.write_text("disposable")
        when = time.time() - 86400
        os.utime(path, (when, when))
        files.append(dict(name=path.name, task_folder=task))
    live = [dict(bot="bot:one", lane="task:parent", task={"id": "live"})]
    fixture(scratch=files, worktrees=links, live_turns=live,
            arriving_turns=[dict(bot="bot:qa", lane="task:reviewed")])
    task_report = run("clean")["cleanup"]
    assert task_report["removed"] == 1 and task_report["still_low"]
    assert task_report["classes"] == [dict(kind="finished_task_cache", count=1, bytes=task_report["freed_bytes"])]
    for task in tasks:
        assert (folder / f"fixture-{task}.tmp").exists() == (task != "done")
    for free, due in [(50, False), (20, True), (20, False), (10, True), (10, False), (20, False)]:
        fixture(free_bytes=free * gib)
        assert run("all")["cleanup"]["due"] is due


def publication(root, run, hub, db, fixture):
    reports = root / "publish/demo/reports"
    reports.mkdir(parents=True)
    document = reports / "new.pdf"
    content = b"synthetic\x00binary\xff"
    document.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    fixture(file_commits={"reports/new.pdf": dict(sha="a" * 40, digest=digest, timestamp=1757000000)})
    assert not run("pending")["pending"]
    db.execute("INSERT INTO file_published VALUES('demo','reports/new.pdf',?)", (digest,))
    db.commit()
    (reports / "known.txt").write_text("dated")
    (reports / "empty.txt").touch()
    (reports / "program.txt").write_bytes(b"\x7fELF")
    (reports / "link.txt").symlink_to(document)
    (reports / "secret.txt").write_text("dummy")
    marker = reports.parent / ".tico-make-page-attempt"
    marker.touch()
    assert run("scan")["scan"]["queued"] == 0 and not hub.dates
    marker.unlink()
    assert run("scan")["scan"] == dict(queued=1, dated=1, refused=4)
    assert run("pending")["pending"]
    assert run("scan")["scan"]["queued"] == 0
    assert len(hub.dates) == 1
    assert db.execute("SELECT count(*) FROM file_refused").fetchone() == (4,)
    assert db.execute("SELECT rel FROM file_dated").fetchall() == [("reports/known.txt",)]
    hub.statuses.extend([503, 200])
    assert run("drain")["uploaded"] == 0
    assert run("drain")["uploaded"] == 1
    assert not run("pending")["pending"]
    assert hub.posts[0] == hub.posts[1]
    key, params, payload = hub.posts[0]
    path_hash = hashlib.sha256(b"reports/new.pdf").hexdigest()[:16]
    checksum = hashlib.sha256(content).hexdigest()[:32]
    assert key == f"file:demo:{path_hash}:{checksum}:t"
    assert payload == content and params["path"] == ["reports/new.pdf"]
    assert params["commit"] == ["a" * 40] and float(params["modified"][0]) == 1757000000
    document.write_text("second revision")
    assert run("scan")["scan"]["queued"] == 1
    document.write_text("third revision")
    assert run("drain")["uploaded"] == 0 and len(hub.posts) == 2
    assert db.execute("SELECT count(*) FROM file_outbox WHERE phase='stale'").fetchone() == (1,)
    assert run("scan")["scan"]["queued"] == 1
    hub.statuses.append(403)
    assert run("drain")["uploaded"] == 0
    assert hub.posts[-1][0] == hub.posts[-2][0] + ":not-synced"
    assert hub.posts[-1][1]["sync"] == ["failed"] and hub.posts[-1][2] == b""
    assert "commit" not in hub.posts[-2][1] and float(hub.posts[-2][1]["modified"][0]) > 1757000000
    assert db.execute("SELECT count(*) FROM file_outbox WHERE phase='failed'").fetchone() == (1,)
    selected = reports.parent / "selected"
    selected.mkdir()
    fixture(files={"publish": ["selected"]}, manifest={"files": {"publish": ["reports"]}})
    for name in [".gitignore", ".editorconfig", ".launch.srt", "captions.srt", "Makefile", "prod.env.md"]:
        (selected / name).write_text("test")
    (selected / "fit.py").write_text("#!/usr/bin/env python3\n")
    (selected / "cities.csv").write_text("MZ,Maputo\n")
    private = selected / ".ignored"
    private.mkdir()
    (private / "skip.txt").write_text("test")
    (selected / "empty.md").touch()
    with (selected / "large.md").open("wb") as stream:
        stream.truncate(26 * 1024 * 1024)
    (selected / "stub.bin").write_bytes(bytes.fromhex("cffaedfe"))
    (selected / "link.md").symlink_to(document)
    os.link(document, selected / "hard.md")
    for name in [".env", ".env.md", "certificate.pem", "private.key", "api_keys.csv", "tool.exe."]:
        (selected / name).write_text("dummy")
    assert run("scan")["scan"] == dict(queued=8, dated=0, refused=11)
    refused = dict(db.execute("SELECT rel,reason FROM file_refused WHERE rel LIKE 'selected/%'"))
    assert refused["selected/empty.md"] == "empty" and refused["selected/large.md"] == "over 25 MiB"
    assert refused["selected/.env.md"] == refused["selected/api_keys.csv"] == "sensitive name"
    assert refused["selected/hard.md"] == "hard link" and refused["selected/link.md"] == "symbolic link"
    assert refused["selected/stub.bin"] == "program or unsafe content"
    assert all("ignored" not in r["path"] for r in hub.dates[-1]["files"])
    assert run("drain")["uploaded"] == 8
    assert not run("pending")["pending"]


def publication_history(root, run, hub, db, fixture):
    """Only a private, managed local repository can supply a content date."""
    repo = root / "publish/demo"
    history = repo / "history"
    history.mkdir()
    meta = repo / ".git"
    committed = 1757000000
    copied = 1800000100
    env = {
        "PATH": "/usr/bin:/bin", "HOME": "/dev/null", "LC_ALL": "C",
        "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ATTR_NOSYSTEM": "1", "GIT_ALLOW_PROTOCOL": "", "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "Fixture", "GIT_COMMITTER_NAME": "Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.invalid", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
    }

    def local(*args, at=committed):
        stamp = f"@{at} +0000"
        result = subprocess.run(
            ["/usr/bin/git", "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args],
            env=dict(env, GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp),
            cwd=repo, stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
        assert result.returncode == 0, (args[0], result.returncode)

    local("init", "--quiet", "--template=", "--initial-branch=main")
    trusted = ("[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n"
               "\tbare = false\n\tlogallrefupdates = true\n")
    (meta / "config").write_text(trusted)
    (meta / "tico-managed").write_text("publish/demo")
    names = ["old", "edited", "staged", "missing", "guarded", "locked", "redirected"]
    for name in names:
        (history / f"{name}.md").write_text(f"{name} original")
    local("add", "--", "history")
    local("commit", "--quiet", "-m", "Fixture reports")
    (repo / "other.txt").write_text("Newer tree")
    local("add", "--", "other.txt")
    local("commit", "--quiet", "-m", "Later unrelated commit", at=committed + 9000)
    (history / "edited.md").write_text("edited replaced")
    (history / "staged.md").write_text("staged replacement")
    local("add", "--", "history/staged.md")
    (history / "new.md").write_text("untracked")
    for path in history.iterdir():
        os.utime(path, (copied, copied))
    original_index = (meta / "index").read_bytes()
    old = history / "old.md"
    digest = hashlib.sha256(old.read_bytes()).hexdigest()
    db.execute("INSERT INTO file_published VALUES('demo','history/old.md',?)", (digest,))
    db.commit()
    spoof = {f"history/{p.name}": dict(timestamp=committed - 1, sha="b" * 40,
                                         digest=hashlib.sha256(p.read_bytes()).hexdigest())
             for p in history.iterdir()}
    fixture(files={"publish": ["history"]}, file_commits=spoof)

    def verify(expected):
        excluded = [f"history/{p.name}" for p in history.iterdir() if p.stem not in expected]
        fixture(skip=excluded)
        dates, posts = len(hub.dates), len(hub.posts)
        assert run("scan")["scan"]["queued"] == len(expected)
        assert len(hub.dates) == dates + 1
        wanted = {f"history/{name}.md": stamp for name, stamp in expected.items()}
        assert {f["path"]: f["modified"] for f in hub.dates[-1]["files"]} == wanted
        pending = db.execute("""SELECT rel,key,modified,commit_sha FROM file_outbox
                                JOIN file_times USING(key) WHERE phase='pending'""").fetchall()
        assert {rel: stamp for rel, _, stamp, _ in pending} == wanted
        assert all(key.endswith(":t") and not sha for _, key, _, sha in pending)
        assert run("drain")["uploaded"] == len(expected)
        uploaded = hub.posts[posts:]
        assert {q["path"][0]: float(q["modified"][0]) for _, q, _ in uploaded} == wanted
        for _, query, payload in uploaded:
            assert "commit" not in query and payload == (repo / query["path"][0]).read_bytes()
        assert run("scan")["scan"]["queued"] == 0 and len(hub.dates) == dates + 1
        assert (meta / "index").read_bytes() == original_index

    verify(dict(old=committed, edited=copied, staged=copied, new=copied))
    old.write_text("old changed")
    os.utime(old, (copied + 10, copied + 10))
    verify(dict(old=copied + 10))
    # Keep a syntactically valid ref but make its tree unavailable locally.
    head = meta / "refs/heads/main"
    original = head.read_bytes()
    head.write_text("f" * 40 + "\n")
    verify(dict(missing=copied))
    head.write_bytes(original)
    (meta / "config").write_text(trusted + "\tfilemode = false\n")
    verify(dict(guarded=copied))
    (meta / "config").write_text(trusted)
    lock = meta / "index.lock"
    lock.write_text("hold")
    verify(dict(locked=copied))
    assert lock.read_text() == "hold"
    lock.unlink()
    (meta / "commondir").write_text(".\n")
    verify(dict(redirected=copied))
    (meta / "commondir").unlink()


def publication_rotation(root, run, hub, db, fixture):
    repo = root / "publish/demo"
    folder = repo / "rotation"
    folder.mkdir()
    files = [f"rotation/item-{n:02}.md" for n in range(45)]
    fixture(files={"publish": ["rotation"]}, skip=[], file_commits={})

    def cursor():
        return db.execute("SELECT cursor FROM import_cursors WHERE source='publish-files:demo'").fetchone()[0]

    after = ""
    wrapped = False
    for revision in range(48):
        # Every earlier file changes between fresh runner processes. Restarting
        # at the first name each time would leave the last five unseen.
        for rel in files:
            (repo / rel).write_text(f"revision {revision}")
        offset = next((i for i, rel in enumerate(files) if rel > after), 0)
        expected = files[offset:] + files[:offset]
        count = len(hub.dates)
        scan = run("all")["scan"]
        assert len(hub.dates) == count + 1
        paths = [f["path"] for f in hub.dates[-1]["files"]]
        assert 0 < len(paths) <= 40 and paths == expected[:len(paths)]
        assert scan == dict(queued=0, dated=len(paths), refused=0)
        assert cursor() == paths[-1]
        after = paths[-1]
        if revision == 0:
            (repo / after).unlink()
            files.remove(after)
            files.insert(0, "rotation/added.md")
        elif files[0] in paths:
            wrapped = True
            break
    assert wrapped
    assert db.execute("SELECT 1 FROM file_dated WHERE bot='demo' AND rel=?", (files[-1],)).fetchone()

    for rel in files:
        (repo / rel).write_text("explicit scan")
    assert run("scan")["scan"] == dict(queued=0, dated=len(files), refused=0)
    assert [f["path"] for f in hub.dates[-1]["files"]] == files
    assert cursor() == after


def diagnostics(run, fixture, hub, db):
    db.execute("INSERT INTO attempt_stderr(attempt_id,tail) VALUES('run','synthetic tail')")
    db.executemany("INSERT INTO attempt_failed_tools(attempt_id,item_id,detail) VALUES('run',?,?)",
                   [(item, json.dumps({"item_id": item})) for item in ("one", "two")])
    db.commit()
    assert run("diagnostics")["diagnostics"] is None and not hub.diagnostics
    fixture(run_diagnostics=True)
    hub.statuses.extend([503, 429, 200, 400])
    assert run("diagnostics")["diagnostics"] == 0
    assert run("diagnostics")["diagnostics"] == 2
    assert run("diagnostics")["diagnostics"] == 0
    assert hub.diagnostics == [{"tail": "synthetic tail"},
                               {"failed_tools": [{"item_id": "one"}, {"item_id": "two"}]}] * 2
    assert db.execute("SELECT uploaded FROM attempt_stderr").fetchone() == (1,)
    assert db.execute("SELECT sum(uploaded) FROM attempt_failed_tools").fetchone() == (2,)


def diagnostic_revisions(root, run, hub, db):
    # The hub simulates a producer appending data between POST and receipt.
    hub.diagnostics.clear()
    db.execute("UPDATE attempt_stderr SET tail='second',revision=2 WHERE attempt_id='run'")
    db.execute("INSERT INTO attempt_failed_tools(attempt_id,item_id,detail) VALUES('run','three',?)",
               (json.dumps(dict(item_id="three")),))
    db.commit()

    def append(body):
        with closing(sqlite3.connect(root / "runner.sqlite")) as producer, producer:
            if "tail" in body:
                producer.execute("UPDATE attempt_stderr SET tail='third',revision=3 WHERE attempt_id='run'")
            else:
                producer.execute("INSERT INTO attempt_failed_tools(attempt_id,item_id,detail) VALUES('run','four',?)",
                                 (json.dumps(dict(item_id="four")),))

    hub.on_diagnostic = append
    assert run("diagnostics")["diagnostics"] == 2
    hub.on_diagnostic = None
    assert hub.diagnostics == [{"tail": "second"}, {"failed_tools": [{"item_id": "three"}]}]
    assert db.execute("SELECT revision,uploaded FROM attempt_stderr").fetchone() == (3, 2)
    assert db.execute("SELECT item_id FROM attempt_failed_tools WHERE uploaded=0").fetchall() == [("four",)]
    hub.statuses.extend([408, 503, 200, 403])
    assert run("diagnostics")["diagnostics"] == 0
    assert run("diagnostics")["diagnostics"] == 2
    assert run("diagnostics")["diagnostics"] == 0
    assert hub.diagnostics[2:] == [{"tail": "third"}, {"failed_tools": [{"item_id": "four"}]}] * 2
    assert db.execute("SELECT revision,uploaded FROM attempt_stderr").fetchone() == (3, 3)
    assert db.execute("SELECT sum(uploaded) FROM attempt_failed_tools").fetchone() == (4,)

    # Two independent caps of ten attempts per maintenance tick. A failed
    # tool batch stays together even at the tenth attempt.
    names = [f"run-{i:02d}" for i in range(12)]
    db.executemany("INSERT INTO attempt_stderr(attempt_id,tail) VALUES(?,?)", [(n, n) for n in names])
    db.executemany("INSERT INTO attempt_failed_tools(attempt_id,item_id,detail) VALUES(?,?,?)",
                   [(name, item, json.dumps(dict(item_id=item))) for name in names for item in ("one", "two")])
    db.commit()
    hub.diagnostic_ids.clear()
    hub.diagnostics.clear()
    for batch in (names[:10], names[10:]):
        offset = len(hub.diagnostics)
        assert run("diagnostics")["diagnostics"] == 2 * len(batch)
        assert hub.diagnostic_ids[offset:] == batch + batch
        assert hub.diagnostics[offset:] == [{"tail": name} for name in batch] + [
            {"failed_tools": [{"item_id": "one"}, {"item_id": "two"}]} for _ in batch]
    assert run("diagnostics")["diagnostics"] == 0 and len(hub.diagnostics) == 24


def main(binary):
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as work, \
            HTTPServer(("127.0.0.1", 0), Handler) as hub:
        hub.dates, hub.posts, hub.statuses, hub.diagnostics, hub.beats = [], [], deque(), [], []
        hub.load, hub.faults = [], []
        hub.diagnostic_ids, hub.on_diagnostic = [], None
        hub.imports, hub.queries = [], 0
        thread = threading.Thread(target=hub.serve_forever, daemon=True)
        thread.start()
        root = Path(work)
        (root / ".synthetic").touch()
        data = dict(runner_id="test", token="synthetic", synthetic={},
                    url=f"http://127.0.0.1:{hub.server_port}")

        def fixture(**values):
            data["synthetic"].update(values)
            (root / "runner.json").write_text(json.dumps(data))

        def run(action):
            proc = subprocess.run([binary, "maintenance", action], check=True, cwd=root,
                                  env={"HOME": work, "PATH": "/usr/bin:/bin"},
                                  stdout=subprocess.PIPE, timeout=15)
            return json.loads(proc.stdout)

        fixture()
        try:
            for args in ((), ("unknown",), ("clean", "extra")):
                proc = subprocess.run([binary, "maintenance", *args], cwd=root, capture_output=True,
                                      env={"HOME": work, "PATH": "/usr/bin:/bin"}, timeout=5)
                assert proc.returncode == 2 and not proc.stdout and b"maintenance" in proc.stderr
                assert not (root / "runner.sqlite").exists()
            imports(run, fixture, hub)
            health(run, fixture, hub)
            retirement(root, run, fixture)
            instructions(root, run, fixture, hub)
            space(root, run)
            cleanup(root, run, fixture)
            db = sqlite3.connect(root / "runner.sqlite")
            try:
                publication(root, run, hub, db, fixture)
                publication_history(root, run, hub, db, fixture)
                publication_rotation(root, run, hub, db, fixture)
                diagnostics(run, fixture, hub, db)
                diagnostic_revisions(root, run, hub, db)
                assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            finally:
                db.close()
        finally:
            hub.shutdown()
            thread.join()


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
