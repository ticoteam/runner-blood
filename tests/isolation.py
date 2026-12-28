"""Only isolated synthetic fixtures. No OS account or live process discovery."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


RUNNER = Path(sys.argv[1]).resolve()
GIB = 1 << 30


def operations(root, *rows):
    result = subprocess.run(
        [RUNNER, "isolation"], cwd=root, env={"PATH": os.defpath, "HOME": str(root)},
        input="".join(json.dumps(row) + "\n" for row in rows),
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.returncode
    replies = [json.loads(line) for line in result.stdout.splitlines()]
    assert len(replies) == len(rows)
    return replies


def ownership(root):
    rows = operations(root, {"op": "identity"}, {"op": "identity", "uid": 1000},
                      {"op": "identity", "uid": 10100}, {"op": "identity", "uid": 10100, "gid": 8})
    assert rows == [{"enabled": False}] * 2 + [
        {"enabled": True, "uid": 10100, "gid": 10100},
        {"enabled": True, "uid": 10100, "gid": 8},
    ]
    invalid = ["", "0-0", "10002-10100", "10003-10100", "10100-10164", "10102-10101",
               "10100", "10100-10100-10101"]
    pool = dict(op="pool", ids="10100-10163")
    rows = operations(root, *(dict(pool, ids=t) for t in invalid),
                      dict(pool, supervisor=10100), dict(pool, platform="darwin"), pool)
    assert all("error" in r for r in rows[:-1]) and rows[-1] == {"available": 64}
    pair = dict(pool, ids="10100-10101")
    a = dict(op="take", attempt="a")
    b = dict(a, attempt="b")
    c = dict(a, attempt="c")
    release = dict(a, op="release", uid=10100)
    rows = operations(root, pair, a, a, b, c, dict(release, attempt="b"),
                      dict(release, processes=[dict(pid=12, uid=10100)]), release, c, release)
    assert rows == [
        {"available": 2}, {"uid": 10100}, {"uid": 10100}, {"uid": 10101},
        {"error": "exhausted"}, {"error": "stale_lease"}, {"error": "in_use"},
        {"released": 10100}, {"uid": 10100}, {"error": "stale_lease"},
    ]
    homes = root / "turn-homes"
    for member in (10100, 10101):
        directory = homes / str(member)
        assert directory.stat().st_mode & 0o777 == 0o700
        scratch = directory / "scratch"
        assert scratch.stat().st_uid == os.geteuid()
        assert scratch.stat().st_mode & 0o777 == 0o600
    assert operations(root, pair, a, b, release)[-1] == {"released": 10100}
    assert not (homes / "10100").exists() and (homes / "10101/scratch").exists()
    assert operations(root, pair) == [{"available": 2}]
    assert not list(homes.iterdir())


def hostile_fixtures(root):
    homes = root / "turn-homes"
    homes.mkdir(mode=0o700)
    target = root / "untouched"
    target.mkdir(mode=0o700)
    original = target / "scratch"
    original.write_text("fixture")
    (homes / "10100").symlink_to(target)
    for name in ["10101", "10102", "10103", "10104", "10105"]:
        (homes / name).mkdir(mode=0o700)
    (homes / "10101/scratch").symlink_to(original)
    os.link(original, homes / "10102/scratch")
    (homes / "10103/unexpected").touch()
    os.mkfifo(homes / "10104/scratch")
    (homes / "10105").chmod(0o755)
    rows = operations(root, dict(op="pool", ids="10100-10106"), dict(op="take", attempt="a"))
    assert rows == [{"available": 1}, {"uid": 10106}]
    assert original.read_text() == "fixture" and original.stat().st_nlink == 2
    assert (homes / "10103/unexpected").exists()


def cloud(root):
    user = dict(op="cloud", user="user")
    parent = root / "base"
    parent.mkdir(mode=0o755)
    marker = parent / "cloud-machine.json"
    assert not operations(root, user)[0]["detected"]
    marker.write_text('{"user":"user"}')
    rows = operations(root, user, dict(user, user=""), dict(user, user="other"), dict(user, foreign_owner=True))
    assert [r["detected"] for r in rows] == [True, False, False, False]
    marker.write_text("{}")
    assert operations(root, user)[0]["detected"]
    marker.chmod(0o666)
    assert not operations(root, user)[0]["detected"]
    marker.chmod(0o644)
    parent.chmod(0o777)
    assert not operations(root, user)[0]["detected"]
    parent.chmod(0o755)
    for invalid in ["broken", '["user"]']:
        marker.write_text(invalid)
        assert not operations(root, user)[0]["detected"]
    actual = root / "other"
    actual.write_text("{}")
    marker.unlink()
    marker.symlink_to(actual)
    assert not operations(root, user)[0]["detected"]


def limits(root):
    large = dict(op="limits", ram=16 * GIB, cores=8, cloud=True)
    rows = operations(root, large, dict(large, ram=6 * GIB), dict(large, ram=4 * GIB, cores=0),
                      dict(large, platform="darwin"), dict(large, cloud=False))
    assert rows[0]["active"] and rows[0]["memory"] == 16 * GIB // 10 * 6
    assert rows[0]["cpu_usec"] == 6000000
    assert rows[1]["memory"] == 4 * GIB and rows[2]["memory"] == 4 * GIB // 10 * 9
    assert rows[2]["cpu_usec"] == 750000
    assert not rows[3]["active"] and not rows[4]["active"]
    overrides = operations(root, *(dict(large, memory=n, cpu=c) for n, c in (
        ("12G", "400%"), ("50%", "0"), ("6144M", "off"), ("1.5 gb", " 12.5% "),
        ("1M", ""), ("auto", ""), ("", "6"), ("120%", "off"))))
    assert [r["memory"] for r in overrides[:4]] == [12 * GIB, 8 * GIB, 6 * GIB, GIB * 3 // 2]
    assert [r["cpu_usec"] for r in overrides[:4]] == [4000000, 0, 0, 125000]
    assert [r["error"] for r in overrides[4:]] == ["invalid_memory", "invalid_memory", "invalid_cpu", "invalid_memory"]
    scope = dict(large, attempt="a1b2-c3/../x y", pid=42)
    rows = operations(root, scope, dict(scope, stem="tico-turn-a1b2"),
                      dict(scope, stem="other.service"), dict(scope, stem="tico-turn-b;"))
    assert [r["scope"] for r in rows] == ["tico-turn-a1b2c3xy-42.scope", "tico-turn-a1b2-42.scope",
                                          "tico-turn-42.scope", "tico-turn-42.scope"]
    unit = "tico-job-a1-7.scope"
    job = dict(large, job=True, pid=7, attempt="a1", max_memory="8589934592\n", max_swap="0\n",
               max_pids="16384\n", cgroup=f"0::/user.slice/tico-work.slice/{unit}\n")
    bad_paths = ["0::/app.slice/tico-bot.service", "1:memory:/x",
                 f"0::/x/tico-work.slice.d/{unit}", "0::/tico-work.slice/tico-job-a1-8.scope"]
    bad_limits = [dict(job, **{k: v}) for k in ["max_swap", "max_memory", "max_pids"] for v in ["max", ""]]
    rows = operations(root, job, *(dict(job, cgroup=p) for p in bad_paths), *bad_limits,
                      dict(job, max_swap="4096"), dict(job, cloud=False))
    assert rows[0]["scope"] == unit and rows[0]["code"] == 0
    assert all(r["code"] == 125 for r in rows[1:])
    events = ["low 0\nmax 12\noom 1\noom_kill 1\noom_group_kill 0\n", "oom 1\noom_kill 0\n", ""]
    assert [r["oom_kills"] for r in operations(root, *(dict(job, events=e) for e in events))] == [1, 0, 0]


def sandbox(root):
    row = dict(op="sandbox", idle_secs="60", restart_code="75")
    rows = operations(root, *(dict(row, now=n, activity=state) for n, state in [
        (0, "idle"), (59, "idle"), (59, "busy"), (61, "idle"), (121, "settling"), (122, "idle")]))
    assert [r["due"] for r in rows] == [False] * 5 + [True]
    assert rows[0]["code"] == 75 and rows[-1]["code"] == 0 and not rows[0]["systemd"]
    (root / "systemd-fixture").mkdir()
    off = ["", "0", "-1", "256", "x"]
    rows = operations(root, *(dict(row, restart_code=v, idle_secs="0", now=99999) for v in off))
    assert all(r["systemd"] and not r["due"] and r["code"] == 0 for r in rows)
    virtual = dict(op="sandbox", runtime=" gVisor ")
    rows = operations(root, virtual, dict(virtual, flags="--fixture"),
                      dict(virtual, flags="--no-sandbox --a"), dict(virtual, runtime="firecracker"))
    assert [r["flags"] for r in rows] == ["--no-sandbox", "--fixture --no-sandbox", "--no-sandbox --a", ""]


def sweep(root):
    members = [
        dict(pid=1, mark="own"), dict(pid=7, mark="own"), dict(pid=8, mark="own"),
        dict(pid=9, group=8), dict(pid=10, group=8, mark="other"), dict(pid=11, session=99),
        dict(pid=12, born=1, current=2, mark="own"), dict(pid=13, zombie=True, mark="own"),
        dict(pid=14, mark="own"), dict(pid=15, tracked=True), dict(pid=16, grouped=True),
        dict(pid=17, mark="own"), dict(pid=18, parent=17, mark="own"),
        dict(pid=19, parent=18, grouped=True), dict(pid=20), dict(pid=21, group=20),
        dict(pid=22, parent=23, mark="own"), dict(pid=23, parent=22, mark="own"),
    ]
    row = dict(op="sweep", supervisor=7, keep=[8], keep_trees=[17], groups=[8, 20, 99], processes=members[::-1])
    rows = operations(root, row, dict(row, keep=[8, 20]), dict(row, processes=[members[0]] * 2),
                      {"op": "probe"})
    assert rows[0] == {"candidates": [9, 11, 14, 15, 16]}
    assert rows[1] == {"candidates": [9, 11, 14, 15, 16, 21]}
    assert rows[2] == {"error": "duplicate_pid"}
    assert rows[3] == {"limits": True, "cleanup": True}


def searches(root):
    wide = ["find / -name x", "/usr/bin/find /fixture -name file", "bfs -S dfs -regextype opt / -type f",
            "find -L /fixture/workspace/ -name file", "find / -maxdepth 8 -name x", "grep -rn total /",
            "ugrep --recursive total /fixture", "rg -l total /fixture", "rg --files /"]
    narrow = ["find . -name x", "find /fixture/workspace/task -name x", "find /fixture2 -path / -name x",
              "find . -exec grep /fixture", "find /fixture/workspace -maxdepth 1 -name bot",
              "rg -g *.rs /fixture/workspace src", "grep -rn -m 1 /fixture .", "find . -not -path /fixture",
              "grep -n / notes", "grep total /", "rg / src", "ls /", ""]
    procs = [dict(pid=100+i, tracked=True, argv=line.split()) for i, line in enumerate(wide + narrow)]
    procs += [dict(pid=201, tracked=False, argv=["find", "/"]),
              dict(pid=202, tracked=True, argv=["find", "/"], born=1, current=2)]
    event = dict(op="searches", disk_busy=True, processes=procs)
    rows = operations(root, event, event, dict(event, disk_busy=False), event)
    assert [r["candidates"] for r in rows] == [[], list(range(100, 100 + len(wide))), [], []]


for scenario in ownership, hostile_fixtures, limits, sandbox, sweep, cloud, searches:
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as tmp:
        workspace = Path(tmp)
        (workspace / ".synthetic").touch()
        scenario(workspace)
    print("isolation", scenario.__name__, "passed")
