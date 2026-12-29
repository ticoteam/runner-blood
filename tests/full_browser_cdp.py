#!/usr/bin/python3
"""The live browser client against a synthetic DevTools peer. No real browser is
found or started, and every profile is a temporary folder."""
import base64
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
from live_program import Live, eventually, gone

HERE = Path(__file__).resolve().parent
FAKE = str(HERE / "fake-browser-cdp")
SECRET = "fixture-Secret-7d1f"
SITES = ["example.test"]


def notes(root, profile, kind):
    path = root / (profile + ".log")
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [r for r in rows if r["kind"] == kind]


def folder(home, name):
    root = home / name
    root.mkdir(mode=0o700)
    return root


def dead_pid():
    child = subprocess.Popen(["/bin/true"] if os.path.exists("/bin/true") else ["/usr/bin/true"])
    child.wait()
    return child.pid


def check_verbs(live, home, transport):
    root = folder(home, transport)
    p = {"profile": "bot-a"}
    started = live.good("launch", root=str(root), transport=transport, **p)
    assert started["version"] == "140.0.0.0" and started["pid"] > 1
    begin = notes(root, "bot-a", "start")[0]
    assert "TICO_BROWSER_PATH" not in begin["names"] and "TICO_SYNTHETIC" not in begin["names"], begin["names"]
    assert not any("no-sandbox" in a or a == "--remote-debugging-port=9222" for a in begin["args"])
    assert (root / "bot-a").stat().st_mode & 0o777 == 0o700
    assert notes(root, "bot-a", "downloads") and (root / "bot-a" / "downloads").stat().st_mode & 0o777 == 0o700
    live.bad("no_download", "download", **p)
    live.bad("profile_locked", "launch", root=str(root), **p)

    page = live.good("open", url="https://login.example.test/in", sites=SITES, **p)
    assert page["url"] == "https://login.example.test/in"
    seen = live.good("read", **p)
    assert '[e2] button "Go"' in seen["text"] and seen["more"] is False
    live.good("click", element="e2", **p)
    assert [(m["type"], m["x"], m["y"]) for m in notes(root, "bot-a", "mouse")] == [
        ("mouseMoved", 20, 15), ("mousePressed", 20, 15), ("mouseReleased", 20, 15)]
    live.good("click", element="e3", **p)
    assert notes(root, "bot-a", "press"), "an element that is not drawn clicks itself"
    live.bad("stale_ref", "click", element="e9", **p)
    live.bad("stale_ref", "click", element="12", **p)
    words = "h\u00e9llo \U0001f600 \"quoted\" " + "x" * 40000
    live.good("type", element="e3", text=words, **p)
    assert notes(root, "bot-a", "typed")[-1]["text"] == words
    live.bad("no_field", "type", element="e2", text="x", **p)
    live.bad("bad_request", "type", element="e3", text="x" * 50001, **p)
    live.good("key", key="Shift+Tab", **p)
    assert [(k["type"], k["key"], k["modifiers"]) for k in notes(root, "bot-a", "key")] == [("keyDown", "Tab", 8), ("keyUp", "Tab", 8)]
    live.bad("bad_request", "key", key="F13", **p)
    live.good("scroll", amount=-999999, **p)
    assert notes(root, "bot-a", "mouse")[-1]["dy"] == -20000
    # References belong to one document.
    live.good("open", url="https://example.test/name", **p)
    live.good("back", **p)
    assert live.good("state", **p)["url"] == "https://login.example.test/in"

    first = live.good("tabs", **p)["tabs"]
    assert len(first) == 1 and first[0]["current"] is True
    second = live.good("tab_open", **p)
    assert len(live.good("tabs", **p)["tabs"]) == 2
    assert live.good("tab_focus", tab=first[0]["tab"], **p)["url"].endswith("/in")
    live.bad("no_tab", "tab_focus", tab="W", **p)
    assert len(live.good("tab_close", tab=second["tab"], **p)["tabs"]) == 1
    last = live.good("tab_close", tab=first[0]["tab"], **p)["tabs"]
    assert len(last) == 1 and last[0]["tab"] != first[0]["tab"], "a browser keeps one tab"

    live.bad("navigation_failed", "open", url="https://example.test/fail", **p)
    for url in ["file:///etc/passwd", "javascript:alert(1)", "chrome://settings", "https://user@example.test/", ""]:
        live.bad("bad_request", "open", url=url, **p)
    live.bad("not_on_site", "open", url="https://evil.test/", sites=SITES, **p)
    live.bad("not_on_site", "open", url="https://example.test/away", sites=SITES, **p)
    assert live.good("state", **p)["url"] == "about:blank"
    if transport == "port":
        assert notes(root, "bot-a", "pong")[0]["data"] == "ping-1"
    live.good("close", **p)
    assert eventually(lambda: gone(begin["pid"]) and gone(begin["helper"])), "the browser or its helper survived"
    assert notes(root, "bot-a", "closed"), "the browser was not asked to close first"
    live.bad("not_running", "state", **p)


