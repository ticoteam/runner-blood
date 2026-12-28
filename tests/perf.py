"""Synthetic Linux, container and macOS observations. No process discovery."""
import json

from integration import fixture, run, KIND

MEM = "MemTotal: 1000 kB\nMemFree: 10 kB\nMemAvailable: 400 kB\nSwapTotal: 100 kB\nSwapFree: 60 kB\n"
PSI = "some avg10=12.34 avg60=5.67 avg300=1.23 total=12\nfull avg10=4.56 avg300=0.50 total=9\n"
DISK = {"total_bytes": 1024, "free_bytes": 300, "path": "private-canary"}
RAW = dict(platform="linux", cores=4, load=[5, 1.18, .4], meminfo=MEM, memory_psi=PSI,
           io_psi=PSI, systemd=True, disk=dict(state=DISK, projects=DISK),
           processes=["private-canary"], env={"name": "private-canary"})


def configure(hub, **synthetic):
    path = hub.root / "runner.json"
    current = json.loads(path.read_text())
    current.update(synthetic=synthetic, idle_exit_ms=550)
    path.write_text(json.dumps(current))


def fault_before_discovery():
    with fixture() as hub:
        fault = dict(file="src/drive.rs", line=4242, message="private-canary")
        configure(hub, follow=True, health=dict(panics=[fault, fault]))
        original = hub.handle
        traffic = []
        desired = f"runners/desired?kind={KIND}"

        def handle(path, data, key):
            traffic.append(path)
            if path == "runners/errors":
                assert data == dict(version="0.5.4", panics=[dict(file="src/drive.rs", line=4242)])
                return 503, {}
            if path == desired:
                return 200, dict(version="0.5.4")
            return original(path, data, key)

        hub.handle = handle
        run(hub)
        assert traffic[:2] == ["runners/errors", desired]
        assert traffic.count("runners/errors") == 1
        assert "runners/assignments" in traffic and "runners/heartbeat" in traffic


def gated(enabled, support):
    with fixture(["wait", "wait"]) as hub:
        configure(hub, follow=True, load_sample={"perf": RAW}, performance=dict(samples=[RAW, RAW], tick_ms=25))
        original = hub.handle
        starts, posted = {}, []

        def handle(path, data, key):
            if path == f"runners/desired?kind={KIND}":
                return 200, dict(version="0.5.4", features=dict(load_snapshot=support))
            if path == "runners/performance":
                posted.append(data)
                return 200, {}
            if path.endswith("/started"):
                starts[path.split("/")[1]] = data
            if path.endswith("/inputs"):
                return 200, {"stop": len(starts) == 2}
            status, answer = original(path, data, key)
            if path == "runners/heartbeat":
                answer.update(performance=enabled)
            return status, answer

        hub.handle = handle
        run(hub)
        assert len(starts) == len(hub.completions) == 2
        assert len(posted) == int(enabled)
        for aid, started in starts.items():
            assert started["thread_id"] == hub.starts[aid] and started["thread_id"]
            for report in (started, hub.completions[aid]):
                assert ("load_snapshot" in report) == (enabled and support)
                if enabled and support:
                    snap = report["load_snapshot"]
                    assert set(snap) == {"at", "running_turns", "cpu_pct", "mem_pct"}
                    assert snap["at"] > 0 and snap["cpu_pct"] == 125 and snap["mem_pct"] == 60
                    assert 1 <= snap["running_turns"] <= 2
        if enabled and support:
            assert starts["a2"]["load_snapshot"]["running_turns"] == 2


def series(samples, responses=()):
    with fixture() as hub:
        configure(hub, performance=dict(samples=samples, tick_ms=25))
        settings = hub.root / "runner.json"
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()), idle_exit_ms=550 + len(samples) * 80)))
        original = hub.handle
        posts = []

        def handle(path, data, key):
            if path == "runners/performance":
                assert key and set(data) == {"samples"}
                assert "private-canary" not in json.dumps(data)
                i = len(posts)
                posts.append(data["samples"])
                return responses[i] if i < len(responses) else 200, {}
            status, answer = original(path, data, key)
            if path == "runners/heartbeat":
                answer["performance"] = True
            return status, answer

        hub.handle = handle
        run(hub)
        return posts


def sample(first, second):
    batches = series([first, second])
    assert len(batches) == 1 and len(batches[0]) == 1
    row = batches[0][0]
    assert row["at"] > 0 and row["interval_s"] == 60 and row["active"] == 0
    return row


def stat(pid, name, ticks, start=7):
    return f"{pid} ({name}) S 1 42 42 0 -1 4194560 100 0 0 0 {ticks} 0 0 0 20 0 1 0 {start} 1000 300 0"


