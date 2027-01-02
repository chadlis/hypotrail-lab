"""The demo of the README must run as written and give the answer it shows."""

import re
import subprocess
import sys
from pathlib import Path


def test_readme_demo() -> None:
    text = Path("README.md").read_text()
    demo = re.findall(r"```sh\n(.*?)```", text, re.S)[1].replace("python -m", f'"{sys.executable}" -m')
    done = subprocess.run(["bash", "-e", "-c", demo], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    report = done.stdout.replace("<br>", "")
    answer = text.split("The report starts with the answer:", 1)[1].split("`plain` is", 1)[0]
    lines = [line[2:] for line in answer.splitlines() if line.startswith("> ")]
    assert len(lines) == 4 and all(line in report for line in lines)
