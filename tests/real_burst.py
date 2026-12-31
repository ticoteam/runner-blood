"""A registered Burst runner with a loopback hub, stand-in Pi and a file-only Git remote."""
import json
import subprocess

import full_providers_login as live

REPO = "synthetic/guest"
URL = f"https://github.com/{REPO}.git"


def exercise(case):
    with live.fixture() as hub:
        root, folder, remote = hub.root, hub.root / "work/bot-guest", hub.root / "base.git"
        env = dict(HOME=str(root), PATH="/usr/bin:/bin", LANG="C.UTF-8", GIT_CONFIG_NOSYSTEM="1",
                   GIT_ALLOW_PROTOCOL="file", GIT_AUTHOR_NAME="Example", GIT_COMMITTER_NAME="Example",
                   GIT_AUTHOR_EMAIL="example@example.invalid", GIT_COMMITTER_EMAIL="example@example.invalid")

        def git(*args, cwd=folder):
            return subprocess.run(["/usr/bin/git", *args], env=env, cwd=cwd, text=True, capture_output=True,
                                  timeout=10, check=True).stdout.strip()

        def check(what, repo=REPO):
            request = dict(what=what, main=str(folder), bot="guest", burst_repository=repo)
            reply = subprocess.run([live.RUNNER, "folder"], input=json.dumps(request), env=env, cwd=root,
                                   capture_output=True, text=True, check=True, timeout=20)
            return json.loads(reply.stdout)["ready"]

        seed = root / "seed"
        seed.mkdir()
        git("init", "-q", "-b", "main", cwd=seed)
        (seed / "AGENTS.md").write_text("# Guest\n")
        git("add", "AGENTS.md", cwd=seed)
        git("commit", "-qm", "Prepare", cwd=seed)
        git("clone", "-q", "--bare", seed, remote, cwd=root)
        git("clone", "-q", remote, folder, cwd=root)
        # The hub and the runner see the GitHub slug. Git can reach only a local file.
        git("config", "--local", f"url.{remote.as_uri()}.insteadOf", URL)
        git("remote", "set-url", "origin", URL)
        assert git("remote", "get-url", "origin") == git("remote", "get-url", "--push", "origin") == remote.as_uri()
        before = git("rev-parse", "HEAD", cwd=remote)
        assert not check("burst-start", "synthetic/wrong")
        assert check("burst-prepare")
        original, grants, started, issued = hub.answer, [], [], []

        def answer(path, body, token, key):
            if path.startswith("runners/desired?kind="):
                return 200, dict(features=dict(burst_preparation=True))
            if path == "runners/assignments?burst=true":
                return 200, [dict(bot=name, runner_id="live-1", repository=f"synthetic/{name}",
                                  burst_guest=True, burst_preparation=f"ticket-{name}",
                                  config=dict(runtime="pi", harness="pi")) for name in ("demo", "absent", "guest")]
            if path == "github/token":
                grants.append(body)
                # Refuse the unseen repository. There is no GitHub token or network in this test.
                return 200, dict(configured=False)
            if path == "runner-credential-grants":
                return 200, dict(bots={bot: ["OPENROUTER_API_KEY"] for bot in ("demo", "guest")})
            if path == "runners/heartbeat":
                code, reply = original(path, body, token, key)
                if len(hub.beats) == 1:
                    assert "burst_lease_v1" not in hub.offered
                reply["burst_lease"] = dict(confirmed_at_ms=len(hub.beats), run_seconds=180, draining=False)
                bots = body["readiness"]["bots"]
                assert "burst_preparation" not in bots.get("demo", {}) and "absent" not in bots
                if not issued and bots.get("guest", {}).get("burst_preparation") == "ticket-guest":
                    issued.append(True)
                    assert bots["guest"]["published"]
                    if case == "mismatch":
                        (folder / "unfinished").write_text("changed since the readiness report\n")
                    row = live.attempt("proof", "pi")
                    row.update(bot="guest", burst_repository=REPO)
                    hub.grants[row["token"]] = dict(credentials=[])
                    hub.turns = [row]
                return code, reply
            if path == "attempts/proof/started" and not started:
                started.append(True)
                (folder / "work").write_text("a change\n")
                if case == "delivered":
                    git("add", "work")
                    git("commit", "-qm", "Guest result")
            if path == "attempts/proof/complete":
                # Check the remote at the time Base learns that the turn ended.
                tip = git("rev-parse", "HEAD", cwd=remote)
                if case == "delivered":
                    assert tip == git("rev-parse", "HEAD") and tip != before
                else:
                    assert tip == before
            return original(path, body, token, key)

        hub.answer = answer
        live.runs(hub, lambda: "proof" in hub.completions and hub.offers("burst_lease_v1"), seconds=60)
        assert dict(bot="absent", repository="synthetic/absent", purpose="burst_checkout") in grants, grants
        assert not (root / "work/bot-absent/.git").exists()
        result = hub.completions["proof"]
        assert bool(started) == (case != "mismatch"), (started, result)
        if case == "delivered":
            assert result["outcome"] == "completed" and "burst_checkout" not in result, result
            assert check("burst-recover")
            tip = git("rev-parse", "HEAD")
            git("commit", "--allow-empty", "-qm", "Unknown after a crash")
            assert not check("burst-recover") and not check("burst-start")
            assert git("rev-parse", "HEAD", cwd=remote) == tip, "recovery must never push"
        else:
            assert result["outcome"] == "interrupted" and result["burst_checkout"] == case, result


if __name__ == "__main__":
    live.OFFERED.append("burst_lease_v1")
    for name in ("delivered", "mismatch", "unpublished"):
        exercise(name)
    print("registered Burst preparation, admission, publication and recovery passed")
