"""Initial publication from the managed bot repository, distinct from task retirement."""
import json
import sys
import traceback

sys.dont_write_bytecode = True
from departed_handoff import copy, destination, KEY, USER
from integration import fixture, run
from worktrees import git, invoke

REPO = "fixture/ops"


def refs(repo):
    return git(repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads")


def bind(base, branch):
    remote = "refs/remotes/handoff/" + branch
    git(base, "update-ref", remote, "main")
    git(base, "symbolic-ref", "refs/tico/upstreams/" + branch, remote)


def exercise(case, state):
    with fixture(["synthetic"], mode="resume") as hub:
        root = hub.root
        base = root / "repos" / KEY
        invoke(root, "sync", name=REPO)
        peer = destination(root)
        main = git(base, "rev-parse", "HEAD")
        copy(base, peer, "refs/heads/main", root / "initial.bundle")
        git(peer, "update-ref", "refs/heads/main", main)
        if case != "unbound-main":
            bind(base, "main")
        config = (base / ".git/config").read_bytes()
        if case in ("new", "fetched", "denied", "moved", "refused", "advance", "wrong", "owner"):
            git(base, "checkout", "-q", "-b", "local")
            assert git(base, "rev-parse", "HEAD") == main
            if case == "fetched":
                git(base, "update-ref", "refs/remotes/handoff/local", main)
            if case == "advance":
                git(peer, "update-ref", "refs/heads/local", main)
                git(base, *USER, "commit", "--allow-empty", "-qm", "unique")
            if case == "wrong":
                git(base, "symbolic-ref", "refs/tico/upstreams/local", "refs/remotes/handoff/main")
            if case == "refused":
                ahead = git(peer, *USER, "commit-tree", "main^{tree}", "-p", main, "-m", "peer")
                git(peer, "update-ref", "refs/heads/local", ahead)
                git(base, *USER, "commit", "--allow-empty", "-qm", "unpublished")
        elif case == "detached":
            git(base, "checkout", "-q", "--detach", "main")
        elif case == "unborn":
            git(base, "checkout", "-q", "--orphan", "empty")
        elif case == "tracked-ahead":
            git(base, *USER, "commit", "--allow-empty", "-qm", "still local")
        elif case == "unbound-main":
            git(base, *USER, "commit", "--allow-empty", "-qm", "unique")

        def bindings():
            return git(base, "for-each-ref", "--format=%(refname) %(objectname) %(symref)",
                       "refs/remotes/handoff", "refs/tico/upstreams")

        branch = "main" if case == "unbound-main" else "local"
        proposed = git(base, "rev-parse", "HEAD") if state == "published" else None
        previous = bindings()
        (base / "loose.txt").write_text("keep this draft")
        (base / "index.txt").write_text("keep this stage")
        git(base, "add", "index.txt")
        before = refs(peer)
        # Admission creates a separate task worktree from main. Permit
        # exactly that new ref while pinning every pre-existing branch.
        local = dict(row.split() for row in refs(base).splitlines())
        local[f"refs/heads/task/a1/{KEY}"] = local["refs/heads/main"]
        index = git(base, "ls-files", "--stage")
        head = (base / ".git/HEAD").read_bytes()
        settings = root / "runner.json"
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()),
            synthetic=dict(history_repository=REPO, observe_bridge=True))))
        original = hub.handle
        grants, starts = [], []

        def handle(path, data, key):
            if path == "attempts/a1/start-place":
                if data.get("waiting"):
                    return 200, {}
                assert data == {} and not starts and refs(peer) == before
                grants.append(True)
                if case == "owner":
                    (peer.parent / (peer.name + ".owner")).write_text("replaced")
                if case == "moved":
                    new = git(base, *USER, "commit-tree", "main^{tree}", "-p", main, "-m", "external")
                    git(base, "update-ref", "refs/heads/local", new, main)
                    local["refs/heads/local"] = new
                return 200, dict(stop=case == "denied", reserved=case != "denied")
            if path == "attempts/a1/started":
                starts.append(refs(peer))
            status, result = original(path, data, key)
            if path == "runners/assignments":
                result[0]["fixture_repository"] = REPO
            if path == "jobs/claim" and result["attempt"]:
                result["attempt"].update(fixture_repository=REPO, start_reserved=True,
                                         start_reservation_seconds=180)
            return status, result

        hub.handle = handle
        run(hub)
        actual = json.loads((root / "bridge.json").read_text()).get("publication")
        print("observed", case, actual, "requests", len(grants), "starts", len(starts),
              "result", hub.completions.get("a1", {}).get("outcome"), flush=True)
        assert actual == state, (case, actual)
        requested = case in ("new", "fetched", "denied", "moved", "refused", "advance", "owner", "unbound-main")
        assert len(grants) == int(requested), case
        assert hub.completions["a1"]["outcome"] == ("interrupted" if case == "denied" else "completed")
        expected = before
        if state == "published":
            tips = {"main": main, branch: proposed}
            expected = "\n".join(f"refs/heads/{ref} {oid}" for ref, oid in sorted(tips.items()))
            remote = "refs/remotes/handoff/" + branch
            assert git(base, "symbolic-ref", "refs/tico/upstreams/" + branch) == remote
            assert git(base, "rev-parse", remote) == proposed
            assert git(peer, "cat-file", "-t", proposed) == "commit"
        else:
            assert bindings() == previous
        assert starts == ([] if case == "denied" else [expected]), case
        assert refs(peer) == expected
        assert dict(row.split() for row in refs(base).splitlines()) == local
        assert git(base, "ls-files", "--stage") == index
        assert (base / "loose.txt").read_text() == "keep this draft"
        assert (base / "index.txt").read_text() == "keep this stage"
        assert (base / ".git/HEAD").read_bytes() == head and (base / ".git/config").read_bytes() == config
        print("PASS initial history", case, state, flush=True)


if __name__ == "__main__":
    failures = []
    for label, expected_state in (("tracked", "current"), ("new", "published"), ("detached", "skipped"),
                                  ("unborn", "skipped"), ("fetched", "published"), ("tracked-ahead", "current"),
                                  ("denied", "pending"), ("moved", "failed"), ("refused", "failed"),
                                  ("advance", "published"), ("unbound-main", "published"),
                                  ("wrong", "failed"), ("owner", "failed")):
        try:
            exercise(label, expected_state)
        except Exception as error:
            lines = [frame.lineno for frame in traceback.extract_tb(error.__traceback__)
                     if frame.filename == __file__]
            failures.append((label, type(error).__name__, lines))
            print("FAIL initial history", failures[-1], flush=True)
    assert not failures, failures
