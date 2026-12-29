"""Leaving root, handing files over and sweeping, as root with real bot users.

    sudo python3 tests/real_os_identity.py RUNNER

Only the Blood runner has these as commands of their own. A whole turn as
another user is in tests/real_os_turns.py."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

from real_os import LINUX, alive, built_stray, call, eventually, hosted

RUNNER = Path(sys.argv[1]).resolve()
ONE, TWO = 10100, 10101
PYTHON = os.path.realpath(sys.executable)
SECRET = "synthetic-secret-of-the-runner"


def operations(root, *rows, prefix=()):
    done = subprocess.run([*prefix, RUNNER, "isolation"], cwd=root, env={"PATH": os.defpath, "HOME": str(root)},
                          input="".join(json.dumps(row) + "\n" for row in rows), capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, (done.returncode, done.stderr[-500:])
    return [json.loads(line) for line in done.stdout.splitlines()]


def as_bot(root, words, uid=ONE, prefix=(), **extra):
    row, = operations(root, dict(op="launch", turn_mark=uuid.uuid4().hex, uid=uid, home="/nonexistent", strict=True,
                                 args=words, **extra), prefix=prefix)
    return row


def python(*words):
    """Python for a bot user, with what it complains about in its answer."""
    return ["/bin/sh", "-c", 'exec "$@" 2>&1', "sh", PYTHON, "-I", "-c", *map(str, words)]


def folder(root, name, uid):
    path = root / name
    path.mkdir()
    (path / "own").write_text("mine\n")
    row, = operations(root, dict(op="adopt", path=name, uid=uid, shared=False))
    assert row["isolated"] and row["changed"] == 2 and row["kept"] == 0, row
    return path


# Every way back to root that a process has without help from a file.
BACK = """import ctypes, os
c = ctypes.CDLL(None, use_errno=True)
for name, call in dict(setuid=lambda: os.setuid(0), seteuid=lambda: os.seteuid(0), setgid=lambda: os.setgid(0),
        setreuid=lambda: os.setreuid(0, 0), setregid=lambda: os.setregid(0, 0), groups=lambda: os.setgroups([0]),
        other=lambda: os.setuid(10101), chroot=lambda: os.chroot("/")).items():
    try:
        call()
        print("OPEN", name)
    except OSError:
        pass
# The process's own groups. On macOS Python asks the user database instead.
held = (ctypes.c_uint32 * 64)()
count = c.getgroups(64, held)
assert count >= 0, ctypes.get_errno()
print(os.getuid(), os.geteuid(), os.getgid(), os.getegid(), sorted(set(held[:count]) - {os.getgid()}))
"""


def for_good(root):
    """From root to a bot user, with no group, right or way back left."""
    folder(root, "one", ONE)
    prefixes = [()]
    if LINUX:
        # Whatever starts the runner may have given it rights to pass on.
        prefixes += [("/usr/bin/setpriv", "--groups=4,27,0", "--inh-caps=+all", "--ambient-caps=+all"),
                     ("/usr/bin/setpriv", "--securebits=+no_setuid_fixup", "--inh-caps=+all")]
    for prefix in prefixes:
        row = as_bot(root, python(BACK), path="one", prefix=prefix)
        assert row["code"] == 0 and row["isolated"] is True, (prefix, row)
        assert row["stdout"].splitlines() == [f"{ONE} {ONE} {ONE} {ONE} []"], (prefix, row["stdout"])
        if not LINUX:
            continue
        status = dict(line.split(":", 1) for line in as_bot(root, ["/bin/cat", "/proc/self/status"], path="one",
                                                            prefix=prefix)["stdout"].splitlines())
        assert status["Uid"].split() == status["Gid"].split() == [str(ONE)] * 4 and not status["Groups"].split(), status
        assert all(int(status[key], 16) == 0 for key in ("CapInh", "CapPrm", "CapEff", "CapAmb")), (prefix, status)
        assert status["NoNewPrivs"].strip() == "1", status
        # A copy of a shell that root made setuid gives nothing either.
        shell = Path("/usr/local/bin/real-os-setuid-id")
        shutil.copy("/usr/bin/id", shell)
        shell.chmod(0o4755)
        try:
            assert as_bot(root, [str(shell), "-u"], path="one", prefix=prefix)["stdout"].strip() == str(ONE)
        finally:
            shell.unlink()


READS = """import os, sys
for path in sys.argv[2:]:
    try:
        os.listdir(path) if os.path.isdir(path) else open(path, "rb").read(1)
        print("OPEN", path)
    except OSError:
        pass
