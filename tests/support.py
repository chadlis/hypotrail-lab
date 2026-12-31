import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


class Trial:
    def __init__(self, base: Path) -> None:
        self.study = base / "study"
        self.work = base / "work"
        self.remote = base / "remote.git"
        shutil.copytree(Path("studies/example"), self.study)
        self.plan: dict[str, Any] = json.loads((self.study / "plan.json").read_text())
        subprocess.run(["git", "init", "--bare", "-q", self.remote], check=True)

    def save(self) -> None:
        (self.study / "plan.json").write_text(json.dumps(self.plan))

    def command(self, *args: str) -> list[str]:
        return [sys.executable, "-m", "hypotrail", *args,
                "--study", str(self.study), "--work", str(self.work)]

    def cli(self, *args: str, expect: str = "DONE", stdin: str = "") -> dict[str, Any]:
        result = subprocess.run(self.command(*args), capture_output=True, input=stdin, text=True)
        assert result.stdout, result.stderr
        response: dict[str, Any] = json.loads(result.stdout.splitlines()[-1])
        assert response["code"] == expect, (result.stdout, result.stderr)
        success = expect in {"DONE", "SHOWN", "SAVED", "NOTHING_TO_SORT", "FINISHED", "SORT_MORE"}
        assert result.returncode == (0 if success else 4 if expect == "STOPPED" else 3)
        assert response["ok"] is success
        return response

    def freeze(self, expect: str = "DONE") -> dict[str, Any]:
        return self.cli("freeze", "--remote", str(self.remote), "--seen", "nothing",
                        "--seed", "13", expect=expect)
