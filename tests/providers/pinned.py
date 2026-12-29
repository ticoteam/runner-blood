"""Offline comparison of the ten public, pinned replay sessions.

Run on the trusted hosted verification worker. The bare reference already
exists there. Only counts and the fixed scenario labels may leave this process.
"""
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
from collections import deque
from threading import Timer


REVISION = "975f3542995bfadd5a729e461fe0a5568e2b037e"
SCENARIOS = {
    "claude": ("auth-expired", "compaction", "fallback-replay", "interrupt-mid-tool",
               "steer-during-background", "steer-mid-turn", "subagent", "turn"),
    "codex": ("auth-rejected", "limit-notice"),
}


def read(reference, key, name):
    target = f"{REVISION}:runner-rs/tests/fixtures/{key}/{name}"
    result = subprocess.run(
        ["git", "-C", reference, "show", target], stdin=subprocess.DEVNULL, capture_output=True,
        timeout=15, check=True, env={"PATH": "/usr/bin:/bin", "GIT_TERMINAL_PROMPT": "0",
                                     "GIT_NO_LAZY_FETCH": "1", "GIT_CONFIG_NOSYSTEM": "1"},
    )
    return result.stdout


def frame(host, value):
    # Match the pinned hosts/replay.rs unrepeatable fields. Turn cwd is
    # normalized there in addition to the opening thread's cwd and config.
    data = dict(value)
    if host == "claude":
        if "uuid" in data:
            data["uuid"] = "<any>"
        if data.get("type") == "control_request":
            data["request_id"] = "<any>"
    elif data.get("method") in ("thread/start", "thread/resume"):
        data["params"] = {**data["params"], "cwd": "<any>", "config": "<any>"}
    elif data.get("method") == "turn/start" and "cwd" in data["params"]:
        data["params"] = {**data["params"], "cwd": "<any>"}
    return data


def equal(expected, actual, wildcard=False):
    if wildcard and expected == "<any>":
        return True
    if type(expected) is not type(actual):
        return False
    if isinstance(expected, dict):
        return expected.keys() == actual.keys() and all(
            equal(expected[k], actual[k], wildcard) for k in expected)
    if isinstance(expected, list):
        return len(expected) == len(actual) and all(
            equal(x, y, wildcard) for x, y in zip(expected, actual))
    return expected == actual


def difference(left, right, wildcard=False):
    return abs(len(left)-len(right)) + sum(
        not equal(a, b, wildcard) for a, b in zip(left, right))


def mismatch_counts(expected, actual, stats):
    # Fixed counters only. No names or values derived from a recorded field
    # are printed, even when a newly introduced field breaks the contract.
    for kind in ("status", "delta", "act", "message", "tool", "rate_limits", "tokens", "turn_failed", "turn_completed"):
        def select(rows):
            return [e for e in rows if ("act" if "act" in e else e.get("kind")) == kind]

        left = select(expected)
        right = select(actual)
        different = difference(left, right)
        if different:
            stats[kind + "_diff"] = different
            if len(left) != len(right):
                stats[kind + "_wanted"] = len(left)
                stats[kind + "_produced"] = len(right)
            for key in ("text", "status", "error", "class", "code", "usage", "requests", "cost_usd",
                        "item_id", "summary", "final", "stop_reason", "delta_kind", "subagent", "warm_miss"):
                count = sum(not equal(a.get(key), b.get(key)) for a, b in zip(left, right))
                if count:
                    stats[kind + "_" + key + "_diff"] = count
            shape = sum(a.keys() != b.keys() for a, b in zip(left, right))
            if shape:
                stats[kind + "_shape_diff"] = shape


def normalize_event(host, event, transcript):
    normalized = dict(event)
    for key in ("thread_id", "turn_id"):
        if host in ("claude", "pi"):
            normalized.pop(key, None)
        elif isinstance(event.get(key), str) and f'"{event[key]}"' not in transcript:
            normalized[key] = "<runner>"
    return normalized


def exchange(child, message):
    # A single message is outstanding. Do not release the next recorded
    # provider response until the host has delivered all writes for this one.
    packet = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
    child.stdin.write(packet)
    child.stdin.flush()
    line = child.stdout.readline(64_000_001)
    if len(line) > 64_000_000 or not line.endswith(b"\n"):
        raise ValueError
    return json.loads(line)