try:
    os.kill(int(sys.argv[1]), 0)
    print("OPEN signal")
except OSError:
    pass
print(open("own").read().strip(), sorted(int(n) for n in os.listdir("/dev/fd"))[:3], os.stat(".").st_ino)
extra = []
for n in range(3, 256):
    try:
        os.fstat(n)
        extra.append(os.readlink(f"/proc/self/fd/{n}") if sys.platform == "linux" else n)
    except OSError:
        pass
print("held", extra)
"""


def private(root):
    """A bot user reads its own folder, and neither the runner's files nor another bot's."""
    one, two = folder(root, "one", ONE), folder(root, "two", TWO)
    (root / "runner.json").write_text(SECRET)
    (root / "state").mkdir()
    (root / "state/token").write_text(SECRET)
    # The runner's own files stay closed even where nothing above them does.
    outside = Path(tempfile.mkdtemp(prefix="real-os-open-", dir="/tmp"))
    outside.chmod(0o755)
    (outside / "state").mkdir(mode=0o700)
    (outside / "state/token").write_text(SECRET)
    for name, uid in (("mine", ONE), ("theirs", TWO)):
        (outside / name).mkdir(mode=0o700)
        (outside / name / "file").write_text("x")
        for path in (outside / name, outside / name / "file"):
            os.chown(path, uid, uid)
    holder = subprocess.Popen(["/bin/sleep", "300"], env={"HUB_TOKEN": SECRET}, cwd=root)
    try:
        closed = [root / "runner.json", root / "state", root / "state/token", two, two / "own", "../runner.json", "../two/own",
                  outside / "state", outside / "state/token", outside / "theirs", outside / "theirs/file"]
        if LINUX:
            closed += [f"/proc/{holder.pid}/{name}" for name in ("environ", "cwd/runner.json", "root/etc", "mem", "fd")]
        row = as_bot(root, python(READS, holder.pid, *closed), path="one")
        lines = row["stdout"].splitlines()
        assert row["code"] == 0 and lines[0].startswith("mine ") and lines[0].endswith(f" {one.stat().st_ino}"), row
        assert lines[1] == "held []" and len(lines) == 2, row
        again = as_bot(root, python(READS, holder.pid, outside / "mine/file"), path="one")
        assert again["stdout"].splitlines()[0] == f"OPEN {outside / 'mine/file'}", "the check itself cannot read anything"
        # It has no write access either, and what it makes is its own.
        wrote = as_bot(root, ["/bin/sh", "-c", f"echo x > made; echo x > ../new; echo x > {outside}/state/new; "
                              f"rm -f {outside}/theirs/file; ln {outside}/theirs/file taken; true"], path="one")
        assert wrote["code"] == 0 and (one / "made").stat().st_uid == ONE
        assert not (root / "new").exists() and not (outside / "state/new").exists()
        assert (outside / "theirs/file").exists() and not (one / "taken").exists()
    finally:
        holder.kill()
        holder.wait()
        shutil.rmtree(outside)


SWAP = """import os, sys, time
os.umask(0)
victim, kind = sys.argv[1:]
end = time.monotonic() + 120
print("ready", flush=True)
while time.monotonic() < end and not os.path.exists("stop"):
    for name in ("folder", "file"):
        try:
            os.rename(name, "aside")
        except OSError:
            continue
        try:
            if kind == "link": os.symlink(victim if name == "folder" else victim + "/file", name)
            else: os.mkfifo(name)
            os.unlink(name)
        except OSError: pass
        os.rename("aside", name)
