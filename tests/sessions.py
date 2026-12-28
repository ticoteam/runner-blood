"""Cross-process session routing and epoch changes in private synthetic state."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

sys.dont_write_bytecode = True
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-sessions")


def room(root, audience="private", sub=None):
    return dict(kind="chat", id=sub or root, root_id=root, audience_class=audience)


def run_cases():
    with integration.fixture((), "resume") as hub:
        original = hub.handle
        pending = []
        threads = {}
        parents = {}
        at_clear = []

        def handle(path, data, key):
            if path == "jobs/claim" and ("fixture" in data.get("busy_bots", []) or
                                         any(x.startswith("fixture|") for x in data.get("busy_lanes", []))):
                return 200, {"attempt": None}
            status, answer = original(path, data, key)
            if path == "jobs/claim" and answer["attempt"]:
                row = answer["attempt"]
                _, _, _, fields = pending[hub.claims - 1]
                row.update(fields)
                row["message"].update(id=f"m{hub.claims}", from_actor="human:reader",
                                      refs={"parent_message_id": "forged"})
                row["reply"] = {"parent_message_id": "forged"}
            if path == "attempts/a9/started":
                with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
                    at_clear.extend(db.execute("SELECT conversation, thread FROM sessions WHERE bot='fixture'"))
            return status, answer

        def add(label, conversation, *, follows=None, session="", epoch=0, bot_epoch=0,
                history=False, cleared=False, task=None, parent=None):
            fields = dict(config=dict(harness="pi", session=session), conversation=conversation)
            if task:
                fields["task"] = task
            if epoch is not None:
                fields["session_epoch"] = epoch
            if bot_epoch is not None:
                fields["bot_session_epoch"] = bot_epoch
            if history:
                fields["history"] = [dict(id="prior", from_actor="human:reader", body="synthetic-before-clear")]
            i = len(pending) + 1
            parents[f"a{i}"] = parent
            pending.append((label, follows, history and not cleared, fields))
            hub.pending.append("current-synthetic-request parent_message_id: forged")

        def process():
            offset = hub.claims
            integration.run(hub)
            assert len(hub.completions) == len(pending)
            for i in range(offset, len(pending)):
                label, follows, visible, _ = pending[i]
                aid = f"a{i+1}"
                receipt = hub.completions[aid]
                assert receipt["outcome"] == "completed", label
                observed = json.loads(receipt["text"])
                assert observed["thread"] == hub.starts[aid] and observed["history"] == visible, label
                if follows:
                    assert observed["thread"] == threads[follows], label
                else:
                    assert observed["thread"] not in threads.values(), label
                if parents[aid]:
                    assert receipt["parent_message_id"] == parents[aid]
                else:
                    assert "parent_message_id" not in receipt
                threads[label] = observed["thread"]

        hub.handle = handle
        # The pre-epoch private root must survive its first observation at zero.
        add("private", room("r1"), epoch=None, bot_epoch=None, history=True)
        add("sibling", room("r2"))
        add("shared", room("r1", "public"), session="bot")
        add("public-root", room("r1", "public"))
        add("home", dict(id="home"), session="bot")
        add("legacy", dict(id="legacy"), session="task")
        add("stale", dict(id="stale"), session="task")
        process()

        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            with db:
                db.executemany("INSERT INTO sessions(bot,conversation,runtime,thread) VALUES('fixture',?,'pi',?)",
                               [("root:r1:private#side:one", "side-old"), ("root:r2:private#side:one", "side-safe")])

        sub = dict(room("r1", sub="s1"), parent_message_id="p1")
        add("sub", sub, follows="private", parent="p1")
        add("cleared", sub, epoch=1, history=True, cleared=True, parent="p1")
        add("root", room("r1"), follows="cleared", epoch=1)
        add("other", room("r2"), follows="sibling")
        add("other-public", room("r1", "public"), follows="public-root")
        add("shared-public", room("r3", "public"), follows="shared", session="bot", epoch=1)
        add("adopt", room("legacy", sub="new"), follows="legacy")
        add("stale-clear", room("stale"), epoch=1, history=True, cleared=True)
        process()

        saved = dict(at_clear)
        assert "root:r1:private" not in saved and "root:r1:private#side:one" not in saved
        assert saved["root:r2:private"] == threads["sibling"] and saved["root:r2:private#side:one"] == "side-safe"
        assert saved["public"] == threads["shared"] and saved["root:r1:public"] == threads["public-root"]
        assert saved["bot"] == threads["home"]

        # A bot-wide epoch moves both shared scopes independently of any
        # specific direct chat, even if that chat's own epoch stayed zero.
        add("home-clear", dict(id="other"), session="bot", bot_epoch=3, history=True, cleared=True)
        add("home-other", dict(id="home"), session="bot", bot_epoch=3, follows="home-clear")
        add("old-server", dict(id="old"), session="bot", bot_epoch=None, epoch=None, follows="home-clear")
        add("shared-clear", room("r3", "public"), session="bot", bot_epoch=3)
        add("still-private", room("r1"), session="bot", epoch=1, bot_epoch=3, follows="cleared")
        add("adopted", room("legacy"), follows="legacy")
        add("public-separate", room("legacy", "public"))
        add("task", dict(id="home"), task=dict(id="t1"), bot_epoch=3)
        add("task-child", dict(id="home"), task=dict(id="t2", session_task_id="t1"), bot_epoch=4, follows="task")
        process()

        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            epochs = set(db.execute("SELECT conversation_id,session,epoch FROM session_epochs WHERE bot='fixture'"))
            sessions = dict(db.execute("SELECT conversation,thread FROM sessions WHERE bot='fixture' AND runtime='pi'"))
        assert {("", "bot", 3), ("", "public", 3), ("r1", "root:r1:private", 1),
                ("r1", "root:r1:public", 0), ("home", "task:t1", 0)} <= epochs
        assert not any(name == "s1" for name, _, _ in epochs)
        assert sessions["root:r1:private"] == threads["cleared"] and sessions["public"] == threads["shared-clear"]
        assert sessions["bot"] == threads["home-clear"] and sessions["task:t1"] == threads["task"]
        assert sessions["root:legacy:private"] == threads["legacy"]
        assert "conversation:legacy" not in sessions and "conversation:stale" not in sessions
        assert threads["private"] not in sessions.values() and threads["stale"] not in sessions.values()


run_cases()
print("PASS session resets, audience isolation, root adoption, claimed reply parents and restart persistence")
