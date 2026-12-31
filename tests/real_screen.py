"""Local screen settings against a private registration and a synthetic PATH."""
import json
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory


def settings(runner, root):
    home = root / "home"
    home.mkdir()
    tools = root / "tools"
    tools.mkdir()
    registration = root / "named.json"
    original = dict(url="http://127.0.0.1:18001", token="local-test-only", runner_id="machine",
                    screen=False, projects_dir=str(root / "projects"), custom={"keep": 1},
                    synthetic={"screen_env": "on", "screen_tools": {"Xvfb": True}})
    registration.write_text(json.dumps(original))

    def ask(*args, env="", success=True):
        reply = subprocess.run([runner, "--config", registration, "screen", *args],
                               cwd=root, env=dict(HOME=str(home), PATH=str(tools), TICO_SCREEN=env),
                               capture_output=True, text=True, timeout=5)
        assert (reply.returncode == 0) == success, (args, reply)
        assert original["token"] not in reply.stdout + reply.stderr
        if success:
            return json.loads(reply.stdout)

    off = dict(screen="off", set_by="runner config")
    assert ask("status") == off
    ask("on", "off", success=False)
    ask("toggle", success=False)
    assert json.loads(registration.read_text()) == original
    assert ask("on", env=" NO ") == dict(screen="off", set_by="TICO_SCREEN",
                                        note="TICO_SCREEN is set and wins over this setting")
    assert json.loads(registration.read_text()) == dict(original, screen=True)
    assert stat.S_IMODE(registration.stat().st_mode) == 0o600
    unavailable = dict(screen="on", set_by="runner config", available=False)
    if sys.platform == "linux":
        missing = dict(unavailable, reason="Missing Xvfb, x11vnc, a window manager",
                       note="Install xvfb x11vnc openbox (install.sh --screen does)")
        assert ask("status") == missing
    else:
        assert ask("status") == dict(unavailable, reason="Linux only for now")
    for name in ["Xvfb", "x11vnc", "matchbox-window-manager"]:
        path = tools / name
        path.write_text("#!/bin/sh\nexit 1\n")
        path.chmod(0o700)
    if sys.platform == "linux":
        assert ask("status") == dict(screen="on", set_by="runner config", available=True,
                                     width=1440, height=900)
    assert ask("off") == off
    assert json.loads(registration.read_text()) == original
    assert ask("status", env=" yES ")["screen"] == "on"
    assert not (root / "runner.json").exists()


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        settings(Path(sys.argv[1]).resolve(), Path(d))
    print("screen settings passed")