"""


def handover(root):
    """Ownership moves to the bot user, and never for a second name, a link's target or a swapped entry."""
    victim = root / "victim"
    victim.mkdir(mode=0o700)
    (victim / "file").write_text(SECRET)
    (victim / "file").chmod(0o600)

    def untouched():
        for path, mode in ((victim, 0o700), (victim / "file", 0o600)):
            info = path.lstat()
            assert (info.st_uid, info.st_gid, info.st_mode & 0o7777) == (0, 0, mode), (path, info)

    tree = root / "tree"
    (tree / "folder/deep").mkdir(parents=True)
    (tree / "folder/deep/run").write_text("x")
    (tree / "folder/deep/run").chmod(0o4755)
    (tree / "file").write_text("x")
    (tree / "link").symlink_to(victim)
    os.link(victim / "file", tree / "hard")
    os.mkfifo(tree / "pipe")
    row, = operations(root, dict(op="adopt", path="tree", uid=ONE, gid=ONE, shared=True))
    assert row["changed"] == 5 and row["kept"] == 2 and row["isolated"], row
    for name in (".", "folder", "folder/deep", "folder/deep/run", "file"):
        info = (tree / name).lstat()
        assert (info.st_uid, info.st_gid) == (ONE, ONE) and not info.st_mode & 0o4000, (name, info)
    assert (tree / "link").lstat().st_uid == 0 and (tree / "pipe").lstat().st_uid == 0
    untouched()
    (tree / "hard").unlink()

    # The bot user swaps its entries for links to root's files while they are
    # handed over. It owns the folder, so nothing stops it from trying.
    rounds = 0
    for kind in ("link", "pipe"):
        attacker = subprocess.Popen([PYTHON, "-I", "-c", SWAP, str(victim), kind], user=ONE, group=ONE,
                                    extra_groups=[], cwd=tree, stdout=subprocess.PIPE, text=True)
        assert attacker.stdout.readline() == "ready\n", "the swapping process did not start"
        end = time.monotonic() + 15
        while time.monotonic() < end:
            rows = operations(root, *[dict(op="adopt", path="tree", uid=ONE, gid=ONE, shared=bool(n % 2)) for n in range(200)])
            rounds += len(rows)
            untouched()
        assert attacker.poll() is None, "the swapping process ended early"
        (tree / "stop").touch()
        attacker.wait(30)
        (tree / "stop").unlink()
    untouched()
    return f"{rounds} handovers under attack left root's files alone"


def sweeping(root):
    """Root stops one bot user's leftovers, and a bot user cannot get another's stopped by borrowing a mark."""
    program = Path("/usr/local/bin/real-os-stray")
    shutil.copy(built_stray(), program)
    program.chmod(0o755)
    pids = Path(tempfile.mkdtemp(prefix="real-os-pids-", dir="/tmp"))
    pids.chmod(0o777)
    folder(root, "one", ONE)
    folder(root, "two", TWO)
    mark = uuid.uuid4().hex
    started = {}
    try:
        for name, uid, where, how in (("soft", ONE, "one", "soft"), ("hard", ONE, "one", "hard"), ("borrowed", TWO, "two", "soft")):
            row, = operations(root, dict(op="launch", turn_mark=mark, uid=uid, strict=True, path=where,
                                         args=[str(program), str(pids / name), how, "keep"]))
            assert row["code"] == 0, row
            started[name] = int(eventually(lambda: (pids / name).exists() and (pids / name).read_text().strip(), 20, name))
        assert all(alive(pid) for pid in started.values())
        row, = operations(root, dict(op="sweep_turn", turn_mark=mark, uid=ONE))
        assert row["stopped"] == 2 and row["left"] == 0, row
        assert not alive(started["soft"]) and not alive(started["hard"]) and alive(started["borrowed"])
    finally:
        for pid in started.values():
            if alive(pid):
                os.kill(pid, 9)
        program.unlink()
        shutil.rmtree(pids)


def main():
    hosted()
    assert os.geteuid() == 0, "run this with sudo"
    os.umask(0o077)
    failed = []
    for check in (for_good, private, handover, sweeping):
        with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as name:
            root = Path(name).resolve()
            (root / ".synthetic").touch(mode=0o600)
            try:
                print(f"   ok   {check.__name__:10} {check(root) or check.__doc__}", flush=True)
            except Exception as error:
                failed.append(check.__name__)
                print(f"   FAIL {check.__name__:10} {type(error).__name__}: {str(error)[:2500]}", flush=True)
    if failed:
        raise SystemExit("failed: " + ", ".join(failed))


if __name__ == "__main__":
    main()
