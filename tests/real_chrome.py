#!/usr/bin/python3 -B
"""`live browser` with the Chrome that is installed here, against real web sites.

Usage: real_chrome.py RUNNER FIXTURE [CASE...]. FIXTURE is what `real_fixture.py
prepare` wrote; this machine already trusts its authority and knows its names.
Every case runs even when an earlier one failed, so one run tells everything."""
import base64
import hashlib
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
import traceback

sys.dont_write_bytecode = True
from live_program import Live, eventually, gone
from real_fixture import LOGIN, LOOKALIKE, OTHER, SITE, SUFFIX, Web, server_tls

RUNNER, FIXTURE = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
MAC = sys.platform == "darwin"
# The hub gives a command about 30 s. One that takes longer costs the whole session.
IN_TIME = 25
USER, SECRET = "person@tico-fixture.test", "S3cret-fixture-word"
CASES = []


def case(run):
    CASES.append(run)
    return run


def chromes(root):
    """Every process that names this profile root, the browser's helpers included."""
    listed = subprocess.run(["ps", "-A", "-ww", "-o", "pid=,ppid=,command="], capture_output=True, text=True, check=True).stdout
    rows = [line.split(None, 2) for line in listed.splitlines() if str(root) in line]
    return [(int(pid), int(parent), command) for pid, parent, command in rows
            if int(pid) != os.getpid() and "live browser" not in command]


class Bench:
    """One runner process with its own profile root, and the sites it may visit."""

    def __init__(self, root, web, tls):
        self.root, self.web, self.tls = root, web, tls
        self.browsers = root / "browsers"
        self.live = None
        self.start()

    def start(self):
        extra = {k: os.environ[k] for k in ("TICO_BROWSER_PATH", "DISPLAY") if k in os.environ}
        self.live = Live(RUNNER, "browser", self.root, command=["live"], TICO_SYNTHETIC="0", **{**extra, "HOME": os.environ["HOME"]})
        return self.live

    def launch(self, profile="one", **more):
        return self.live.good("launch", root=str(self.browsers), profile=profile, headless=True, limit=45, **more)

    def do(self, op, profile="one", **fields):
        began = time.monotonic()
        answer = self.live.good(op, profile=profile, limit=IN_TIME, **fields)
        self.took = time.monotonic() - began
        return answer

    def refuse(self, code, op, profile="one", **fields):
        return self.live.bad(code, op, profile=profile, limit=IN_TIME, **fields)

    def open(self, path, host=SITE, web=None, **more):
        return self.do("open", url=(web or self.tls).at(path, host), **more)

    def ref(self, wanted, profile="one"):
        """The reference of the first element whose line holds these words."""
        text = self.do("read", profile=profile)["text"]
        found = [line for line in text.splitlines() if line.startswith("[e") and wanted in line]
        assert found, (wanted, text)
        return re.match(r"\[(e\d+)\]", found[0])[1]

    def click(self, wanted):
        return self.do("click", element=self.ref(wanted))

    def renderer(self, browser):
        """The process that draws the page of a freshly opened browser's only tab."""
        found = [pid for pid, _, command in chromes(self.browsers) if "--type=renderer" in command]
        assert found, "no renderer runs"
        return found

    def end(self):
        output = self.live.finish()
        assert SECRET.encode() not in output, "a login value was printed"
        assert eventually(lambda: not chromes(self.browsers), 10), chromes(self.browsers)


@case
def pipe_and_port(b):
    """Both transports start, name a version, and leave no process behind."""
    for transport in ("pipe", "port"):
        started = b.launch(transport, transport=transport)
        assert re.fullmatch(r"\d+(\.\d+){3}", started["version"]), started
        assert b.do("open", transport, url=b.tls.at("/"))["title"] == "Home of the fixture"
        commands = [command for _, _, command in chromes(b.browsers / transport)]
        # Chrome itself decides what else to start. What we chose is that its sandbox stays on.
        assert not any("--no-sandbox" in command for command in commands), commands
        b.do("close", transport)
        assert eventually(lambda: not chromes(b.browsers / transport), 5), chromes(b.browsers / transport)
    assert (b.browsers / "pipe").stat().st_mode & 0o777 == 0o700


