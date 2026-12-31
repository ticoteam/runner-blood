"""Temporary: the tool retry driver takes a count of turns, which the lane does not give."""
from pathlib import Path
import subprocess
import sys

subprocess.run([sys.executable, str(Path(__file__).with_name("tool_retry.py")), sys.argv[1], "3"], check=True)
