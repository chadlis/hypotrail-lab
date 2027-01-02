import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()


class Trial:
    def __init__(self, base: Path, *, guided: bool = False, short: bool = False,
                 auto: bool = False, votes: bool = False) -> None:
        self.study = base / "study"
        self.work = base / "work"
        self.remote = base / "remote.git"
        self.provider = "fake:tests/fake.py"
        example = "example-auto" if auto else "example-short" if short else "example"
        if votes:
            example = "example-votes"
        shutil.copytree(Path("studies", example), self.study)
        self.plan: dict[str, Any] = json.loads((self.study / "plan.json").read_text())
        if not guided and not auto and not votes:
            self.plan.update(method="none", preparation=[], by_hand=[])
            for name in ("practice.json", "requirements.json"):
                (self.study / name).unlink()
            self.save()
        subprocess.run(["git", "init", "--bare", "-q", self.remote], check=True)

    def small(self) -> None:
        self.plan["stages"][0].update(layouts=2, repeats=2)
        if "sorting" not in self.plan:
            self.plan["hand_labels"].update(first={"plain": 2, "note": 2}, again=2)
        self.plan["checks"][0]["limit"] = 0.25

    def add_choice_case(self, text: str, choice: str | None) -> None:
        path = self.study / self.plan["known_cases"]
        known = json.loads(path.read_text())
        known["choices"]["cases"].append({"text": text, "choice": choice})
        known["choices"]["must_be_right"] += 1
        path.write_text(json.dumps(known))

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
        success = expect in {"DONE", "NEXT", "SHOWN", "SAVED", "NOTHING_TO_SORT", "FINISHED", "SORT_MORE"}
        assert result.returncode == (0 if success else 4 if expect == "STOPPED" else 3)
        assert response["ok"] is success
        return response

    def freeze(self, expect: str = "DONE") -> dict[str, Any]:
        return self.cli("freeze", "--remote", str(self.remote), "--seen", "nothing",
                        "--seed", "13", expect=expect)

    def log(self, name: str) -> list[dict[str, Any]]:
        path = self.work / "closed" / f"{name}.jsonl"
        return [json.loads(row) for row in path.read_text().splitlines()] if path.exists() else []

    def start(self) -> None:
        self.save()
        self.cli("check")
        self.freeze()

    def run(self, *args: str, expect: str = "DONE") -> None:
        self.cli("run", "--provider", self.provider, *args, expect=expect)

    def measure(self, expect: str = "DONE") -> None:
        self.cli("measure", "--provider", self.provider, expect=expect)

    def revise(self, reason: str) -> None:
        self.save()
        self.cli("check")
        self.cli("freeze", "--remote", str(self.remote), "--seen", "earlier games",
                 "--reason", reason, "--seed", "27")

    def labels(self, value: str, count: int, expect: str = "NOTHING_TO_SORT") -> None:
        self.cli("label", stdin=(value + "\n") * count, expect=expect)

    def report(self, mode: str, expect: str = "DONE") -> None:
        self.cli("report", mode, "--second", "tests/second.py", expect=expect)

    def public(self) -> dict[str, Any]:
        data: dict[str, Any] = json.loads((self.work / "public" / "report.json").read_text())
        return data
