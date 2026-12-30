"""TEMPORARY. Build the runner without one guard at a time and show which case then fails."""
import pathlib, subprocess, sys
CASES = [
    ("a stop that waits for lost requests", "src/negotiation.blood", "for ask in n.asks { if remembered(ask, at) { return true } }", "for ask in n.asks { if remembered(ask, at) && at == 1 { return true } }"),
]
for name, path, old, new in CASES:
    file = pathlib.Path(path)
    text = file.read_text()
    assert text.count(old) == 1, (name, text.count(old))
    file.write_text(text.replace(old, new))
    print("WITHOUT", name, flush=True)
    out = sys.argv[1] + "/without"
    built = subprocess.run(["blood", "build", "--release", "runner.main", "-o", out])
    if built.returncode == 0:
        done = subprocess.run([sys.executable, "tests/claims_at_once.py", out], capture_output=True, text=True)
        print("\n".join(line[:300] for line in done.stdout.splitlines()), "exit", done.returncode, flush=True)
    file.write_text(text)