def drive_peer(child, spec, stream, expected, fallback, stats, *, strict_controls=False, clock=False, quiet=False):
    host = spec["harness"]
    queue = deque()
    aliases = {}
    process = turns = inputs = 0
    active = closed = stopped = False
    generated, barriers = [], []
    request = {key: spec[key] for key in ("harness", "turns", "model", "effort", "mode",
                                          "session_id", "wall_seconds", "resident") if key in spec}
    if exchange(child, {"dir": "start", "spec": request}) != {"ready": True}:
        return False

    def step(message):
        nonlocal active
        response = exchange(child, message)
        if response["process"] != process or (closed and response["writes"]):
            raise ValueError
        active = response["active"]
        for line in response["writes"]:
            queue.append(json.loads(line))
        stats["pipe_steps"] += 1
        stats["pipe_controls"] += len(response["controls"])
        for control in response["controls"]:
            if control not in ("close", "TERM"):
                raise ValueError
            generated.append((process, control, inputs))

    def blocked(control):
        # The peer cannot continue before this control, so only time can pass.
        # Say no more than that. The host decides whether a deadline exists.
        if clock and active and not any(g[:2] == (process, control) for g in generated):
            stats["pipe_waits"] += 1
            step({"dir": "wait"})

    for row in stream:
        kind = row["dir"]
        # In the quiet-period schedule, the fake CLI can finish a burst of
        # queued output before the driver stops the host. No input is sent
        # to the host describing the barrier, the kind or the expected reply.
        if quiet and kind != "in" and not active and not stopped and turns == len(spec["turns"]):
            step({"dir": "stop"})
            stopped = True
        if kind == "spawn":
            if queue or active:
                return False
            process += 1
            turns += 1
            closed = False
            aliases.clear()
            step({"dir": "spawn"})
        elif kind == "out":
            # Only a pending request for another warm turn can wake the
            # host here. The recorded write remains solely on the peer.
            if closed:
                return False
            if not queue and not active and turns < len(spec["turns"]):
                turns += 1
                step({"dir": "warm"})
            if not queue:
                stats["pipe_blocked_reads"] += 1
                return False
            sent = queue.popleft()
            wanted = row["frame"]
            if not equal(frame(host, wanted), sent, wildcard=True):
                stats["pipe_frame_diff"] += 1
                return False
            if host == "claude" and wanted.get("type") == "user" and wanted.get("uuid"):
                if not isinstance(sent.get("uuid"), str) or not sent["uuid"]:
                    return False
                aliases[wanted["uuid"]] = sent["uuid"]
            stats["pipe_reads"] += 1
        elif kind == "in":
            inputs += 1
            if "frame" in row:
                incoming = row["frame"]
                if (host == "claude" and incoming.get("type") == "user" and incoming.get("isReplay")
                        and incoming.get("uuid") in aliases):
                    incoming = dict(incoming, uuid=aliases[incoming["uuid"]])
                    stats["pipe_echoes"] += 1
                step({"dir": "in", "frame": incoming})
            else:
                step({"dir": "in", "line": row["line"]})
        elif kind == "tick":
            inputs += 1
            step({"dir": "tick", "now_ms": row["now_ms"]})
        elif kind == "close":
            blocked("close")
            if queue:
                return False
            barriers.append((process, "close", inputs))
            closed = True
        elif kind == "signal":
            if row.get("signal") != "TERM":
                return False
            blocked("TERM")
            barriers.append((process, "TERM", inputs))
        elif kind == "exit":
            if queue:
                return False
            closed = True
            step({"dir": "exit", "code": row.get("code", 0), "stderr": row.get("stderr", "")})
            stopped = turns == len(spec["turns"])
        else:
            return False
        # Like the reference driver, stop the host after the final turn. Do
        # not send the recorded control kind or time to the host. Late provider
        # events can still arrive while the process drains.
        if not quiet and not active and not stopped and turns == len(spec["turns"]) and kind != "exit":
            step({"dir": "stop"})
            stopped = True
    if queue or active or turns != len(spec["turns"]):
        return False
    final = exchange(child, {"dir": "end"})
    child.stdin.close()
    if child.stdout.read(1) or child.wait(timeout=5):
        return False
    transcript = json.dumps(stream, ensure_ascii=False, separators=(",", ":"))
    actual = {
        "turns": [[normalize_event(host, event, transcript) for event in turn] for turn in final["turns"]],
        "after": [normalize_event(host, event, transcript) for event in final["after"]],
    }
    stats["pipe_events"] = sum(map(len, actual["turns"]))
    stats["pipe_after"] = len(actual["after"])
    stats["pipe_event_diff"] = int(not equal(expected, actual))
    stats["pipe_echo_diff"] = int(host == "claude" and fallback != final["echo_by_order"])
    stats["pipe_control_diff"] = difference(barriers, generated)
    stats["pipe_control_order_diff"] = difference([b[:2] for b in barriers], [g[:2] for g in generated])
    stats["pipe_control_late"] = sum(g[2] > b[2] for g, b in zip(generated, barriers))
    stats["pipe_control_missing"] = max(0, len(barriers) - len(generated))
    stats["pipe_control_extra"] = max(0, len(generated) - len(barriers))
    return not (stats["pipe_event_diff"] or stats["pipe_echo_diff"] or
                (strict_controls and stats["pipe_control_diff"]))


