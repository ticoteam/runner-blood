"""Distinguish a preserved merge from a verified WIP after a fixture operator aborts it."""
import json
from pathlib import Path
import subprocess

from departed import open_session
from departed_handoff import BRANCH, KEY, REF, TASK, USER, WIP, copy, destination, drive, snapshot
from integration import fixture
from worktrees import ENV, git, invoke


def commit(folder):
    git(folder, "add", "--all")
    git(folder, *USER, "commit", "--quiet", "-m", "synthetic changes")
    return git(folder, "rev-parse", "HEAD")


def blob(repo, revision):
    return subprocess.run(["/usr/bin/git", "show", revision], cwd=repo, env=ENV,
                          capture_output=True, timeout=15, check=True).stdout


def registration(repo, path, branch):
    rows = git(repo, "worktree", "list", "--porcelain").split("\n\n")
    return [row for row in rows if f"branch {branch}" in row.splitlines()
            and f"worktree {path.resolve()}" in row.splitlines()]


def scenario(case, unresolved):
    with fixture([], "stream-events") as hub:
        root = hub.root
        cfg = root / "runner.json"
        cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), synthetic=dict(departed=dict(handoff=True)))))
        invoke(root, "sync", name="fixture/ops")
        base = root / "repos" / KEY
        bare = destination(root)
        conflicts = ("file", "second") if case in ("untouched", "ours", "theirs") else ("file",)
        for name in conflicts:
            (base / name).write_text(f"base {name}\n")
        commit(base)
        relative = open_session(root, "ops", TASK)
        tree = root / relative
        binary = case in ("invalid", "lossy")
        for name in conflicts:
            (tree / name).write_bytes(b"task \xff\n" if binary else f"task {name}\n".encode())
        (tree / "other").write_bytes(b"other\n")
        tip = commit(tree)
        copy(tree, bare, REF, root / "task.bundle")
        git(bare, "update-ref", REF, tip)
        for name in conflicts:
            (base / name).write_bytes(b"main \xfe\n" if binary else f"main {name}\n".encode())
        (base / "mainonly").write_text("main only\n")
        if case == "bracket":
            for name in ("x[1].txt", "x1.txt"):
                (base / name).write_bytes(b"")
        main = commit(base)
        copy(base, bare, "refs/heads/main", root / "main.bundle")
        git(bare, "update-ref", "refs/heads/main", main)
        git(base, "update-ref", "refs/remotes/origin/main", main)
        merge = subprocess.run(["/usr/bin/git", *USER, "merge", "--no-edit", "origin/main"], cwd=tree,
                               env=ENV, capture_output=True, timeout=15)
        assert merge.returncode == 1 and git(tree, "rev-parse", "MERGE_HEAD") == main
        admin = Path(git(tree, "rev-parse", "--absolute-git-dir"))
        stages = git(tree, "ls-files", "-u").splitlines()
        for name in conflicts:
            assert [line.split()[2] for line in stages if line.endswith("\t" + name)] == ["1", "2", "3"]
            assert b"<<<<<<< " in (tree / name).read_bytes()
        assert len(stages) == 3 * len(conflicts)
        assert git(tree, "show", ":mainonly") == "main only"
        assert git(tree, "show", ":other") == "other"
        edited = b"edited \xff\n" if case == "unrelated-bytes" else b"edited\n"
        file = tree / "file"
        if case in ("untouched", "unrelated-bytes", "ignored"):
            (tree / "other").write_bytes(edited)
            if case == "ignored":
                exclude = base / ".git/info/exclude"
                exclude.parent.mkdir(exist_ok=True)
                exclude.write_text("draft.tmp\n")
                (tree / "draft.tmp").write_bytes(b"local only\n")
                assert git(tree, "check-ignore", "draft.tmp") == "draft.tmp"
        elif case in ("ours", "theirs"):
            git(tree, "checkout", "--" + case, "--", "file")
            git(tree, "add", "file")
            assert git(tree, "show", ":file") == ("task file" if case == "ours" else "main file")
            assert "second" in git(tree, "ls-files", "-u")
        elif case == "crlf":
            original = file.read_bytes()
            file.write_bytes(original.replace(b"\n", b"\r\n"))
            assert file.read_bytes() != original
        elif case == "mode":
            git(tree, "update-index", "--chmod=+x", "mainonly")
            (tree / "mainonly").chmod(0o755)
            assert "mode 100755" in git(tree, "diff", "--cached", "--summary")
        elif case == "bracket":
            (tree / "x[1].txt").write_bytes(b"two")
            git(tree, "--literal-pathspecs", "add", "--", "x[1].txt")
            assert blob(tree, ":x[1].txt") == b"two" and blob(tree, ":x1.txt") == b""
        elif binary:
            raw = file.read_bytes()
            assert b"\xff" in raw and b"\xfe" in raw
            if case == "lossy":
                file.write_bytes(raw.decode(errors="replace").encode())
                assert file.read_bytes() != raw
        else:
            raise AssertionError(case)

        # Observe a real conflict result separately. The runner deliberately
        # does not parse this output or abort any merge on the caller's behalf.
        if case == "untouched":
            probe = subprocess.run(["/usr/bin/git", "merge-tree", "--write-tree", "HEAD", "MERGE_HEAD"],
                                   cwd=tree, env=ENV, capture_output=True, timeout=15)
            if probe.returncode == 1 and probe.stdout:
                oid = probe.stdout.splitlines()[0].strip().decode("ascii")
                assert len(oid) in (40, 64) and all(c in "0123456789abcdefABCDEF" for c in oid)
                assert git(tree, "cat-file", "-t", oid) == "tree"
                assert blob(tree, oid + ":mainonly") == b"main only\n"
                print("OBSERVED Git wrote a conflict tree with status 1", flush=True)
            else:
                assert probe.returncode == 129 and not probe.stdout.strip()
                print("SKIP conflict tree inspection on unsupported Git", flush=True)

        marker = root / "tasks/.checkout-state" / TASK / f"{KEY}.json"
        parked = root / "retired" / TASK / KEY

        def state():
            assert git(tree, "symbolic-ref", "HEAD") == REF and git(tree, "rev-parse", "HEAD") == tip
            assert git(tree, "rev-parse", "MERGE_HEAD") == main
            assert len(registration(base, tree, REF)) == 1
            assert not parked.exists() and not git(bare, "for-each-ref", WIP)
            return (snapshot(tree), (tree / "mainonly").stat().st_mode, marker.read_bytes(),
                    (admin / "index").read_bytes(), (admin / "gitdir").read_bytes(),
                    git(tree, "ls-files", "--stage"), git(base, "worktree", "list", "--porcelain"),
                    git(base, "for-each-ref"), git(bare, "for-each-ref"))

        before = state()
        # Use the same verified session row as the managed handoff driver.
        # A present row without checkout_state is a legacy observation.
        proof = json.loads(marker.read_bytes())
        detail = {key: proof[key] for key in ("expected_head", "checkout_target", "expected_base", "checkout_state")}
        assert detail["checkout_state"] == "ready" and proof["session"]
        listing = dict(id="old", owner="bot:ops", repo="fixture/ops", full_name="fixture/ops", task_id=TASK,
                       branch=BRANCH, path=relative, state="present", task_status="open",
                       detail_json=json.dumps(dict(detail, left_behind="r2")))
        report = drive(hub, listing, "remove")
        assert report["state"] == "present" and report["error"] == unresolved, case
        assert report["dirty_files"] and "backed_up" not in report and state() == before, case
        print("PASS merge retained without WIP", case, flush=True)
        if case not in ("untouched", "unrelated-bytes"):
            return

        # An explicit operator action in this temporary fixture separates
        # recovery from retention. It must leave the unrelated edit in place.
        git(tree, "merge", "--abort")
        assert not (admin / "MERGE_HEAD").exists() and not git(tree, "ls-files", "-u")
        assert (tree / "other").read_bytes() == edited
        assert git(tree, "status", "--porcelain") == "M other"
        index = git(tree, "ls-files", "--stage")
        assert git(tree, "symbolic-ref", "HEAD") == REF and git(tree, "rev-parse", "HEAD") == tip
        assert git(bare, "rev-parse", REF) == tip and git(bare, "rev-parse", "main") == main
        assert not git(bare, "for-each-ref", WIP) and json.loads(marker.read_bytes()) == proof
        clean_merge = snapshot(tree)
        if case == "unrelated-bytes":
            # A real lock owned by this fixture must stop publication. Only
            # its creator may clear it, and only after checking the refusal.
            lock = bare / "refs/heads/main.lock"
            with lock.open("xb") as f:
                f.write(b"fixture owner")
            assert drive(hub, listing, "remove")["state"] == "busy"
            assert lock.read_bytes() == b"fixture owner" and not git(bare, "for-each-ref", WIP)
            assert snapshot(tree) == clean_merge and json.loads(marker.read_bytes()) == proof
            lock.unlink()

        # Publication and parking are separate. A lock detected when
        # revalidating the peer can leave a fully published WIP. Retry the
        # same removal once through another runner, without touching Git.
        report = drive(hub, listing, "remove")
        published = None
        if report.get("state") == "busy":
            assert snapshot(tree) == clean_merge and not parked.exists()
            assert json.loads(marker.read_bytes()) == proof and len(registration(base, tree, REF)) == 1
            assert git(tree, "ls-files", "--stage") == index and git(tree, "rev-parse", "HEAD") == tip
            assert git(bare, "rev-parse", REF) == tip and git(bare, "rev-parse", "main") == main
            published = git(bare, "rev-parse", "--verify", WIP)
            assert git(bare, "rev-list", "--parents", "-1", published) == f"{published} {tip}"
            assert git(bare, "diff", "--name-only", tip, published) == "other"
            assert blob(bare, published + ":other") == edited
            print("OBSERVED handoff busy after verified WIP", case, flush=True)
            report = drive(hub, listing, "remove")
        assert report.get("state") == "removed" and not tree.exists(), dict(
            case=case, state=report.get("state"), error=report.get("error"), retried=published is not None,
            active=tree.exists(), parked=parked.exists(), proof=json.loads(marker.read_bytes())["state"],
            saved=bool(git(bare, "for-each-ref", WIP)), locks=len(list(bare.rglob("*.lock"))))
        assert not registration(base, tree, REF) and len(registration(base, parked, REF)) == 1
        assert git(parked, "ls-files", "--stage") == index and (parked / "other").read_bytes() == edited
        assert git(parked, "symbolic-ref", "HEAD") == REF and git(parked, "rev-parse", "HEAD") == tip
        assert git(bare, "rev-parse", REF) == tip and git(bare, "rev-parse", "main") == main
        saved = git(bare, "rev-parse", WIP)
        if published is not None:
            assert saved == published
        assert git(bare, "rev-list", "--parents", "-1", saved) == f"{saved} {tip}"
        assert git(bare, "diff", "--name-only", tip, saved) == "other"
        assert blob(bare, WIP + ":other") == edited
        for name in conflicts:
            assert blob(bare, WIP + ":" + name) == f"task {name}\n".encode()
        assert "mainonly" not in git(bare, "ls-tree", "--name-only", WIP).splitlines()
        print("PASS recovery only after explicit fixture abort", case, flush=True)


def managed_recovery(unresolved):
    for case in ("untouched", "unrelated-bytes", "ours", "theirs", "crlf", "mode",
                 "bracket", "invalid", "lossy", "ignored"):
        scenario(case, unresolved)
