"""Launch, sweep and adopt in a disposable fixture, as the current user.

No user, group, service or container is created. Only processes this driver
starts, found by a random mark, can be signalled.
"""

import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid

RUNNER = Path(sys.argv[1]).resolve()
LOOP = "import signal,sys,time\nif sys.argv[2]=='stubborn': signal.signal(signal.SIGTERM, signal.SIG_IGN)\n" \
       "open(sys.argv[1],'w').close()\ntime.sleep(120)"
# Starts a child in its own session, so ending the group cannot reach it.
ESCAPE = "import os,subprocess,sys,time\n" \
         "p=subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2],sys.argv[3]],start_new_session=True," \
         "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n" \
         "while not os.path.exists(sys.argv[2]): time.sleep(.01)\nprint(p.pid)"


def operations(root, *rows):
    result = subprocess.run([RUNNER, "isolation"], cwd=root, env={"PATH": os.defpath, "HOME": str(root)},
                            input="".join(json.dumps(row) + "\n" for row in rows),
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.returncode
    replies = [json.loads(line) for line in result.stdout.splitlines()]
    assert len(replies) == len(rows)
    return replies


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # An orphan can wait a moment for its new parent to collect it.
    state = subprocess.run(["/bin/ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


def gone(pid):
    deadline = time.monotonic() + 5
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.02)
    return not alive(pid)


def launching(root):
    mark = uuid.uuid4().hex
    launch = dict(op="launch", turn_mark=mark)
    host = ["HOME=/fixture-home", "HUB_TOKEN=runner-secret", "AWS_SECRET_ACCESS_KEY=host-secret", "LC_ALL=C",
            "GH_TOKEN=host-token", "LD_PRELOAD=/evil"]
    grants = ["COMPANY_KEY=granted=value", "PATH=/evil", "TICO_GITHUB_TOKENS=x", "HUB_TOKEN=x"]
    shown, = operations(root, dict(launch, args=["/usr/bin/env"], env=host, grants=grants))
    rows = set(shown["stdout"].splitlines())
    rows = {row for row in rows if not row.startswith("__CF")}
    assert rows == {"HOME=/fixture-home", "LC_ALL=C", "COMPANY_KEY=granted=value", f"TICO_TURN_MARK={mark}",
                    "PATH=/usr/local/bin:/usr/bin:/bin"}
    assert shown["code"] == 0 and sorted(shown["refused"]) == ["HUB_TOKEN", "PATH", "TICO_GITHUB_TOKENS"]

    (root / "work").mkdir()
    code, bad, missing, relative, parent, unmarked = operations(
        root, dict(launch, args=["/bin/sh", "-c", "pwd; : > made; exit 7"], path="work"),
        dict(launch, args=["/bin/sh", "-c", "kill -9 $$"]), dict(launch, args=["/nonexistent/program"]),
        dict(launch, args=["env"]), dict(launch, args=["/usr/bin/env"], path="../"), dict(op="launch", args=["/usr/bin/env"]))
    assert code["code"] == 7 and code["stdout"].strip() == str(root / "work")
    assert stat.S_IMODE((root / "work/made").stat().st_mode) == 0o664
    assert bad["code"] == 128 + signal.SIGKILL and missing["code"] == 127
    assert relative == parent == {"error": "invalid_launch"} and unmarked == {"error": "invalid_mark"}

    # A background child of the same group ends with the program.
    child, = operations(root, dict(launch, args=["/bin/sh", "-c", "sleep 120 & echo $!"]))
    assert gone(int(child["stdout"]))
    began = time.monotonic()
    late, = operations(root, dict(launch, args=["/bin/sleep", "60"], timeout_ms=300))
    assert late == {"error": "launch_failed"} and time.monotonic() - began < 20


def identity(root):
    mark = uuid.uuid4().hex
    launch = dict(op="launch", turn_mark=mark, args=["/usr/bin/id", "-u"], uid=10100)
    # As root this program would really change user, which is another check.
    assert os.geteuid(), "run this driver as an ordinary user: it checks the refusals root never sees"
    open_, strict = operations(root, launch, dict(launch, strict=True))
    assert open_["isolated"] is False and open_["fallback"] == "unprivileged"
    assert int(open_["stdout"]) == os.geteuid()
    assert strict == {"error": "isolation_unavailable"}
    return "fallback"


def sweeping(root):
    mark, other = uuid.uuid4().hex, uuid.uuid4().hex

    def escaped(turn, name, how):
        reply, = operations(root, dict(op="launch", turn_mark=turn, args=[sys.executable, "-c", ESCAPE, LOOP, name, how]))
        assert reply["code"] == 0, reply
        return int(reply["stdout"])

    mine = [escaped(mark, "a", "polite"), escaped(mark, "b", "stubborn")]
    theirs = escaped(other, "c", "polite")
    plain = subprocess.Popen(["/bin/sleep", "120"])
    # Any computer can have a process that ended and was never collected.
    ended = subprocess.Popen(["/bin/sh", "-c", "exit 0"])
    try:
        assert gone(ended.pid) and all(alive(pid) for pid in [*mine, theirs])
        report, again = operations(root, dict(op="sweep_turn", turn_mark=mark), dict(op="sweep_turn", turn_mark=mark))
        assert report["stopped"] == 2 and report["left"] == 0, report
        assert report["text"].startswith("Turn ended: stopped 2 processes it left running: ")
        assert report["leftover_processes"]["count"] == 2 and mark not in json.dumps(report)
        assert again == {"stopped": 0, "left": 0}
        assert all(gone(pid) for pid in mine)
        assert alive(theirs) and plain.poll() is None
        kept, = operations(root, dict(op="sweep_turn", turn_mark=other, keep=[theirs]))
        assert kept == {"stopped": 0, "left": 0} and alive(theirs), kept
        assert operations(root, dict(op="sweep_turn", turn_mark="x")) == [{"error": "invalid_mark"}]
        # One request can name several turns and still spares every other one.
        third, fourth = uuid.uuid4().hex, uuid.uuid4().hex
        mine += [escaped(third, "d", "polite"), escaped(fourth, "e", "polite")]
        both, = operations(root, dict(op="sweep_turn", turn_mark=f"{third} {fourth}"))
        assert both["stopped"] == 2 and both["left"] == 0, both
        assert all(gone(pid) for pid in mine) and alive(theirs) and plain.poll() is None
    finally:
        ended.wait()
        plain.kill()
        plain.wait()
        for pid in [*mine, theirs]:
            if alive(pid):
                os.kill(pid, signal.SIGKILL)


def adopting(root):
    outside = root / "outside"
    outside.write_text("untouched\n")
    outside.chmod(0o600)
    tree = root / "tree"
    (tree / "sub").mkdir(parents=True)
    (tree / "sub/file").write_text("x")
    (tree / "run").write_text("#!/bin/sh\n")
    (tree / "run").chmod(0o700)
    (tree / "link").symlink_to(outside)
    shared, = operations(root, dict(op="adopt", path="tree", shared=True))
    assert shared["changed"] == 4 and shared["isolated"] is False
    modes = {name: stat.S_IMODE((tree / name).stat().st_mode) & 0o777 for name in ("sub", "sub/file", "run")}
    assert modes == {"sub": 0o770, "sub/file": 0o660, "run": 0o770}
    assert stat.S_IMODE(outside.stat().st_mode) == 0o600
    operations(root, dict(op="adopt", path="tree"))
    assert stat.S_IMODE((tree / "sub/file").stat().st_mode) == 0o600
    # A hard link could be somebody else's file. It stays as it is, and the
    # rest is still handed over whatever the order of the folder's entries.
    os.link(outside, tree / "hard")
    os.mkfifo(tree / "pipe", 0o600)
    linked, = operations(root, dict(op="adopt", path="tree", shared=True))
    assert linked["changed"] == 4 and linked["kept"] == 2, linked
    assert stat.S_IMODE(outside.stat().st_mode) == 0o600 and stat.S_IMODE((tree / "pipe").stat().st_mode) == 0o600
    assert stat.S_IMODE((tree / "sub/file").stat().st_mode) == 0o660
    for path in ("", ".", "../tree", "/tmp", "tree/link"):
        assert operations(root, dict(op="adopt", path=path)) == [{"error": "invalid_folder"}]


def main():
    os.umask(0o077)
    for check in (launching, identity, sweeping, adopting):
        with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as folder:
            root = Path(folder).resolve()
            (root / ".synthetic").touch(mode=0o600)
            note = check(root)
            print(json.dumps({"check": check.__name__, "ok": True, **({"note": note} if note else {})}))


if __name__ == "__main__":
    main()
