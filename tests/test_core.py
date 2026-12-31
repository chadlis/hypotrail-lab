import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest

from tests.support import Trial, git


def test_freeze_pins_the_running_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = Trial(tmp_path)
    core = shutil.copytree("hypotrail", tmp_path / "hypotrail", ignore=shutil.ignore_patterns("__pycache__"))
    (tmp_path / "tests").mkdir()
    for path in ("tests/fake.py", "tests/second.py"):
        shutil.copy(path, tmp_path / path)
    monkeypatch.chdir(tmp_path)
    t.start()
    t.run()
    t.measure()
    t.labels("red", 20)
    t.report("--look", "SORT_MORE")
    t.labels("red", 34)
    t.report("--look", "FINISHED")

    report = core / "report.py"
    original = hashlib.sha256(report.read_bytes()).hexdigest()
    with report.open("a") as source:
        source.write("\n# Changed after the look.\n")
    t.report("--final", "FILE_CHANGED")
    t.freeze("NOT_CHECKED")
    t.cli("check")
    (core / "extra.py").touch()
    t.freeze("NOT_CHECKED")
    t.revise("correct reporting")
    t.measure()
    t.report("--look", "SORT_MORE")
    t.report("--look", "FINISHED")
    t.report("--final")
    assert t.public()["freezes"][-1]["changes"] == ["hypotrail"]
    assert t.public()["status"] == "exploratory"
    first = json.loads(git(t.remote, "show", "HEAD:hypotrail-1.json"))
    assert first["files"]["hypotrail/report.py"] == original
    second = json.loads(git(t.remote, "show", "HEAD:hypotrail-2.json"))
    assert second["python"] == f"{sys.version_info.major}.{sys.version_info.minor}"
    assert second["files"] == {p.relative_to(tmp_path).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in core.rglob("*.py")}
