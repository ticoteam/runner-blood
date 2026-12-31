"""Package ONLY the disposable Tico Cloud image test. All inputs are local."""

from pathlib import Path
import re
import shutil
import subprocess

REV = "975f3542995bfadd5a729e461fe0a5568e2b037e"
BASE = "ghcr.io/ticoteam/tico-runner:v0.6.618"
ENTRY = "/usr/local/bin/tico-runner-entrypoint"
BIN = "/usr/local/bin/tico-runner"
HOME = "/home/runner"
CAPS = ("CHOWN", "DAC_OVERRIDE", "KILL", "SETGID", "SETUID")
PATH = "/opt/tico/.venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/home/runner/tools/bin"


def source(tico, name):
    return subprocess.check_output(["git", "-C", tico, "show", f"{REV}:{name}"],
                                   env={"PATH": "/usr/bin:/bin", "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""})


def check_layout(tico):
    compose = source(tico, "docker/runner.compose.yaml").decode()
    assert 'user: "0"' in compose and "cap_drop: [ALL]" in compose
    assert "cap_add: [" + ", ".join(CAPS) + "]" in compose
    assert 'security_opt: ["no-new-privileges:true"]' in compose
    spec = source(tico, "Dockerfile").decode()
    assert f"TICO_RUNNER_BIN={BIN}" in spec and 'ENTRYPOINT ["tico-runner-entrypoint"]' in spec
    assert f"PATH={PATH}" in spec and f"VOLUME {HOME}" in spec


def minimal_image(docker, temp, tico, runner, tag):
    """Use the exact entrypoint with the VM's runtime, without pulling a base.

    Only OS executables, their shared libraries and Python's standard library
    enter the image. No host accounts, configuration, caches or home folders.
    The full-image test separately checks compatibility with Tico's own base.
    """
    context = temp / "minimal"
    fs = context / "fs"
    home = context / "volume" / HOME[1:]
    (home / "workspace/secrets").mkdir(parents=True)
    for folder in (home, home / "workspace", home / "workspace/secrets"):
        folder.chmod(0o700)
    for folder in ("usr/local/bin", "etc/profile.d", "opt/tico/clients", "tmp", "run"):
        (fs / folder).mkdir(parents=True)
    (fs / "tmp").chmod(0o1777)
    for name in ("bin", "sbin", "lib", "lib64"):
        (fs / "usr" / name).mkdir(exist_ok=True)
        (fs / name).symlink_to(f"usr/{name}")
    users = [("ticorun", 10002), ("bot", 10003)] + [(f"tico-turn-{n:03}", 10100 + n) for n in range(64)]
    (fs / "etc/passwd").write_text("root:x:0:0:root:/root:/bin/bash\n" + "".join(
        f"{name}:x:{uid}:10002::{HOME}:" + ("/bin/bash" if uid < 10100 else "/usr/sbin/nologin") + "\n"
        for name, uid in users))
    (fs / "etc/group").write_text("root:x:0:\nticorun:x:10002:\n")
    (fs / ENTRY[1:]).write_bytes(source(tico, "docker/runner-entrypoint.sh"))
    (fs / ENTRY[1:]).chmod(0o755)
    for origin, place in (("gitconfig", "gitconfig"), ("profile-turn.sh", "profile.d/tico-turn.sh")):
        (fs / "etc" / place).write_bytes(source(tico, "docker/" + origin))
    for name in ("__init__.py", "tico.py", "keepalive.py"):
        (fs / "opt/tico/clients" / name).write_bytes(source(tico, "clients/" + name))

    def put(file, dest):
        target = fs / str(dest).lstrip("/")
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(file, target)

    def linked(file):
        report = subprocess.check_output(["/usr/bin/ldd", file], text=True, env={"PATH": "/usr/bin:/bin"})
        assert "not found" not in report, report
        for lib in re.findall(r"(?m)(?:^\s*|=> )(/[^ \n]+) \(", report):
            if not lib.startswith(("/lib/", "/lib64/", "/usr/lib/", "/usr/lib64/")):
                raise ValueError(f"unexpected system library path {lib}")
            put(lib, lib)

    put(runner, BIN)
    (fs / BIN[1:]).chmod(0o755)
    linked(runner)
    for name in ("bash sh env awk id setpriv mkdir find chown chmod uname mktemp jq curl git pgrep ps "
                 "cat sed grep head tail date sleep rm mv cp touch ls readlink stat true").split():
        program = Path("/usr/bin") / name
        put(program, program)
        linked(program)
    python = Path("/usr/bin/python3").resolve()
    put(python, python)
    linked(python)
    for name in ("python3", "python"):
        (fs / "usr/bin" / name).symlink_to(python.name)
    stdlib = Path("/usr/lib") / python.name
    for path in stdlib.rglob("*"):
        if path.is_symlink() or not path.is_file() or path.suffix not in (".so", ".py"):
            continue
        if {"site-packages", "dist-packages", "__pycache__"}.intersection(path.parts):
            continue
        put(path, path)
        if path.suffix == ".so":
            linked(path)
    # No build steps, remote syntax frontend or upstream image reference.
    (context / "Dockerfile").write_text(f"""FROM scratch
COPY fs/ /
COPY --chown=10002:10002 volume/ /
WORKDIR /opt/tico
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TICO_VERSION=dev TICO_RELEASE=dev GIT_TERMINAL_PROMPT=0 DISABLE_AUTOUPDATER=1 HOME={HOME} TICO_TOOLS_DIR={HOME}/tools TICO_RUNNER_BIN={BIN} PATH={PATH}
USER 10002:10002
VOLUME {HOME}
HEALTHCHECK CMD pgrep -f '(python -m runner_support|tico-runner) .* run$' >/dev/null
ENTRYPOINT ["tico-runner-entrypoint"]
CMD ["run"]
""")
    docker("build", "--pull=false", "--network=none", "--tag", tag, context)


def full_image(docker, temp, tico, runner, tag):
    """Derive from an already present Tico image, never contact a registry."""
    digest = docker("image", "inspect", "--format={{.Id}}", BASE)
    print("Tico base already on VM:", BASE, digest, flush=True)
    # A stopped, never started container preserves the image's runtime settings.
    container = docker("create", "--pull=never", "--network=none", digest)
    try:
        original = temp / "entrypoint"
        docker("cp", f"{container}:{ENTRY}", original)
        assert original.read_bytes() == source(tico, "docker/runner-entrypoint.sh"), "base entrypoint differs"
        executable = temp / "tico-runner"
        shutil.copy(runner, executable)
        executable.chmod(0o755)
        docker("cp", executable, f"{container}:{BIN}")
        docker("commit", container, tag)
    finally:
        docker("rm", "-v", container)