def check_login(live, home):
    root = folder(home, "login")
    p = {"profile": "bot-l"}
    live.good("launch", root=str(root), **p)

    def fill(field="password", value=SECRET, sites=SITES, **more):
        return live("fill", field=field, value=value, sites=sites, **more, **p)

    def refuse(code, url, **more):
        live.good("open", url=url, **p)
        before = len(notes(root, "bot-l", "typed"))
        answer = fill(**more)
        assert answer["ok"] is False and answer["code"] == code, (url, more, answer)
        assert len(notes(root, "bot-l", "typed")) == before, (url, "typed anyway")

    refuse("not_on_site", "https://evil.test/in")
    refuse("not_on_site", "https://example.test.evil.test/in")
    refuse("not_on_site", "https://example.test:8443/in")
    refuse("not_on_site", "http://example.test/in")
    refuse("not_on_site", "http://example.test/in", sites=["https://example.test"])
    refuse("not_on_site", "https://example.test/ads")
    refuse("not_on_site", "https://example.test/opaque")
    refuse("not_on_site", "https://example.test/in", sites=[])
    refuse("not_a_password_field", "https://example.test/name")
    refuse("focus_changed", "https://example.test/moves")
    refuse("no_field", "https://example.test/none")
    refuse("no_field", "https://example.test/in", element="e2")
    refuse("no_field", "https://example.test/in", element="e77")
    refuse("no_value", "https://example.test/in", value="")
    refuse("bad_request", "https://example.test/in", field="card")

    allowed = [("https://example.test/in", {}), ("https://login.example.test/in", {}), ("https://example.test/oop", {}),
               ("https://example.test/name", {"field": "username"}), ("http://shop.test/in", {"sites": ["http://shop.test"]})]
    for url, more in allowed:
        live.good("open", url=url, **p)
        before = len(notes(root, "bot-l", "typed"))
        answer = fill(**more)
        assert answer["ok"] is True, (url, answer)
        typed = notes(root, "bot-l", "typed")
        assert len(typed) == before + 1 and typed[-1]["text"] == SECRET
    # The value went to the frame's own session, not to the page around it.
    assert notes(root, "bot-l", "typed")[2]["session"] == "FO"

    # A picture covers what was filled, even after another tab was shown.
    live.good("open", url="https://example.test/in", **p)
    live.good("read", **p)
    assert fill(element="e1")["ok"]
    filled = live.good("state", **p)["tab"]
    live.good("tab_open", **p)
    live.good("tab_focus", tab=filled, **p)
    live.good("screenshot", **p)
    order = [json.loads(line)["kind"] for line in (root / "bot-l.log").read_text().splitlines()]
    order = [k for k in order if k in ("cover", "picture", "uncover")]
    at = order.index("picture")
    assert order[at - 1] == "cover" and order[at + 1] == "uncover" and "cover" not in order[at:], order
    live.good("open", url="https://example.test/stuck", **p)
    assert fill()["ok"]
    before = len(notes(root, "bot-l", "picture"))
    live.bad("page_error", "screenshot", **p)
    assert len(notes(root, "bot-l", "picture")) == before, "an uncovered field was photographed"
    live.good("open", url="https://example.test/in", **p)
    image = live.good("screenshot", **p)
    assert image["mime"] == "image/jpeg" and base64.b64decode(image["image"]) == b"synthetic picture"
    live.good("close", **p)


