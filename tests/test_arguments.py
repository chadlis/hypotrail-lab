import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support import Trial


@pytest.mark.parametrize(("args", "code"), [
    (("label", "--number", "abc", "--value", "red"), "WRONG_NUMBER"),
    (("label", "--number"), "WRONG_NUMBER"),
    (("freeze", "--seed", "1.5"), "BAD_ARGUMENT"),
    (("run", "--stop-after", "later"), "BAD_ARGUMENT"),
    (("measure", "--provider"), "BAD_ARGUMENT"),
    (("report", "--look", "--final"), "BAD_ARGUMENT"),
    (("check", "--unknown"), "BAD_ARGUMENT"),
    (("missing-command",), "BAD_ARGUMENT"),
])
def test_bad_arguments_refuse_before_work(tmp_path: Path, args: tuple[str, ...], code: str) -> None:
    trial = Trial(tmp_path)
    response = trial.cli(*args, expect=code)
    assert response["message"] and response["data"] == {}
    assert not trial.work.exists()


def test_missing_required_option() -> None:
    result = subprocess.run([sys.executable, "-m", "hypotrail", "check"], text=True, capture_output=True)
    assert result.returncode == 3
    assert json.loads(result.stdout)["code"] == "BAD_ARGUMENT"


def test_work_must_be_a_directory(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.work.write_text("keep")
    t.cli("check", expect="BAD_ARGUMENT")
    assert t.work.read_text() == "keep"
