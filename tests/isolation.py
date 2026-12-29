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


def identities(root):
    user = dict(op="identity", supervisor=501)
    other = dict(user, uid=" 10003 ")
    invalid = [None, 0, "0", 501, "bot", "-1", 2**32]
    rows = operations(root, *(dict(user, uid=n) for n in invalid),
                      *(dict(other, gid=g) for g in [" ", "bot", -1, 2**32]),
                      other, dict(other, gid=""), dict(other, gid="10002"), dict(other, gid=0))
    assert rows[:-4] == [{"enabled": False}] * (len(rows) - 4)
    assert rows[-4:] == [dict(enabled=True, uid=10003, gid=g) for g in (10003, 10003, 10002, 0)]
    prefix = dict(other, op="prefix", gid="10002")
    assert operations(root, prefix)[0]["prefix"] == [
        "/usr/bin/setpriv", "--reuid=10003", "--regid=10002", "--clear-groups",
        "--inh-caps=-all", "--ambient-caps=-all",
    ]
    take = dict(op="take", attempt="lease")
    grant = dict(take, op="grant", uid=10150, groups=[20002, 20001, 20002])
    release = dict(take, op="release", uid=10150)
    owner = dict(prefix, uid=10150)
    rows = operations(root, dict(op="pool", ids="10150-10151"), take, grant,
                      owner, dict(owner, uid=10151), dict(grant, attempt="stale"),
                      dict(release, processes=[dict(pid=82, uid=10150)]), owner,
                      dict(grant, op="revoke"), owner, grant, release,
                      dict(take, attempt="borrower"), owner, grant)
    assert rows[:3] == [{"available": 2}, {"uid": 10150}, {"ok": True}]
    assert rows[3]["prefix"][3] == rows[7]["prefix"][3] == "--groups=10002,20001,20002"
    assert rows[4]["prefix"][3] == rows[9]["prefix"][3] == rows[13]["prefix"][3] == "--clear-groups"
    assert rows[5] == rows[14] == {"error": "stale_lease"}
    assert rows[6] == {"error": "in_use"} and rows[8] == {"ok": True}
    assert rows[10:13] == [{"ok": True}, {"released": 10150}, {"uid": 10150}]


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
    marker.write_text('{"user":"user","root":"/fixture","release":"demo"}')
    rows = operations(root, user, dict(user, user=""), dict(user, user="other"), dict(user, foreign_owner=True))
    assert [r["detected"] for r in rows] == [True, False, False, False]
    marker.write_text('{"root":"/fixture"}')
    assert operations(root, user, dict(user, user="root")) == [{"detected": True}, {"detected": False}]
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
    activation = operations(root, dict(large, turn_limits="OFF"), dict(large, cloud=False, turn_limits="YeS"),
                            dict(large, booted=False, turn_limits="1"), dict(large, runner_unit="path/u.service"),
                            dict(large, runner_unit="u.slice"), dict(large, platform="darwin", turn_limits="true"))
    assert [r["active"] for r in activation] == [False, True, False, False, False, False]
    assert all((r["wrapper"] is not None) == r["active"] for r in activation)
    overrides = operations(root, *(dict(large, memory=n, cpu=c) for n, c in (
        ("12G", "400%"), ("50%", "0"), ("6144M", "off"), ("1.5 gb", " 12.5% "),
        ("1M", ""), ("auto", ""), ("", "6"), ("120%", "off"))))
    assert [r["memory"] for r in overrides[:4]] == [12 * GIB, 8 * GIB, 6 * GIB, GIB * 3 // 2]
    assert [r["cpu_usec"] for r in overrides[:4]] == [4000000, 0, 0, 125000]
    assert [r["error"] for r in overrides[4:]] == ["invalid_memory", "invalid_memory", "invalid_cpu", "invalid_memory"]
    scope = dict(large, attempt="a1b2-c3/../x y", pid=42)
    rows = operations(root, scope, dict(scope, stem="tico-turn-a1b2"),
                      dict(scope, stem="other.service"), dict(scope, stem="tico-turn-b;"), dict(large, pid=7))
    assert [r["scope"] for r in rows] == ["tico-turn-a1b2c3xy-42.scope", "tico-turn-a1b2-42.scope",
                                          "tico-turn-42.scope", "tico-turn-42.scope", "tico-turn-7.scope"]
    unit = "tico-job-a1-7.scope"
    job = dict(large, job=True, pid=7, attempt="a1", max_memory="8589934592\n", max_swap="0\n",
               max_pids="16384\n", cgroup=f"0::/user.slice/tico-work.slice/{unit}\n")
    bad_paths = ["0::/app.slice/tico-bot.service", "1:memory:/x",
                 f"0::/x/tico-work.slice.d/{unit}", "0::/tico-work.slice/tico-job-a1-8.scope"]
    bad_limits = [dict(job, **{k: v}) for k in ["max_swap", "max_memory", "max_pids"] for v in ["max", ""]]
    rows = operations(root, job, *(dict(job, cgroup=p) for p in bad_paths), *bad_limits,
                      dict(job, max_swap="4096"), dict(job, cloud=False))
    assert rows[0]["scope"] == unit and rows[0]["code"] == 0 and rows[0]["ceiling"] == 8 * GIB
    assert all(r["code"] == 125 for r in rows[1:])
    events = ["low 0\nmax 12\noom 1\noom_kill 1\noom_group_kill 0\n", "oom 1\noom_kill 0\n", ""]
    assert [r["oom_kills"] for r in operations(root, *(dict(job, events=e) for e in events))] == [1, 0, 0]
    assert operations(root, dict(job, max_pids="0"))[0]["code"] == 0
    for key in ("max_pids", "max_memory", "max_swap"):
        missing = job.copy()
        del missing[key]
        assert operations(root, missing)[0]["code"] == 125


def wrappers(root):
    plan = dict(op="limits", ram=16 * GIB, memory="10G", cores=8, cloud=True, pid=9, attempt="a")
    turn, shared, none = operations(root, plan, dict(plan, work_slice=True), dict(plan, cpu="off"))
    bus = "unix:path=/run/user/1000/bus"
    args = ["/x/tico-runner", "--turn-scope", "/usr/bin/busctl", str(10 * GIB), "6000000",
            "tico-bot.service", bus, "--"]
    assert turn["wrapper"] == args
    assert shared["wrapper"] == args[:-1] + ["tico-work.slice", "--"]
    assert none["wrapper"] == args[:4] + ["0"] + args[5:]
    unit = "tico-turn-a-9.scope"
    run = dict(op="wrapper", args=args + ["fixture"], stem="tico-turn-a", pid=9,
               cgroup=f"0::/app.slice/{unit}\n")
    first, without, together, refused = operations(
        root, run, dict(run, args=none["wrapper"] + ["fixture"]),
        dict(run, args=shared["wrapper"] + ["fixture"], cgroup=f"0::/tico-work.slice/{unit}\n"),
        dict(run, manager="refused"))
    expected = [f"--address={bus}", "--timeout=5", "call", "org.freedesktop.systemd1",
                "/org/freedesktop/systemd1", "org.freedesktop.systemd1.Manager",
                "StartTransientUnit", "ssa(sv)a(sa(sv))", unit, "fail", "6",
                "PIDs", "au", "1", "9", "MemoryMax", "t", str(10 * GIB), "OOMPolicy", "s", "stop",
                "BindsTo", "as", "1", "tico-bot.service", "Description", "s", "Tico turn",
                "CPUQuotaPerSecUSec", "t", "6000000", "0"]
    assert first == dict(code=0, kept=True, would_run=True, request=expected)
    assert without["request"] == expected[:10] + ["5"] + expected[11:-4] + ["0"]
    assert together["request"] == expected[:10] + ["7"] + expected[11:-1] + ["Slice", "s", "tico-work.slice", "0"]
    assert refused["code"] == 0 and refused["would_run"] and not refused["kept"]
    for bad in (["a", "b"], args, args[:-1] + ["fixture", "fixture"]):
        assert operations(root, dict(run, args=bad)) == [dict(code=2, would_run=False)]


def job_scopes(root):
    unit = "tico-job-a1-7.scope"
    spec = dict(op="limits", ram=16 * GIB, memory="1G", cloud=True, job=True, pid=7, attempt="a1",
                max_memory="8589934592\n", max_swap="0\n", max_pids="16384\n",
                cgroup=f"0::/user.slice/tico.slice/tico-work.slice/{unit}\n")
    uuid = "11111111-1111-4111-8111-111111111111"
    yes, optional, long_id, capped = operations(root, spec, dict(spec, must=False),
                                               dict(spec, attempt=uuid), dict(spec, attempt="b" * 55))
    assert long_id["wrapper"][8] == "tico-job-" + uuid.replace("-", "")
    assert capped["wrapper"][8] == "tico-job-" + "b" * 40
    args = ["/x/tico-runner", "--job-scope", "must", "/usr/bin/busctl", str(GIB),
            "tico-bot.service", "unix:path=/run/user/1000/bus", "tico-work.slice", "tico-job-a1", "--"]
    assert yes["wrapper"] == args and optional["wrapper"] == args[:2] + ["may"] + args[3:]
    run = dict(spec, op="wrapper", args=args + ["fixture"])
    accepted, unmoved, missing, refused, weak, may = operations(
        root, run, dict(run, cgroup="0::/app.slice/tico-bot.service\n"),
        dict(run, manager="missing"), dict(run, manager="refused"), dict(run, max_swap="4096"),
        dict(run, manager="refused", args=optional["wrapper"] + ["fixture"]))
    assert accepted["kept"] and accepted["code"] == 0 and accepted["would_run"]
    assert accepted["request"][8:11] == [unit, "fail", "6"]
    assert accepted["request"][-4:] == ["Slice", "s", "tico-work.slice", "0"]
    assert "CPUQuotaPerSecUSec" not in accepted["request"]
    for result in (unmoved, missing, refused, weak):
        assert result["code"] == 125 and not result["kept"] and not result["would_run"]
    assert may["code"] == 0 and not may["kept"] and may["would_run"]
    broken = [args]
    for index, text in ((4, "0"), (4, "broken"), (8, "tico-turn-a1"), (8, "tico-job-a;"), (9, "-")):
        row = args + ["fixture"]
        row[index] = text
        broken.append(row)
    assert operations(root, *(dict(run, args=a) for a in broken)) == [dict(code=2, would_run=False)] * len(broken)


def memory_failures(root):
    first = dict(op="limits", ram=16 * GIB, cloud=True, pid=4242, attempt="attempt-1")
    rows = operations(root, first, dict(first, attempt=""), dict(first, pid=0))
    kept = rows[0]["launch_unit"]
    assert kept == "tico-turn-attempt1-4242.scope"
    assert rows[1]["launch_unit"] is rows[2]["launch_unit"] is None
    run = dict(first, pid=77, attempt="attempt-2", kept_units=[kept], events="oom 1\noom_kill 1\n")
    cases = ["tico-turn-attempt2-77.scope", kept, "tico-turn-attempt1-5000.scope",
             "tico-turn-attempt22-1.scope", "tico-turn-attempt2-77.service"]
    rows = operations(root, *(dict(run, observed_unit=s) for s in cases),
                      dict(run, observed_unit=kept, kept_units=[]))
    assert [r["matches"] for r in rows] == [True, True, False, False, False, False]
    for row in rows[:2]:
        assert row["failure"].startswith("This turn used more than 9.6 GB of memory and was stopped")
    assert all(r["failure"] is None for r in rows[2:])
    no_kill = ["", "oom 1\noom_kill 0\n", "oom_group_kill 1", " oom_kill 1", "oom_kill\t1", "oom_kill x"]
    assert all(r["oom_kills"] == 0 and r["failure"] is None
               for r in operations(root, *(dict(run, events=s) for s in no_kill)))
    runner = "0::/user.slice/app.slice/tico-bot.service"
    assert [r["in_runner"] for r in operations(root, dict(run, cgroup=runner + "\n"),
                                               dict(run, cgroup=runner + ".d\n"))] == [True, False]


def sandbox(root):
    row = dict(op="sandbox", idle_secs="60", restart_code="75")
    rows = operations(root, *(dict(row, now=n, activity=state) for n, state in [
        (0, "idle"), (59, "idle"), (59, "busy"), (61, "idle"), (121, "settling"), (122, "idle")]))
    assert [r["due"] for r in rows] == [False] * 5 + [True]
    assert all(r["idle_enabled"] for r in rows)
    assert rows[0]["code"] == 75 and rows[-1]["code"] == 0 and not rows[0]["systemd"]
    disabled = operations(root, *(dict(row, idle_secs=t, now=n) for t in ("", "0", "-5", "soon") for n in (0, 99999)))
    assert all(not r["idle_enabled"] and not r["due"] and r["code"] == 75 for r in disabled)
    fixture = root / "systemd-fixture"
    fixture.symlink_to(root)
    assert not operations(root, row)[0]["systemd"]
    fixture.unlink()
    fixture.mkdir()
    off = ["", "0", "-1", "126", "256", "x"]
    rows = operations(root, *(dict(row, restart_code=v, idle_secs="0", now=99999) for v in off))
    assert all(r["systemd"] and not r["due"] and r["code"] == 0 for r in rows)
    assert [r["code"] for r in operations(root, *(dict(row, restart_code=c) for c in ("1", " 125 ")))] == [1, 125]
    virtual = dict(op="sandbox", runtime=" gVisor ")
    rows = operations(root, virtual, dict(virtual, flags="--fixture"),
                      dict(virtual, flags="--no-sandbox --a"), dict(virtual, runtime="firecracker"))
    assert [r["flags"] for r in rows] == ["--no-sandbox", "--fixture --no-sandbox", "--no-sandbox --a", ""]
    assert [r["flags"] for r in operations(root, dict(virtual, flags="  --no-sandbox-extra"),
                                           dict(virtual, flags=" --fixture\t--no-sandbox "))] == [
        "--no-sandbox-extra --no-sandbox", " --fixture\t--no-sandbox "]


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


for scenario in ownership, identities, hostile_fixtures, limits, wrappers, job_scopes, memory_failures, sandbox, sweep, cloud, searches:
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as tmp:
        workspace = Path(tmp)
        (workspace / ".synthetic").touch()
        scenario(workspace)
    print("isolation", scenario.__name__, "passed")