def check_locks(live, home):
    root = folder(home, "locks")
    host = socket.gethostname()

    def lock(profile, target):
        path = root / profile
        path.mkdir(mode=0o700)
        os.symlink(target, path / "SingletonLock")
        os.symlink("/nowhere/socket", path / "SingletonSocket")
        return path / "SingletonLock"

    stale = lock("stale", "%s-%d" % (host, dead_pid()))
    live.good("launch", root=str(root), profile="stale")
    assert not stale.is_symlink() and not (root / "stale" / "SingletonSocket").is_symlink()
    live.good("close", profile="stale")
    bystander = subprocess.Popen(["/bin/sleep", "300"])
    try:
        for profile, target in [("used", "%s-%d" % (host, bystander.pid)), ("away", "other-host-%d" % dead_pid()), ("odd", "nonsense")]:
            path = lock(profile, target)
            live.bad("profile_locked", "launch", root=str(root), profile=profile)
            assert os.readlink(path) == target, "a lock that may be live was removed"
        assert bystander.poll() is None, "a process we did not start was signalled"
    finally:
        bystander.kill()
        bystander.wait()
    (root / "file").mkdir(mode=0o700)
    (root / "file" / "SingletonLock").write_text("not a link")
    live.bad("profile_locked", "launch", root=str(root), profile="file")

    (root / "prefs" / "Default").mkdir(parents=True)
    prefs = root / "prefs" / "Default" / "Preferences"
    prefs.write_text(json.dumps({"keep": [1, 2], "profile": {"exit_type": "Crashed", "name": "x"}}))
    live.good("launch", root=str(root), profile="prefs")
    now = json.loads(prefs.read_text())
    assert now == {"keep": [1, 2], "profile": {"exit_type": "Normal", "exited_cleanly": True, "name": "x"}}, now
    live.good("close", profile="prefs")

    os.symlink(root / "stale", root / "linked")
    for profile in ["linked", "../locks", ".hidden", "-flag", ""]:
        live.bad("bad_profile", "launch", root=str(root), profile=profile)
    personal = home / ".config" / "google-chrome"
    personal.mkdir(parents=True)
    live.bad("bad_profile", "launch", root=str(personal), profile="Default")
    assert not (personal / "Default").exists()


def check_ends(live, home):
    root = folder(home, "ends")
    live.good("launch", root=str(root), profile="crash")
    begin = notes(root, "crash", "start")[0]
    at = time.monotonic()
    live.bad("browser_stopped", "open", url="https://example.test/crash", profile="crash")
    assert time.monotonic() - at < 10, "a waiter outlived the browser"
    assert eventually(lambda: gone(begin["helper"])), "a helper outlived a crashed browser"
    live.good("launch", root=str(root), profile="crash")

    broken = folder(home, "broken")
    (broken / "fixture.json").write_text('{"refuse":true}')
    answer = live.bad("launch_failed", "launch", root=str(broken), profile="a")
    assert "refuses to start" in answer["message"]
    wrong = folder(home, "wrong")
    (wrong / "fixture.json").write_text('{"mismatch":true}')
    live.bad("launch_failed", "launch", root=str(wrong), profile="a", transport="port")
    begin = notes(wrong, "a", "start")[0]
    assert eventually(lambda: gone(begin["pid"]) and gone(begin["helper"]))
    live.bad("bad_request", "nonsense", profile="crash")
    assert live.raw(b"this is no json")["ok"] is False
    return notes(root, "crash", "start")[-1]


def main():
    binary = sys.argv[1]
    with tempfile.TemporaryDirectory() as temp:
        home = Path(temp).resolve()
        live = Live(binary, "browser", home, TICO_BROWSER_PATH=FAKE)
        try:
            for transport in ("pipe", "port"):
                check_verbs(live, home, transport)
            check_login(live, home)
            check_locks(live, home)
            left = check_ends(live, home)
            output = live.finish()
        finally:
            live.kill()
        assert eventually(lambda: gone(left["pid"]) and gone(left["helper"])), "a browser outlived the program"
        assert SECRET.encode() not in output, "a login value was repeated"

        # The fixture can start nothing that is not a fixture.
        for name, path in (("shell", "/bin/sh"), ("missing", str(home / "fake-browser-missing"))):
            other = Live(binary, "browser", folder(home, name), TICO_BROWSER_PATH=path)
            try:
                other.bad("no_browser", "launch", root=str(home / name / "root"), profile="a")
                other.finish()
            finally:
                other.kill()
        unset = Live(binary, "browser", folder(home, "unset"))
        try:
            unset.bad("no_browser", "launch", root=str(home / "unset" / "root"), profile="a")
            unset.finish()
        finally:
            unset.kill()
    print("full browser CDP: launch, locks, both transports, page verbs, site login and teardown hold")


if __name__ == "__main__":
    main()
