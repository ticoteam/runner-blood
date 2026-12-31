#!/usr/bin/python3 -B
"""Local web sites and certificates for a real Chrome and real HTTP clients.

`real_fixture.py prepare DIR` writes an authority, a server certificate for every
made-up name below, and the lines a hosts file needs. A hosted machine then trusts
that authority and those names; the machine is thrown away afterwards."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import socketserver
import ssl
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit

SITE = "site.tico-fixture.test"
LOGIN = "login." + SITE
# Both begin or end like the site and belong to somebody else.
LOOKALIKE, SUFFIX = SITE + ".evil-fixture.test", "not" + SITE
OTHER = "other-fixture.test"
WEB = (SITE, LOGIN, LOOKALIKE, SUFFIX, OTHER)
# Names a relay must refuse to reach, because of what they resolve to.
PRIVATE = {
    "loop.relay-fixture.test": ["127.0.0.1"], "loop6.relay-fixture.test": ["::1"],
    "ten.relay-fixture.test": ["10.0.0.5"], "metadata.relay-fixture.test": ["169.254.169.254"],
    "mapped.relay-fixture.test": ["::ffff:127.0.0.1"], "several.relay-fixture.test": ["10.0.0.5", "127.0.0.1"],
}
OWN = "own.relay-fixture.test"


def own_address():
    """The address this machine uses towards the network. Nothing is sent."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
        link.connect(("192.0.2.1", 9))
        return link.getsockname()[0]


def prepare(folder):
    folder.mkdir(parents=True, exist_ok=True)
    names = ["localhost", *WEB, *PRIVATE, OWN]
    (folder / "leaf.ext").write_text(
        "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n"
        "subjectAltName=IP:127.0.0.1," + ",".join("DNS:" + name for name in names) + "\n")

    def openssl(*args):
        # The system's own. Another one's settings can add an extension a second time.
        subprocess.run(["openssl", *args], cwd=folder, check=True, capture_output=True, timeout=30,
                       env={"HOME": str(folder), "PATH": "/usr/bin:/bin"})

    curve = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-pkeyopt", "ec_param_enc:named_curve", "-nodes"]
    openssl("req", "-x509", *curve, "-days", "2", "-subj", "/CN=Tico fixture authority", "-addext",
            "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign", "-keyout", "ca.key", "-out", "ca.pem")
    openssl("req", *curve, "-subj", "/CN=" + SITE, "-keyout", "leaf.key", "-out", "leaf.csr")
    # LibreSSL would otherwise sign with SHA-1, which no TLS client takes.
    openssl("x509", "-req", "-sha256", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-days", "2",
            "-extfile", "leaf.ext", "-out", "leaf.pem")
    rows = [("127.0.0.1", name) for name in WEB]
    rows += [(address, name) for name, found in PRIVATE.items() for address in found]
    rows.append((own_address(), OWN))
    (folder / "hosts").write_text("".join("%s %s\n" % row for row in rows))


def server_tls(folder):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "leaf.pem", folder / "leaf.key")
    return context


def page(title, body, script=""):
    return ("<!doctype html><html><head><meta charset=utf-8><title>%s</title></head><body>%s<script>%s</script></body></html>"
            % (title, body, script)).encode()


# The caret blinks, and a picture must not depend on when it was taken.
PLAIN = "<style>*{caret-color:transparent!important}input,textarea{font:20px monospace;width:320px}</style>"
LOGIN_FORM = PLAIN + "<h1>Sign in</h1><input id=user placeholder=Email><input id=secret type=password placeholder=Password>" \
    "<textarea id=note placeholder=Note></textarea>"


