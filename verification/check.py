"""Check observations from the Blood executable against the pinned Tico models."""

import argparse
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

REV = "c4cf6bd11319fd042c6d2156ad8bdc991ba35327"
BLOBS = {
    "CodexReleaseHost.broken.cfg": "f49a1edfb8ca54bdebff3711e9d18c4a1949df71",
    "CodexReleaseHost.cfg": "a00e365d21bd8cae16471b97cec14bcdae8919ea",
    "CodexReleaseHost.tla": "39383992acb94065e396c39e24efb3c63b773295",
    "RunnerUpdateDrain.broken.cfg": "23d7dd7baf9ab88f7c4996e7ade0f0890691dbe8",
    "RunnerUpdateDrain.cfg": "d1453b0c77577ce067091d018e972a50b1de1e39",
    "RunnerUpdateDrain.tla": "524ff58514b82f2f0050e1b84c74454f2fb0faa9",
}

# Action order is checked independently. An empty or truncated trace could
# otherwise conform because a prefix of a valid behavior is valid, too.
SCHEDULES = {
    "CodexReleaseHost": {
        "handoff": "Park1 ReleaseIf Take2 Park2",
        "lost-before-release": "Lose Park1 Stop1 Fresh2 Park2",
        "lost-kept": "Park1 LoseKept ReleaseIf Fresh2 Park2",
        "lost-after-park": "Park1 LoseKept Take2 Park2 ReleaseIf",
        "turn-running": "Refuse1 Stop1 Fresh2 Park2",
        "interrupt-ends": "Interrupt1 Park1 ReleaseIf Take2 Park2",
        "interrupt-timeout": "Interrupt1 GiveUp1 Stop1 Fresh2 Park2",
    },
    "RunnerUpdateDrain": {
        "normal": "IdleCheck DecideStart DecideEnd IdleCheck IdleCheck DecideStart DecideEnd IdleCheck",
        "decide-race": "DecideStart DecideEnd DecideStart IdleCheck DecideEnd IdleCheck DecideStart DecideEnd IdleCheck",
        "drain": "DecideStart DecideEnd DrainStart DrainEnd IdleCheck",
    },
}
FIELDS = {
    "CodexReleaseHost": "pc1 turn1 lost parked parkedBy a2 killed foreignEvicted",
    "RunnerUpdateDrain": "pending running state decides dpc bpc launches updaterAlive claimedWhileUpdating",
}


def fetch(root, source, reference=None):
    for name, expected in BLOBS.items():
        if reference is not None:
            # The verification job already fetched this exact tree for
            # replay. Read only the six model blobs, never check it out.
            data = subprocess.check_output(
                ["git", "-C", reference, "cat-file", "blob", f"{REV}:formal/{name}"], timeout=30,
            )
        elif source:
            data = (source / name).read_bytes()
        else:
            url = f"https://raw.githubusercontent.com/ticoteam/tico/{REV}/formal/{name}"
            for attempt in range(4):
                try:
                    with urlopen(url, timeout=30) as response:
                        data = response.read(1_000_000)
                    break
                except (URLError, TimeoutError) as error:
                    if attempt == 3 or (isinstance(error, HTTPError) and error.code < 500 and error.code != 429):
                        raise
                    print("Transient error retrieving pinned model, retrying", name, flush=True)
                    time.sleep(2 ** attempt)
        oid = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
        if oid != expected:
            raise ValueError(f"unexpected upstream file {name}")
        (root / name).write_bytes(data)


def check(root, *args, expected=0, **fields):
    command = ["npx", "--yes", "everystate@0.4.3", *args]
    result = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=180)
    report = {}
    for line in result.stdout.splitlines():
        if line.startswith("{"):
            report = json.loads(line)
    if result.returncode != expected or any(report.get(k) != v for k, v in fields.items()):
        raise ValueError(f"{args} got {result.returncode}, expected {expected} {fields}, "
                         f"observed {report.get('status')} {report.get('name')} {report.get('line')}")
    print(f"PASS {' '.join(args)} exit={expected} {fields}", flush=True)


def invariants(root, model):
    check(root, "-json", "-config", f"{model}.cfg", f"{model}.tla", status="ok")
    broken = (root / f"{model}.broken.cfg").read_text()
    promises = re.search(r"^INVARIANTS TypeOK (.+)$", broken, re.M).group(1).split()
    for promise in promises:
        cfg = f"{promise}.cfg"
        (root / cfg).write_text(re.sub(r"^INVARIANTS .+$", f"INVARIANTS TypeOK {promise}", broken, flags=re.M))
        args = ["-json", "-config", cfg, f"{model}.tla"]
        if promise == "NeverParkWhileTurnStillRunning":
            check(root, *args, status="ok")
        else:
            check(root, *args, expected=12, status="invariant", name=promise)


def conform(root, binary, model, schedule, expected):
    result = subprocess.run(
        [binary, "fv-trace", schedule], cwd=root, check=True, capture_output=True, timeout=30,
    )
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    if [r.get("action") for r in rows] != [None, *expected.split()]:
        raise ValueError(f"incorrect action sequence for {schedule}")
    if any(set(row["state"]) != set(FIELDS[model].split()) for row in rows):
        raise ValueError(f"missing or unexpected observations for {schedule}")
    name = f"{model}-{schedule}.jsonl"
    (root / name).write_text("".join(json.dumps(row) + "\n" for row in rows))
    cmd = ["conform", "-json", "-trace", name]
    if schedule == "interrupt-ends":
        cmd += ["-hidden", "1"]
    check(root, *cmd, "-config", f"{model}.cfg", f"{model}.tla")
    if schedule == "decide-race":
        check(root, *cmd, "-config", f"{model}.broken.cfg", f"{model}.tla", expected=20, line=6)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--formal", type=Path, help="read pinned model files from this directory")
    inputs.add_argument("--reference", type=Path, help="read pinned model blobs from this Git repository")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        fetch(root, args.formal, args.reference)
        print(f"Validated {len(BLOBS)} pinned model inputs", flush=True)
        for model, schedules in SCHEDULES.items():
            invariants(root, model)
            for schedule, actions in schedules.items():
                conform(root, args.binary.resolve(), model, schedule, actions)


if __name__ == "__main__":
    main()
