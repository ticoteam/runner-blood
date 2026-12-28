"""Keep hand edits and unfinished Git merges during a managed cleanup."""

import subprocess
import threading
from pathlib import Path

from integration import fixture, run
from worktrees import ENV, NAME, git, invoke


UNRESOLVED = ("kept: merge in progress with resolved or unrecognised conflicts; "
              "commit or abort it to free this worktree")
RELEASE = "kept: merge in progress; finish or abort it to free this worktree"
IDENTITY = ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid"]
MARKERS = ["CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"]
CASES = ["hand", "partial", "modify-delete", "release", "deletion-copy",
         "addition", "unstaged", "resolved", *MARKERS]


def commit(path, message):
    git(path, "add", "--all")
    git(path, *IDENTITY, "commit", "--quiet", "-m", message)


def prepare(root):
    invoke(root, "sync")
    base = root / "repos/fixture__project"
    for name in ("file", "second", "other", "mainonly"):
        (base / name).write_text(f"base {name}\n")
    commit(base, "common parent")
    links = {case: invoke(root, "add", case) for case in CASES}
    for case, link in links.items():
        tree = root / link["path"]
        if case == "modify-delete":
            (tree / "file").rename(root / "saved-file")
        else:
            (tree / "file").write_text("task edit\n")
        if case in ("partial", "resolved", "modify-delete"):
            (tree / "second").write_text("second task edit\n")
        commit(tree, "task changes")

    for name in ("file", "second", "mainonly"):
        (base / name).write_text(f"upstream {name}\n")
    (base / "copy").write_bytes((base / "other").read_bytes())
    commit(base, "concurrent main changes")
    invoke(root, "sync")
    for case, link in links.items():
        tree = root / link["path"]
        result = subprocess.run(
            ["/usr/bin/git", "-c", "maintenance.auto=false", "-c", "gc.auto=0",
             *IDENTITY, "merge", "--no-edit", "main"],
            cwd=tree, env=ENV, capture_output=True, timeout=15,
        )
        assert result.returncode == 1, case
        assert git(tree, "rev-parse", "--verify", "MERGE_HEAD") == git(base, "rev-parse", "HEAD")
        if case == "modify-delete":
            assert (tree / "file").read_text() == "upstream file\n"
            assert "<<<<<<< " in (tree / "second").read_text()
        else:
            assert "<<<<<<< " in (tree / "file").read_text(), case
        if case == "hand":
            (tree / "file").write_text("manual resolution\n")
        elif case == "partial":
            (tree / "file").write_text("manual staged resolution\n")
            git(tree, "add", "file")
            assert "second" in git(tree, "ls-files", "--unmerged")
        elif case == "resolved":
            for name in ("file", "second"):
                (tree / name).write_text("resolved\n")
            git(tree, "add", "file", "second")
            assert not git(tree, "ls-files", "--unmerged")
        elif case == "addition":
            (tree / "extra").write_text("added by hand\n")
            git(tree, "add", "extra")
        elif case == "deletion-copy":
            assert (tree / "copy").read_bytes() == (tree / "other").read_bytes()
            (tree / "other").rename(root / "saved-other")
            git(tree, "add", "--update", "--", "other")
        elif case == "unstaged":
            assert git(tree, "show", ":mainonly") == "upstream mainonly"
            (tree / "mainonly").write_text("manual post-merge edit\n")
        elif case in MARKERS:
            marker = Path(git(tree, "rev-parse", "--absolute-git-dir")) / case
            if case.startswith("rebase"):
                marker.mkdir()
            else:
                marker.write_text(git(tree, "rev-parse", "HEAD") + "\n")
    return links


def snapshot(root, case, link):
    tree = root / link["path"]
    gitdir = Path(git(tree, "rev-parse", "--absolute-git-dir"))
    assert git(tree, "symbolic-ref", "--short", "HEAD") == link["branch"]
    assert git(tree, "rev-parse", "--verify", "MERGE_HEAD") == git(tree, "rev-parse", "main")
    if case == "partial":
        assert "file" in git(tree, "diff", "--cached", "--name-only").splitlines()
        assert git(tree, "show", ":file") == "manual staged resolution"
    elif case == "addition":
        assert git(tree, "show", ":extra") == "added by hand"
    elif case == "deletion-copy":
        assert "other" not in git(tree, "ls-files").splitlines()
        assert git(tree, "show", ":copy") == "base other"
    elif case == "release":
        assert "<<<<<<< " in (tree / "file").read_text()
    elif case in MARKERS:
        assert (gitdir / case).exists()
    assert not (root / "retired" / case / tree.name).exists()
    return (
        git(tree, "ls-files", "--stage"),
        (root / "tasks/.checkout-state" / case / f"{tree.name}.json").read_bytes(),
        {p.name: p.read_bytes() for p in tree.iterdir()},
        {p.name: p.read_bytes() for p in gitdir.iterdir() if p.is_file()},
    )


def refs(root):
    result = []
    for path in ("repos/fixture__project", "mirrors/fixture__project.git"):
        names = git(root / path, "for-each-ref", "--format=%(refname) %(objectname)",
                    "refs/heads", "refs/tico")
        assert "wip/" not in names
        result.append(names)
    return result


def managed():
    with fixture(["wait"], "stream-events") as hub:
        root = hub.root
        links = prepare(root)
        before = {case: snapshot(root, case, link) for case, link in links.items()}
        heads = refs(root)
        rows = [
            dict(id=case, owner="bot:fixture", repo=NAME, path=link["path"], task_id=case,
                 branch=link["branch"], release=case == "release", prs_finished=True,
                 detail_json=dict(release_requested=case == "release", delete_requested=case != "release"))
            for case, link in links.items()
        ]
        normal = hub.handle
        started, listed, checked = threading.Event(), threading.Event(), threading.Event()

        def stream(path, out):
            for i, signal in enumerate((started, listed), 1):
                if not signal.wait(12):
                    return
                out.write(f'event: runner\nid: {i}\ndata: {{"kind":"worktrees"}}\n\n'.encode())
                out.flush()
            hub.release.wait(15)

        def handle(route, data, key):
            if route == "runners/me/worktrees":
                listed.set()
                return 200, {"worktrees": rows}
            status, response = normal(route, data, key)
            if route == "runners/assignments":
                response[0]["fixture_repository"] = NAME
            elif route == "jobs/claim" and response["attempt"]:
                response["attempt"]["bot"] = "fixture"
            elif route.endswith("/started"):
                started.set()
            elif route.endswith("/inputs") and checked.is_set():
                response["stop"] = True
            elif route == "runners/heartbeat" and started.is_set():
                if not listed.is_set():
                    response["worktree_actions"] = [
                        dict(link_id=case, action="remove", release=case == "release") for case in CASES
                    ]
                elif not checked.is_set():
                    assert not hub.completions
                    reports = {row["link_id"]: row for row in data["worktrees"]}
                    assert reports.keys() == links.keys()
                    for case, report in reports.items():
                        assert report["error"] == (RELEASE if case == "release" else UNRESOLVED), case
                        assert report["state"] == "present" and report["dirty_files"] > 0, case
                        assert report["branch"] == links[case]["branch"] and "backed_up" not in report, case
                    checked.set()
                    response["restart"] = True
            return status, response

        hub.stream = stream
        hub.handle = handle
        run(hub)
        assert checked.is_set() and refs(root) == heads
        for case, link in links.items():
            assert snapshot(root, case, link) == before[case], case
            print("PASS merge_keep", case)


if __name__ == "__main__":
    from merge_recovery import managed_recovery

    managed()
    managed_recovery(UNRESOLVED)