@case
def reading(b):
    """Text, references and other alphabets come back; plain HTTP opens as well."""
    b.launch()
    for web in (b.tls, b.web):
        shown = b.open("/", web=web)
        assert shown["url"] == web.at("/") and shown["title"] == "Home of the fixture"
        text = b.do("read")["text"]
        assert "# Fixture home" in text and "Plain words, \u00e9t\u00e9 \u6771\u4eac." in text and 'link "Second page"' in text, text
    assert 'button "Pressed"' not in text
    b.click("Press me")
    assert 'button "Pressed"' in b.do("read")["text"]
    b.refuse("bad_request", "point", x=-1, y=5)
    b.do("point", x=2, y=2)
    b.refuse("navigation_failed", "open", url=b.tls.at("/", "nowhere.tico-fixture.test"))
    b.refuse("bad_request", "open", url="file:///etc/hosts")
    b.refuse("bad_request", "open", url="chrome://version")


@case
def moving(b):
    """A click answers with the page it led to, back returns, and old references die."""
    b.launch()
    b.open("/")
    old = b.ref("Press me")
    shown = b.click("Second page")
    assert shown["title"] == "Second" and shown["url"] == b.tls.at("/second"), shown
    b.refuse("stale_ref", "click", element=old)
    assert b.do("back")["title"] == "Home of the fixture"
    b.open("/delayed")
    shown = b.click("Slow link")
    assert shown["title"] == "Slow", ("the answer is about the page before the click", shown)
    b.do("back")
    shown = b.click("Later")
    assert shown["title"] == "Second", ("the answer is about the page before the click", shown)


@case
def typing(b):
    """Typing replaces what a field held, keys reach the page, and a form is sent."""
    b.launch()
    b.open("/form")
    b.do("type", element=b.ref('"Name"'), text="Ann \u00e9 \U0001f600")
    assert 'textbox "Name" = "Ann \u00e9 \U0001f600"' in b.do("read")["text"]
    b.do("type", element=b.ref('"Name"'), text="")
    assert re.search(r'textbox "Name"$', b.do("read")["text"], re.M), b.do("read")["text"]
    b.do("type", element=b.ref('"Name"'), text="Bea")
    for key in ("Tab", "Shift+Tab", "ArrowLeft", "Escape", "Home", "Delete"):
        b.do("key", key=key)
    text = b.do("read")["text"]
    assert "Tab Shift" not in text and "Tab Tab+shift ArrowLeft Escape Home Delete" in text, text
    # Shift+Tab selects the whole field, ArrowLeft goes before it and Delete takes one letter.
    assert 'textbox "Name" = "ea"' in text, text
    b.do("type", element=b.ref('"Words"'), text="first line")
    b.do("key", key="Enter")
    b.do("type", text="second line")
    b.click("Agree")
    text = b.do("read")["text"]
    assert "(checked)" in text and "first line" in text and "second line" in text, text
    assert b.click('button "Send"')["title"] == "Sent"
    sent = [row for row in b.tls.seen if row[0] == "POST"][-1]
    assert sent[1] == "/sent" and "name=ea" in sent[2] and "first+line%0D%0Asecond+line" in sent[2] and "yes=on" in sent[2], sent
    b.open("/form")
    b.do("type", element=b.ref('"Name"'), text="Cal")
    assert b.do("key", key="Enter")["title"] == "Sent", "Enter sends the form, and the answer is about what came of it"


@case
def scrolling(b):
    b.launch()
    b.open("/tall")
    b.do("scroll", amount=900)
    assert eventually(lambda: b.do("state")["title"] == "Tall 900"), b.do("state")
    b.do("scroll", amount=-400)
    assert eventually(lambda: b.do("state")["title"] == "Tall 500"), b.do("state")


@case
def tabs(b):
    b.launch()
    b.open("/")
    first = b.do("state")["tab"]
    second = b.do("tab_open")["tab"]
    b.open("/second")
    listed = {row["tab"]: row for row in b.do("tabs")["tabs"]}
    assert listed[first]["title"] == "Home of the fixture" and listed[second]["title"] == "Second" and listed[second]["current"]
    assert b.do("tab_focus", tab=first)["title"] == "Home of the fixture"
    assert "# Fixture home" in b.do("read")["text"]
    b.do("tab_close", tab=second)
    assert [row["tab"] for row in b.do("tabs")["tabs"]] == [first]
    b.do("tab_close", tab=first)
    assert len(b.do("tabs")["tabs"]) == 1
    b.open("/")
    b.refuse("no_tab", "tab_focus", tab=second)


