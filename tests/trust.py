"""Ephemeral loopback TLS identities. Generated keys never leave the private fixture."""
import json
from pathlib import Path
import shutil
import ssl
import subprocess
import tempfile
import sys

from integration import fixture, run, RUNNER


def certificate(root, label, ip):
    cert, key = root / (label + ".pem"), root / (label + ".key")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-nodes", "-days", "1", "-subj", "/CN=synthetic.invalid",
                    "-addext", "subjectAltName=IP:" + ip, "-keyout", key, "-out", cert],
                   env={"HOME": str(root), "PATH": "/usr/bin:/bin"}, cwd=root,
                   check=True, capture_output=True, timeout=10)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    return ctx, cert


def check(ctx, system, bundle, available, accepted):
    with fixture(["loopback"], tls=ctx) as hub:
        fn = hub.root / "runner.json"
        config = json.loads(fn.read_text())
        config["url"] = f"https://127.0.0.1:{hub.server_port}"
        config["synthetic"] = {"system_store": available}
        fn.write_text(json.dumps(config))
        shutil.copyfile(system, hub.root / "fixture-system.pem")
        shutil.copyfile(bundle, hub.root / "fixture-bundle.pem")
        if accepted:
            run(hub)
            assert hub.completions["a1"]["text"] == "loopback" and hub.events["a1"]
        else:
            # A refused TLS handshake ends in the server request thread.
            # It must never dispatch the protected HTTP request.
            requests = []
            hub.handle = lambda *args: (requests.append(True) or (200, {}))
            unexpected = hub.handle_error

            def handshake_error(request, client_address):
                if not isinstance(sys.exc_info()[1], ssl.SSLError):
                    unexpected(request, client_address)

            hub.handle_error = handshake_error
            result = subprocess.run([RUNNER, "status"], **hub.options, timeout=8, capture_output=True)
            assert result.returncode == 1 and not result.stdout and not requests


with tempfile.TemporaryDirectory(prefix="tls-fixture-") as directory:
    root = Path(directory)
    local, trusted = certificate(root, "local", "127.0.0.1")
    other, mismatch = certificate(root, "other", "127.0.0.2")
    check(local, trusted, mismatch, True, True)
    check(local, mismatch, trusted, False, True)
    check(local, mismatch, trusted, True, False)
    check(other, mismatch, trusted, True, False)
print("PASS loopback TLS turn with system and bundled fixtures, chain refusal and host mismatch")
