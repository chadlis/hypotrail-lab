import json
from pathlib import Path
from typing import Any

import pytest

from tests.support import Trial


def where(t: Trial, step: str, owner: str, command: str | None,
          left: int | None = None) -> dict[str, Any]:
    reply = t.cli("next", expect="NEXT")
    data = reply["data"]
    assert reply["message"]
    assert set(data) == {"step", "owner", "command", "left", "blocks", "done"}
    assert (data["step"], data["owner"], data["command"], data["left"]) == (step, owner, command, left)
    assert isinstance(data["blocks"], list) and isinstance(data["done"], list)
    return data


def test_next_needs_no_work_folder(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    assert not where(t, "check", "program", "check")["done"]
    t.plan["prediction"]["text"] = None
    t.save()
    assert "prediction.text" in where(t, "open-fields", "author", None)["blocks"]
    t.plan["prediction"] = ["text"]
    t.save()
    assert "PLAN_INCOMPLETE" in str(where(t, "plan", "together", "check")["blocks"])
    t.plan["prediction"] = {"text": "No prediction."}
    t.plan["concepts"] = []
    t.save()
    assert "CONCEPT_MISSING" in str(where(t, "plan", "together", "check")["blocks"])
    t.cli("next", "--done", "unknown", "--note", "read", expect="CONCEPT_MISSING")
    for broken in ("{", "null", '{"stages": []}'):
        (t.study / "plan.json").write_text(broken)
        assert "PLAN_INCOMPLETE" in str(where(t, "plan", "together", "check")["blocks"])
    assert not t.work.exists()


def test_next_rechecks_the_current_files_and_remote(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    offline = t.remote.rename(tmp_path / "offline.git")
    where(t, "push", "program", "freeze")
    offline.rename(t.remote)
    (t.study / "spare").touch()
    assert "FILE_NOT_LISTED" in str(where(t, "plan", "together", "check")["blocks"])
    (t.study / "spare").unlink()
    t.plan["question"] += " "
    t.save()
    where(t, "check", "program", "check")
    t.cli("check")
    where(t, "freeze", "together", "freeze")


@pytest.mark.parametrize("args", [
    ("--show",), ("--note", "text"), ("--number", "1"), ("--value", "2"),
    ("--look",), ("--done", "read-scope", "--show", "read-scope"),
])
def test_bad_next_arguments(tmp_path: Path, args: tuple[str, ...]) -> None:
    t = Trial(tmp_path, guided=True)
    t.cli("next", *args, expect="BAD_ARGUMENT")
    assert not t.work.exists()
