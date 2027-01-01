import json
import subprocess
from pathlib import Path
from select import select

import pytest

from tests.support import Trial, git


@pytest.mark.parametrize("command", ["run", "label"])
def test_busy_until_killed(tmp_path: Path, command: str) -> None:
    t = Trial(tmp_path)
    t.start()
    if command == "run":
        provider = tmp_path / "pause.py"
        provider.write_text("def reply(call, attempt):\n    print('ready', flush=True)\n    input()\n")
        args = t.command("run", "--provider", f"fake:{provider}")
        other = t.command("run", "--provider", t.provider)
    else:
        t.run()
        t.measure()
        args = t.command("label")
        other = t.command("label", "--show")
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
        try:
            assert process.stdout and select([process.stdout], [], [], 10)[0]
            line = process.stdout.readline().strip()
            if command == "run":
                assert line == "ready"
            else:
                assert line == "Some words about the hidden topic may be missing."
                assert process.stdout.readline().strip().isdigit()
            head = git(t.remote, "rev-parse", "HEAD")
            closed = t.work / "closed"
            before = {p: p.read_bytes() for p in closed.iterdir() if p.is_file()}
            t.cli("next", expect="BUSY")
            result = subprocess.run(other, text=True, capture_output=True, timeout=5)
            assert result.returncode == 3 and json.loads(result.stdout)["code"] == "BUSY"
            assert git(t.remote, "rev-parse", "HEAD") == head
            assert {p: p.read_bytes() for p in closed.iterdir() if p.is_file()} == before
        finally:
            process.kill()
    if command == "run":
        t.run(expect="PENDING")
    else:
        t.cli("label", "--show", expect="SHOWN")