def platforms():
    first = dict(RAW, cpu="cpu 100 0 50 800 50 0 0 0 0 0",
                 processes=[stat(1, "cargo", 100), stat(2, "previous", 9000, start=6)])
    second = dict(RAW, cpu="cpu 120 0 55 865 60 0 0 0 900 5",
                  processes=[stat(1, "/private-canary/bin/cargo", 1900), stat(2, "cargo", 1800),
                             stat(3, "my (odd) name", 0), stat(4, "ignore --private-canary", 0), "invalid"])
    row = sample(first, second)
    assert row["scope"] == "host" and "memory_scope" not in row
    assert row["cpu"] == 25 and row["load"] == [5, 1.2, .4]
    assert (row["mem_total"], row["mem_used"]) == (1024000, 614400)
    assert (row["mem_psi"], row["io_psi"]) == (12.3, .5)
    assert row["swap_used"] == row["load_swap_used"] == 40960
    assert row["swap_total"] == row["load_swap_total"] == 102400
    assert row["procs"] == [dict(name="cargo", cpu=60, mem=600 * 4096, count=2),
                            dict(name="myoddname", cpu=0, mem=300 * 4096, count=1)]
    assert row["disk"] == [dict(volume="state", total_bytes=1024, free_bytes=300)]

    vm = ("Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages purgeable: 4.\n"
          "Pages wired down: 30.\nAnonymous pages: 50.\nPages occupied by compressor: 6.\nFile-backed pages: 600.\n")
    mac = dict(RAW, platform="darwin", memsize=4096 * 1024, vm_stat=vm,
               swapusage="total = 1024.00M  used = 256.00M  free = 768.00M (encrypted)")
    before = dict(mac, processes=["812 1 20480 0:02.50 /private-canary/Claude Helper"])
    after = dict(mac, processes=["812 1 20480 1:02.50 /private-canary/Claude Helper",
                                 "23 1 200 00:01.00 cli --private-canary"])
    row = sample(before, after)
    assert row["cpu"] == 25 and row["mem_used"] == 82 * 16384
    assert row["load_swap_total"] == 1024 ** 3 and row["load_swap_used"] == 256 * 1024 ** 2
    assert not {"swap_total", "swap_used", "mem_psi", "io_psi"}.intersection(row)
    assert row["procs"] == [dict(name="ClaudeHelper", cpu=100, mem=20480 * 1024, count=1)]

    cg = {"memory.max": "600000", "memory.current": "600000", "memory.stat": "inactive_file 100000",
          "memory.pressure": "some avg10=9.90", "cpu.max": "50000 100000", "cpu.stat": "usage_usec 7500000"}
    before = dict(RAW, docker=True, cgroup={"cpu.stat": "usage_usec 0"})
    row = sample(before, dict(RAW, docker=True, systemd=False, cgroup=cg))
    assert row["scope"] == row["memory_scope"] == "container"
    assert row["cpu"] == 25 and row["mem_psi"] == 9.9 and row["io_psi"] == .5
    assert row["mem_total"] == 600000 and row["mem_used"] == 500000
    row = sample(before, dict(RAW, docker=True, cgroup={**cg, "memory.max": "max"}))
    assert row["scope"] == "container" and row["memory_scope"] == "host" and row["mem_psi"] == 12.3


def retries():
    readings = [dict(cores=i) for i in range(1, 15)]
    batches = series(readings, [503] * 10 + [409, 422])
    assert [len(x) for x in batches] == list(range(1, 11)) + [10, 1, 1]
    assert [row["cores"] for row in batches[10]] == list(range(3, 13))
    batches = series(readings, [404])
    assert [[row["cores"] for row in batch] for batch in batches] == [[2], [13], [14]]


def admission_without_diagnostics():
    with fixture(["ordinary"]) as hub:
        original = hub.handle
        asked = []

        def handle(path, data, key):
            if path.endswith("/start-place"):
                asked.append(data)
                return 200, {"stop": True}
            status, answer = original(path, data, key)
            if path == "runners/heartbeat":
                answer.update(performance=False, start_places=True)
            if path == "jobs/claim" and answer.get("attempt"):
                answer["attempt"].update(start_reserved=True, start_reservation_seconds=60,
                                         fixture_pressure=[dict(perf=RAW)])
            return status, answer

        hub.handle = handle
        run(hub)
        # Only PSI is high. The wait reason presents memory utilization if known.
        assert asked == [{"waiting": "computer busy: memory 60%"}]
        assert not hub.starts and hub.completions["a1"]["outcome"] == "interrupted"


fault_before_discovery()
for on in (False, True):
    for supported in (False, True):
        gated(on, supported)
platforms()
retries()
admission_without_diagnostics()
print("PASS synthetic telemetry gates, Linux, macOS, container limits, privacy, retries and independent admission")