@case
def popups(b):
    """A page opened by a click is the one shown next. When it closes itself, work goes on in another."""
    b.launch()
    b.open("/popup")
    shown = b.click("Open one")
    assert shown["title"] == "Second", ("the opened page is not the one shown", shown)
    opened = shown["tab"]
    b.do("tab_close", tab=opened)
    assert b.do("state")["title"] == "Opener"
    # Gone after the click, before the button is let go, and before the key is.
    for finish in [lambda: b.click("Finish")] * 5 + [lambda: b.click("Leave"), lambda: b.do("key", key="Enter")]:
        shown = b.click("Open and close")
        assert shown["title"] == "Closing", shown
        assert finish()["title"] == "Opener"
        assert b.do("state")["title"] == "Opener"
    assert 'button "Open one"' in b.do("read")["text"]


@case
def frames(b):
    """A page with frames of its own and of another site stays readable and usable."""
    b.launch()
    assert b.open("/frames")["title"] == "Frames"
    text = b.do("read")["text"]
    assert "# Outer" in text and 'frame "far"' in text, text
    b.click('frame "far"')
    assert b.do("state")["url"] == b.tls.at("/frames")


@case
def downloads(b):
    """A download does not break the page, stays inside the profile, and is found by name."""
    home = Path(os.environ["HOME"]) / "Downloads"
    before = set(home.glob("*")) if home.exists() else set()
    b.launch()
    b.refuse("no_download", "download")
    b.open("/downloads")
    for wanted, start in ((300000, lambda: b.click("Get the file")),
                          (2000, lambda: b.live("open", profile="one", url=b.tls.at("/file?n=2000"), limit=IN_TIME))):
        start()
        assert "# Files" in b.do("read")["text"], "a download leads away from the page"
        got = b.do("download")
        assert got["name"] == "report.bin" and got["size"] == wanted, got
        path = (b.browsers / "one" / got["path"]).resolve()
        assert b.browsers / "one" in path.parents and path.read_bytes() == b"d" * wanted, path
    after = set(home.glob("*")) if home.exists() else set()
    assert after == before, ("a page put files into the person's own folder", [p.name for p in after - before])
    b.do("close")
    b.launch()
    b.refuse("no_download", "download")
    assert not list((b.browsers / "one/downloads").glob("*")), "files of an earlier session are left"


@case
def uploads(b):
    """A page gets the bytes the command carried, under a plain name, and nothing outlives the session."""
    b.launch()
    b.open("/upload")
    data = bytes(range(256)) * 9000
    encoded = base64.b64encode(data).decode()
    for at in range(0, len(encoded), 1000000):
        b.do("hold", first=at == 0, data=encoded[at:at + 1000000])
        assert b.took < 4, ("a piece of a file waited for its rest", b.took)
    b.refuse("no_field", "upload", element=b.ref("Plain"), name="plain.bin")
    b.refuse("upload_failed", "upload", element=b.ref("Your file"), name="../plain.bin")
    # The refused one gave its bytes up.
    for at in range(0, len(encoded), 1000000):
        b.do("hold", first=at == 0, data=encoded[at:at + 1000000])
    b.do("upload", element=b.ref("Your file"), name="r\u00e9port 1.bin")
    wanted = f"got r\u00e9port 1.bin {len(data)} {hashlib.sha256(data).hexdigest()}"
    assert eventually(lambda: wanted in b.do("read")["text"], 10), b.do("read")["text"]
    assert len(list((b.browsers / "one/uploads").rglob("*.bin"))) == 1
    b.do("close")
    assert not (b.browsers / "one/uploads").exists(), "an uploaded file outlived its session"


@case
def dialogs(b):
    """A page's own dialogs are answered, so no command waits for a person."""
    b.launch()
    b.open("/dialogs")
    for button, words in (("Alert", "alert over"), ("Confirm", "confirm false"), ("Prompt", "prompt null")):
        b.click('button "%s"' % button)
        assert b.took < 15, (button, b.took)
        text = b.do("read")["text"]
        assert words in text, (button, text)
    assert b.open("/greeting")["title"] == "Greeting"
    assert "# After the greeting" in b.do("read")["text"]
    b.open("/leaving")
    b.do("type", element=b.ref("Draft"), text="unsaved words")
    assert b.open("/second")["title"] == "Second", "leaving a page must not wait for a person"
    b.open("/leaving")
    b.do("type", element=b.ref("Draft"), text="unsaved words")
    assert b.click('link "Go"')["title"] == "Second"


