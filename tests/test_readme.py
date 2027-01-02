"""The demo of the README must run as written and give the report it shows."""

import re
import subprocess
import sys
from pathlib import Path


def test_readme_demo() -> None:
    demo = re.findall(r"```sh\n(.*?)```", Path("README.md").read_text(), re.S)[1]
    demo = demo.replace("python -m", f'"{sys.executable}" -m')
    done = subprocess.run(["bash", "-e", "-c", demo], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    example = Path("docs/example-report.md").read_text()
    answer = [line for line in example.splitlines()[:10] if line.startswith("> ")]
    assert len(answer) == 4 and all(line in done.stdout.splitlines() for line in answer)
