"""Linux runner against a loopback hub and two synthetic Pi assignments.

    python3 -B tests/real_migration_gate.py RUNNER
"""
import json
import sys
import threading

sys.dont_write_bytecode = True
from full_real_scheduler import Patient, attempt, base, fixture, runner, said, until  # noqa: E402


QUEUE = "runner-credential-migration"


class MigrationHub(Patient):
    def do_GET(self):
        # Patient dispatches POST here too. No migration writes are allowed.
        if self.path == "/api/v2/" + QUEUE:
            assert self.command == "GET" and not int(self.headers.get("Content-Length", 0))
        super().do_GET()


def run():
    with fixture(claim_work=True) as hub:
        hub.RequestHandlerClass = MigrationHub
        folder = hub.root / "work/bot-pending"
        folder.mkdir()
        (folder / "AGENTS.md").write_text("# Pending\n")
        bots = ("demo", "pending")
        assignments = [dict(bot=bot, runner_id="live-1", generation=1, config=dict(runtime="pi", harness="pi"))
                       for bot in bots]
        hub.turns = [dict(attempt(hub, bot, "pi", bot), bot=bot) for bot in bots]
        # Patient waits before taking the hub lock, so an early claim would
        # reach the handler even while the first migration read is held.
        release = hub.held[QUEUE] = threading.Event()
        claimed = threading.Event()
        cleared = threading.Event()
        answers, claims = [], []
        original = hub.answer

        def answer(path, body, token, key):
            if path in ("runners/assignments", "runner-credential-grants", QUEUE):
                assert token == base.RUNNER_TOKEN
                if path == "runners/assignments":
                    return 200, assignments
                if path == "runner-credential-grants":
                    return 200, dict(bots={bot: ["OPENROUTER_API_KEY"] for bot in bots})
                assert not body
                answers.append([] if cleared.is_set() else ["pending"])
                return 200, dict(bots=answers[-1])
            if path == "jobs/claim":
                claims.append((answers[-1] if answers else None, body["busy_bots"]))
                claimed.set()
            return original(path, body, token, key)

        hub.answer = answer

        def health():
            return json.loads(hub.beats[-1])["readiness"]["bots"] if hub.beats else {}

        with runner(hub) as process:
            try:
                until(hub, lambda: QUEUE in hub.waiting, process=process)
                assert not claimed.wait(0.5), "claimed before the migration check returned"
            finally:
                release.set()
            until(hub, lambda: "demo" in hub.completions and health().get("demo", {}).get("ready"), process=process)
            assert hub.completions["demo"]["outcome"] == "completed"
            pending = health()["pending"]
            assert pending["ready"] is False and any("migration pending" in p.lower() for p in pending["problems"]), pending
            assert hub.started == ["demo"] and not said(hub, "prompt", case="pending")
            assert claims and claims[0] == (["pending"], ["pending"]), claims
            assert all(queue == ["pending"] and "pending" in busy for queue, busy in claims), claims

            cleared.set()
            until(hub, lambda: "pending" in hub.completions and health()["pending"]["ready"], seconds=75, process=process)
            assert hub.completions["pending"]["outcome"] == "completed"
            assert not any("migration" in p.lower() for p in health()["pending"]["problems"])
            assert hub.started == ["demo", "pending"] and len(said(hub, "prompt", case="pending")) == 1
            assert any(queue == [] and "pending" not in busy for queue, busy in claims), claims
            assert all("pending" in busy for queue, busy in claims if queue), claims
            process.terminate()
            assert process.wait(30) == 0


if __name__ == "__main__":
    if not sys.platform.startswith("linux"):
        raise SystemExit("This migration check requires Linux")
    run()
    print("Unblocked work ran while migration was pending, then the held bot recovered.")