@case
def slow(b):
    """Pages that take long, that never finish and that never begin."""
    b.launch()
    assert b.open("/slow?s=4")["title"] == "Slow" and b.took >= 4
    assert b.open("/endless")["title"] == "Endless"
    assert "# Readable already" in b.do("read")["text"]
    b.click("Try")
    assert b.do("state")["title"] == "Alive"
    began = time.monotonic()
    answer = b.live("open", profile="one", url=b.tls.at("/never"), limit=IN_TIME)
    assert time.monotonic() - began < IN_TIME and answer["ok"] is False, answer
    assert b.open("/")["title"] == "Home of the fixture", "the browser is usable after a page that never came"


@case
def busy_page(b):
    """A script that never returns costs its own command and not the browser."""
    b.launch()
    b.open("/busy")
    b.refuse("page_error", "click", element=b.ref("Hang"))
    assert "# Busy page" in b.do("read")["text"], "the script still holds the page"
    assert b.open("/")["title"] == "Home of the fixture"


@case
def renderer_crash(b):
    """The process that draws the page dies. The browser lives, and the next page opens."""
    b.launch()
    b.open("/")
    for pid in b.renderer("one"):
        os.kill(pid, signal.SIGKILL)
    time.sleep(1)
    began = time.monotonic()
    answer = b.live("read", profile="one", limit=IN_TIME)
    assert answer["ok"] is False and time.monotonic() - began < IN_TIME, answer
    assert b.open("/second")["title"] == "Second"
    assert "# Second page" in b.do("read")["text"]


@case
def killed_in_a_command(b):
    """Chrome is killed while a command waits for it. The command ends at once, and it starts again."""
    for transport in ("pipe", "port"):
        started = b.launch(transport=transport)
        b.open("/")
        b.live.process.stdin.write(b'{"id":"mid","op":"open","profile":"one","url":"%s"}\n' % b.tls.at("/slow?s=20").encode())
        time.sleep(1.5)
        began = time.monotonic()
        os.kill(started["pid"], signal.SIGKILL)
        answer = b.live.next(10)
        assert answer["id"] == "mid" and answer["code"] == "browser_stopped" and time.monotonic() - began < 5, answer
        b.live.bad("not_running", "state", profile="one")
        assert eventually(lambda: not chromes(b.browsers), 10), chromes(b.browsers)


@case
def two_profiles(b):
    """Two browsers at once share nothing."""
    first, second = b.launch("one"), b.launch("two")
    assert first["pid"] != second["pid"]
    b.do("open", "one", url=b.tls.at("/"))
    b.do("open", "two", url=b.tls.at("/second"))
    assert b.do("state", "one")["title"] == "Home of the fixture" and b.do("state", "two")["title"] == "Second"
    b.live.bad("profile_locked", "launch", root=str(b.browsers), profile="one", headless=True)
    os.kill(first["pid"], signal.SIGKILL)
    assert eventually(lambda: b.live("state", profile="one")["ok"] is False)
    assert "# Second page" in b.do("read", "two")["text"]


@case
def unclean_exits(b):
    """A profile opens again after its browser was killed, and after the runner was."""
    for transport in ("pipe", "port"):
        started = b.launch(transport=transport)
        b.open("/")
        os.kill(started["pid"], signal.SIGKILL)
        assert eventually(lambda: b.live("state", profile="one")["ok"] is False)
        b.launch(transport=transport)
        assert b.open("/")["title"] == "Home of the fixture"
        assert [row["url"] for row in b.do("tabs")["tabs"]] == [b.tls.at("/")], "no page of the crashed run comes back"
        b.live.kill()
        b.live.errors.close()
        # Nobody is left to stop this Chrome. It must not keep the profile for ever.
        time.sleep(3)
        left = chromes(b.browsers)
        b.start()
        answer = b.live("launch", root=str(b.browsers), profile="one", headless=True, transport=transport, limit=45)
        if transport == "port" and sys.platform == "darwin":
            # A known gap: macOS ends no child with its parent, and a port, unlike a pipe, does not
            # tell Chrome that nobody is left. The profile must then stay closed to a second Chrome.
            assert left and answer.get("code") == "profile_locked", (answer, len(left))
            for pid, _, _ in left:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            assert eventually(lambda: not chromes(b.browsers))
            b.launch(transport=transport)
        else:
            assert answer["ok"], (transport, answer, "still running: %d" % len(left))
        assert b.open("/")["title"] == "Home of the fixture"
        b.do("close")


