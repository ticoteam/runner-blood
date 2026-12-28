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


REVISION = "c4cf6bd11319fd042c6d2156ad8bdc991ba35327"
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
    return not any(contract.values()) and not any(causal.values())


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