def compare_pipe(binary, spec, stream, expected, fallback, stats, *, strict_controls=False, clock=False, quiet=False):
    stats.update(pipe_steps=0, pipe_reads=0, pipe_echoes=0, pipe_controls=0,
                 pipe_blocked_reads=0, pipe_frame_diff=0)
    if clock:
        stats["pipe_waits"] = 0
    with tempfile.TemporaryDirectory() as home, subprocess.Popen(
        [binary, "provider-pipe"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, cwd=home, env={"HOME": home, "PATH": "/usr/bin:/bin"},
    ) as child:
        timer = Timer(45, child.kill)
        timer.start()
        try:
            return drive_peer(child, spec, stream, expected, fallback, stats,
                              strict_controls=strict_controls, clock=clock, quiet=quiet)
        finally:
            timer.cancel()
            timer.join()
            if child.poll() is None:
                child.kill()
            child.wait()


def compare(binary, reference, host, name, stats):
    path = f"{host}/replay/{name}"
    spec = json.loads(read(reference, path, "input.json"))
    stream = [json.loads(line) for line in read(reference, path, "transcript.ndjson").splitlines() if line.strip()]
    expected = json.loads(read(reference, path, "output.json"))
    if spec.get("harness") != host or spec.get("source", {}).get("real") is not True:
        return False
    inputs = 0
    writes, offsets, controls = [], [], []
    processes, process = [], 0
    uuids, echoes = set(), set()
    for row in stream:
        kind = row["dir"]
        item = row.get("frame") or {}
        if kind == "in":
            inputs += 1
            if item.get("type") == "user" and item.get("isReplay") and not item.get("parent_tool_use_id"):
                echoes.add(item.get("uuid"))
        elif kind == "out":
            writes.append(frame(host, item))
            offsets.append(inputs)
            processes.append(process)
            if item.get("type") == "user":
                uuids.add(item.get("uuid"))
        elif kind in ("close", "signal"):
            controls.append((row.get("signal", "close"), inputs))
        elif kind == "spawn":
            process += 1
        elif kind != "exit":
            return False
    stats.update(inputs=inputs, frames=len(writes), turns=len(spec["turns"]),
                 events=sum(map(len, expected["turns"])), after=len(expected["after"]), controls=len(controls))
    # A trace is data. Only the fixed runner command is executable. The expected
    # events stay in this comparator, never in the provider's input.
    request = json.dumps({"input": spec, "transcript": stream}, ensure_ascii=False,
                         separators=(",", ":")).encode()
    with tempfile.TemporaryDirectory() as home:
        run = subprocess.run([binary, "provider-replay"], input=request, capture_output=True,
                             timeout=45, cwd=home, env={"HOME": home, "PATH": "/usr/bin:/bin"})
    if run.returncode != 0:
        stats["runner_failures"] = 1
        return False
    actual = json.loads(run.stdout)
    turns = actual["turns"]
    events = expected["turns"]
    # The reference checks exact event arrays (including actions and after),
    # ordered writes, and the UUID matching mode. The fake in hosts/replay.rs
    # can consume a buffered write after delivering a group of responses.
    # Its close and signal entries are synchronization for the fake process.
    # Keep cross-direction positions as an independent, stricter measurement.
    contract = {
        "schema_diff": int(expected.keys() != {"turns", "after"}),
        "turn_diff": abs(len(turns)-len(events)),
        "event_diff": sum(difference(a, b) for a, b in zip(events, turns)),
        "after_diff": difference(expected["after"], actual["after"]),
        "frame_diff": difference(writes, actual["frames"], True),
        "echo_diff": int(host == "claude" and bool(echoes - uuids) != actual["echo_by_order"]),
    }
    actual_controls = list(zip(actual["controls"], actual["control_offsets"], strict=True))
    scheduling = {
        "offset_diff": difference(offsets, actual["offsets"]),
        "control_diff": difference(controls, actual_controls),
        "earlier_writes": sum(got < want for want, got in zip(offsets, actual["offsets"])),
        "later_writes": sum(got > want for want, got in zip(offsets, actual["offsets"])),
        "control_order_diff": difference([c[0] for c in controls], actual["controls"]),
    }
    stats.update(produced_events=sum(map(len, turns)), produced_frames=len(actual["frames"]),
                 produced_after=len(actual["after"]), produced_controls=len(actual["controls"]))
    stats.update(contract)
    stats.update(scheduling)
    # A stdin read may consume an already queued write. It cannot consume one
    # from a different child, after its pipe closed or beyond the next read.
    causal = {
        "blocked_reads": scheduling["later_writes"] + abs(len(offsets)-len(actual["offsets"])),
        "process_diff": difference(processes, actual["processes"]),
        "writes_after_close": actual["writes_after_close"],
    }
    stats.update(causal)
    stats["strict_failures"] = int(any(contract.values()) or any(scheduling.values()) or any(causal.values()))
    if contract["event_diff"] or contract["after_diff"]:
        mismatch_counts([e for turn in events for e in turn] + expected["after"],
                        [e for turn in turns for e in turn] + actual["after"], stats)
    peer = compare_pipe(binary, spec, stream, expected, bool(echoes - uuids), stats)
    stats["pipe_failures"] = int(not peer)
    # Every number above comes from the original comparison, without a clock.
    # A blocked peer may let time pass in this second run. Its exact control
    # result is reported on its own and never replaces the original.
    timed = {}
    try:
        exact = compare_pipe(binary, spec, stream, expected, bool(echoes - uuids), timed,
                             strict_controls=True, clock=True)
    except Exception:
        exact = False
        timed["pipe_errors"] = 1
    stats.update({key.replace("pipe_", "clock_", 1): count for key, count in timed.items()})
    stats["clock_failures"] = int(not exact)
    # Retain the immediate-stop result. Early controls are possible while
    # CLI output is buffered, but reversed, extra, missing and late controls
    # are not. Separately require exact positions with queued output drained.
    drained = {}
    drain_ok = compare_pipe(binary, spec, stream, expected, bool(echoes - uuids), drained,
                            strict_controls=True, clock=True, quiet=True)
    stats["quiet_control_diff"] = drained.get("pipe_control_diff", -1)
    stats["quiet_failures"] = int(not drain_ok)
    ordered = all(timed.get("pipe_" + field) == 0 for field in (
        "control_order_diff", "control_late", "control_missing", "control_extra",
        "event_diff", "echo_diff", "frame_diff", "blocked_reads"))
    return peer and ordered and drain_ok and not any(contract.values()) and not any(causal.values())


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        return 2
    binary, reference = (Path(arg).resolve(strict=True) for arg in sys.argv[1:])
    failed = 0
    for host, scenarios in SCENARIOS.items():
        for name in scenarios:
            counts = {}
            try:
                ok = compare(binary, reference, host, name, counts)
            except Exception:
                # Subprocess exceptions and JSON decoder errors can carry fixture
                # bytes. Deliberately do not print or chain them.
                ok = False
                counts["read_errors"] = 1
            print(f"{host}/{name}", "PASS" if ok else "FAIL",
                  *(f"{key}={int(number)}" for key, number in counts.items()), flush=True)
            failed += not ok
    return int(bool(failed))


if __name__ == "__main__":
    try:
        status = main()
    except Exception:
        status = 2
    sys.exit(status)