@case
def login_right_site(b):
    """A login goes into the fields of its own site and its subdomains, by reference or by focus."""
    b.launch()
    for host in (SITE, LOGIN):
        b.open("/login", host)
        sites = [b.tls.site()]
        b.do("fill", field="username", value=USER, element=b.ref("Email"), sites=sites)
        b.do("fill", field="password", value=SECRET, element=b.ref("Password"), sites=sites)
        text = b.do("read")["text"]
        assert 'textbox "Password" (filled)' in text and 'textbox "Email" (filled)' in text and SECRET not in text and USER not in text, text
        b.open("/login", host)
        b.click("Password")
        b.do("fill", field="password", value=SECRET, sites=sites)
        assert 'textbox "Password" (filled)' in b.do("read")["text"]
    b.open("/shadow-login")
    b.do("fill", field="password", value=SECRET, element=b.ref("Password"), sites=[b.tls.site()])
    assert 'textbox "Password" (filled)' in b.do("read")["text"]
    # Plain HTTP takes a login only when the login itself says so.
    b.open("/login", web=b.web)
    element = b.ref("Password")
    b.refuse("not_on_site", "fill", field="password", value=SECRET, element=element, sites=["%s:%d" % (SITE, b.web.server_port)])
    b.do("fill", field="password", value=SECRET, element=element, sites=[b.web.site()])


def empty(b, name="Password"):
    text = b.do("read")["text"]
    assert re.search(r'textbox "%s"$' % name, text, re.M) and SECRET not in text, text


@case
def login_wrong_site(b):
    """Another site, two look-alikes and a redirect get nothing."""
    b.launch()
    sites = [b.tls.site()]
    for host in (OTHER, LOOKALIKE, SUFFIX):
        b.open("/login", host)
        element = b.ref("Password")
        b.refuse("not_on_site", "fill", field="password", value=SECRET, element=element, sites=sites)
        b.do("click", element=element)
        b.refuse("not_on_site", "fill", field="password", value=SECRET, sites=sites)
        empty(b)
    # Opened on the right site, and led away by the server.
    shown = b.open("/elsewhere?to=" + LOOKALIKE)
    assert shown["url"] == b.tls.at("/login", LOOKALIKE), shown
    b.refuse("not_on_site", "fill", field="password", value=SECRET, element=b.ref("Password"), sites=sites)
    empty(b)
    b.refuse("not_on_site", "open", url=b.tls.at("/elsewhere?to=" + OTHER), sites=sites)
    # Another port is another site as well.
    b.open("/login")
    b.refuse("not_on_site", "fill", field="password", value=SECRET, element=b.ref("Password"), sites=[SITE])
    b.refuse("not_a_password_field", "fill", field="password", value=SECRET, element=b.ref("Email"), sites=sites)
    empty(b, "Email")


@case
def login_while_the_page_moves(b):
    """The page changes at the moment a login arrives. Wherever it lands, it is not another site."""
    b.launch()
    sites = [b.tls.site()]
    b.open("/thief")
    answer = b.live("fill", profile="one", field="password", value=SECRET, element=b.ref("Password"), sites=sites, limit=IN_TIME)
    assert answer["ok"] is False, answer
    empty(b)
    empty(b, "Note")
    for ms in range(0, 400, 40):
        b.do("open", url=b.tls.at("/wanders?ms=%d&to=%s" % (400 + ms, OTHER)))
        for _ in range(12):
            b.live("fill", profile="one", field="password", value=SECRET, sites=sites, limit=IN_TIME)
            b.live("fill", profile="one", field="password", value=SECRET, element="e2", sites=sites, limit=IN_TIME)
        assert eventually(lambda: b.do("state")["url"] == b.tls.at("/login", OTHER)), b.do("state")
        empty(b)


@case
def login_in_frames(b):
    """A frame takes a login only when it is the login's own site, and when a person could see it."""
    b.launch()
    sites = [b.tls.site()]

    def enter(kind, style=""):
        b.open("/framed-login?from=%s&style=%s" % (kind, style))
        b.click('button "Enter"')
        # The first field of the frame, then the password field.
        b.do("key", key="Tab")
        b.do("key", key="Tab")

    for kind in ("own", "login"):
        enter(kind)
        b.do("fill", field="password", value=SECRET, sites=sites)
    enter("other")
    b.refuse("not_on_site", "fill", field="password", value=SECRET, sites=sites)
    # The same frame, for a login that belongs to both sites.
    b.do("fill", field="password", value=SECRET, sites=sites + [b.tls.site(OTHER)])
    for style in ("opacity:0", "visibility:hidden", "width:0;height:0;border:0", "position:absolute;left:-9000px", "transform:scale(0)"):
        b.open("/framed-login?from=login&style=" + style.replace(":", "%3A").replace(";", "%3B"))
        b.click('button "Enter"')
        b.do("key", key="Tab")
        b.do("key", key="Tab")
        answer = b.live("fill", profile="one", field="password", value=SECRET, sites=sites, limit=IN_TIME)
        assert answer["ok"] is False, ("a login went into a frame nobody can see", style, answer)