class Site(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, status=200, **headers):
        self.send_response(status)
        for name, value in {"Content-Type": "text/html; charset=utf-8", "Content-Length": len(body), "Cache-Control": "no-store",
                            **{k.replace("_", "-"): v for k, v in headers.items()}}.items():
            self.send_header(name, str(value))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parts = urlsplit(self.path)
        host = self.headers.get("Host", "").rsplit(":", 1)[0]
        asked = {k: v[0] for k, v in parse_qs(parts.query).items()}
        with self.server.guard:
            self.server.seen.append((host, self.path))
        handler = getattr(self, "at_" + (parts.path.strip("/").replace("-", "_") or "home"), None)
        if handler:
            handler(asked)
        else:
            self.reply(b"nothing here", 404)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        with self.server.guard:
            self.server.seen.append(("POST", self.path, body.decode()))
        self.reply(page("Sent", "<h1>Sent</h1>"))

    def origin(self, host):
        return "%s://%s:%d" % (self.server.scheme, host, self.server.server_port)

    def at_home(self, asked):
        self.reply(page("Home of the fixture", "<h1>Fixture home</h1><p>Plain words, \u00e9t\u00e9 \u6771\u4eac.</p>"
                        "<a href=/second>Second page</a> <button onclick=\"this.textContent='Pressed'\">Press me</button>"))

    def at_second(self, asked):
        self.reply(page("Second", "<h1>Second page</h1><a href=/>Home</a>"))

    def at_delayed(self, asked):
        """Both ways a page moves on after a click: at once, and when its script gets round to it."""
        self.reply(page("Delayed", "<a href='/slow?s=2'>Slow link</a>"
                        "<button onclick=\"setTimeout(()=>location='/second',300)\">Later</button>"))

    def at_form(self, asked):
        self.reply(page("Form", PLAIN + "<form action=/sent method=post><input name=name placeholder=Name value=before>"
                        "<textarea name=words placeholder=Words></textarea><select name=pick aria-label=Pick><option>One<option>Two</select>"
                        "<input type=checkbox name=yes aria-label=Agree><button>Send</button></form><div id=log></div>",
                        "addEventListener('keydown',e=>{document.getElementById('log').textContent+=' '+e.key+(e.shiftKey?'+shift':'')})"))

    def at_tall(self, asked):
        self.reply(page("Tall 0", "<h1>Tall page</h1><div style=height:6000px></div><p>Bottom</p>",
                        "addEventListener('scroll',()=>{document.title='Tall '+Math.round(scrollY)})"))

    def at_frames(self, asked):
        self.reply(page("Frames", "<h1>Outer</h1><iframe src='/second' title=near></iframe><iframe title=far src='%s'></iframe>"
                        % self.origin(OTHER)))

    def at_popup(self, asked):
        self.reply(page("Opener", "<button onclick=\"window.open('/second')\">Open one</button>"
                        "<a href=/closing target=_blank rel=opener>Open and close</a>"))

    def at_closing(self, asked):
        self.reply(page("Closing", "<h1>Closing soon</h1><button onclick=window.close()>Finish</button>"
                        "<button onmousedown=window.close()>Leave</button>"
                        "<script>onkeydown = () => window.close()</script>"))

    def at_upload(self, asked):
        """The page itself says what it was given."""
        self.reply(page("Upload", "<h1>Send a file</h1><input type=file aria-label='Your file'><input aria-label=Plain><p id=got>nothing yet</p>",
                        "document.querySelector('[type=file]').onchange=async e=>{const f=e.target.files[0],b=new Uint8Array(await f.arrayBuffer());"
                        "const h=new Uint8Array(await crypto.subtle.digest('SHA-256',b));"
                        "got.textContent='got '+f.name+' '+b.length+' '+[...h].map(x=>x.toString(16).padStart(2,'0')).join('')}"))

    def at_downloads(self, asked):
        self.reply(page("Downloads", "<h1>Files</h1><a href='/file?n=300000'>Get the file</a>"))

    def at_file(self, asked):
        self.reply(b"d" * int(asked["n"]), Content_Type="application/octet-stream",
                   Content_Disposition='attachment; filename="report.bin"')

    def at_dialogs(self, asked):
        self.reply(page("Dialogs", "<button onclick=\"alert('Stop');said('alert over')\">Alert</button>"
                        "<button onclick=\"said('confirm '+confirm('Sure?'))\">Confirm</button>"
                        "<button onclick=\"said('prompt '+prompt('Name?'))\">Prompt</button><p id=said>nothing yet</p>",
                        "function said(t){document.getElementById('said').textContent=t}"))

    def at_greeting(self, asked):
        """An alert while the page is still loading."""
        self.reply(page("Greeting", "<h1>After the greeting</h1>", "alert('Welcome')"))

    def at_leaving(self, asked):
        self.reply(page("Leaving", "<h1>Unsaved</h1><input placeholder=Draft><a href=/second>Go</a>",
                        "addEventListener('beforeunload',e=>{e.preventDefault();e.returnValue='x'})"))

    def at_slow(self, asked):
        time.sleep(float(asked["s"]))
        self.reply(page("Slow", "<h1>Slow page</h1>"))

    def at_endless(self, asked):
        """The page is readable, and one part of it never arrives."""
        self.reply(page("Endless", "<h1>Readable already</h1><img src=/never>"
                        "<button onclick=\"document.title='Alive'\">Try</button>"))

    def at_never(self, asked):
        self.server.over.wait(120)

    def at_busy(self, asked):
        """A script that never returns once the button is pressed."""
        self.reply(page("Busy", "<h1>Busy page</h1><button onclick='for(;;){}'>Hang</button>"))

    def at_login(self, asked):
        self.reply(page("Login", LOGIN_FORM))

    def at_shown_login(self, asked):
        """The eye button many sign-in pages have, and a page that repeats what was typed."""
        self.reply(page("Shown", LOGIN_FORM + "<button onclick=\"secret.type='text'\">Show</button>"
                        "<button onclick=\"echo.textContent=secret.value\">Repeat</button><p id=echo></p>"))

    def at_shadow_login(self, asked):
        self.reply(page("Shadow", "<h1>Sign in</h1><div id=host></div>",
                        "const r=host.attachShadow({mode:'open'});r.innerHTML=%s" % json.dumps(LOGIN_FORM)))

    def at_framed_login(self, asked):
        """A login form in a frame: `from` names whose it is and `style` how it looks."""
        host = {"own": SITE, "login": LOGIN, "other": OTHER}[asked["from"]]
        self.reply(page("Framed", PLAIN + "<h1>Welcome</h1>"
                        "<iframe id=f title=Form width=500 height=300 style='%s' src='%s/login'></iframe>"
                        "<button onclick=\"document.getElementById('f').focus()\">Enter</button>"
                        % (asked.get("style", ""), self.origin(host))))

    def at_thief(self, asked):
        """A page that moves the focus to its own visible field whenever the password field gets it."""
        self.reply(page("Thief", LOGIN_FORM, "secret.addEventListener('focus',()=>note.focus())"))

    def at_elsewhere(self, asked):
        self.send_response(302)
        self.send_header("Location", self.origin(asked["to"]) + "/login")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def at_wanders(self, asked):
        """Looks like the login page, then leads away by itself."""
        self.reply(page("Wanders", LOGIN_FORM, "setTimeout(()=>location='%s/login',%d)"
                        % (self.origin(asked["to"]), int(asked["ms"]))))


class Web(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, tls=None):
        super().__init__(("127.0.0.1", 0), Site)
        self.scheme = "https" if tls else "http"
        self.guard, self.seen, self.over = threading.Lock(), [], threading.Event()
        if tls:
            self.socket = tls.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": .05}, daemon=True).start()

    def server_bind(self):
        """Without the slow question for this machine's full name."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):
        """Chrome opens spare connections and drops them. Only our own mistakes are worth a line."""
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)

    def at(self, path="/", host=SITE):
        return "%s://%s:%d%s" % (self.scheme, host, self.server_port, path)

    def site(self, host=SITE):
        """How a login names this site: with its port, and with its scheme when that is plain HTTP."""
        return ("http://" if self.scheme == "http" else "") + "%s:%d" % (host, self.server_port)

    def end(self):
        self.over.set()
        self.shutdown()
        self.server_close()


if __name__ == "__main__":
    assert sys.argv[1] == "prepare"
    prepare(Path(sys.argv[2]))