def picture(b):
    data = base64.b64decode(b.do("screenshot")["image"], validate=True)
    assert data[:3] == b"\xff\xd8\xff" and len(data) > 2000
    return data


@case
def masked_pictures(b):
    """Two logins of one length give one picture, byte for byte, so its pixels say nothing about either."""
    b.launch()
    sites = [b.tls.site()]
    narrow, wide = "i" * 12, "W" * 12

    def shots(path, act, after=lambda: None):
        out = []
        for value in (narrow, wide):
            b.open(path)
            act(value)
            after()
            out.append(picture(b))
        return out

    def fill(value):
        b.do("fill", field="username", value=value, element=b.ref("Email"), sites=sites)
        b.do("fill", field="password", value=value, element=b.ref("Password"), sites=sites)

    # First that the test can see a difference at all, and that one page gives one picture.
    b.open("/login")
    assert picture(b) == picture(b), "the same page gives two pictures, so nothing below would mean anything"
    one, two = shots("/login", lambda value: b.do("type", element=b.ref("Email"), text=value))
    assert one != two, "typed words are meant to be visible"

    wrong = []
    for name, path, act, after in (
            ("plain form", "/login", fill, lambda: None),
            ("password shown by the page", "/shown-login", fill, lambda: b.click('button "Show"')),
            ("password repeated by the page", "/shown-login", fill, lambda: b.click('button "Repeat"')),
            ("shadow root", "/shadow-login", fill, lambda: None)):
        one, two = shots(path, act, after)
        if one != two:
            wrong.append(name)

    def frame(value):
        b.click('button "Enter"')
        b.do("key", key="Tab")
        b.do("fill", field="username", value=value, sites=sites)
    for kind in ("own", "login"):
        one, two = shots("/framed-login?from=" + kind, frame)
        if one != two:
            wrong.append("frame of " + kind)
    assert not wrong, ("a picture shows a login", wrong)
    # Covering a field is undone, so the page itself still works with it.
    b.open("/shown-login")
    fill(SECRET)
    picture(b)
    b.click('button "Repeat"')
    text = b.do("read")["text"]
    assert SECRET not in text and "[filled]" in text, text


@case
def runner_told_to_stop(b):
    """SIGTERM in the middle of a page ends Chrome and all of its helpers."""
    b.launch("one")
    b.launch("two", transport="port")
    b.do("open", "two", url=b.tls.at("/frames"))
    b.live.process.stdin.write(b'{"id":"mid","op":"open","profile":"one","url":"%s"}\n' % b.tls.at("/slow?s=20").encode())
    time.sleep(1)
    b.live.process.send_signal(signal.SIGTERM)
    assert b.live.process.wait(15) == 0
    assert eventually(lambda: not chromes(b.browsers), 5), chromes(b.browsers)


def main():
    names = sys.argv[3:]
    failed = []
    web, tls = Web(), Web(server_tls(FIXTURE))
    for run in CASES:
        if names and run.__name__ not in names:
            continue
        began = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="real-chrome-", ignore_cleanup_errors=True) as scratch:
            bench = Bench(Path(scratch).resolve(), web, tls)
            try:
                run(bench)
                bench.end()
                print("PASS %s (%.1f s)" % (run.__name__, time.monotonic() - began), flush=True)
            except BaseException as error:
                if isinstance(error, KeyboardInterrupt):
                    raise
                failed.append(run.__name__)
                print("FAIL %s (%.1f s)" % (run.__name__, time.monotonic() - began), flush=True)
                traceback.print_exc(limit=-4, file=sys.stdout)
                sys.stdout.flush()
            finally:
                bench.live.kill()
                for pid, _, _ in chromes(bench.browsers):
                    if not gone(pid):
                        os.kill(pid, signal.SIGKILL)
    web.end()
    tls.end()
    assert not failed, "failed: " + " ".join(failed)


main()
