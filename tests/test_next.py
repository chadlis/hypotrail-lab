import json
from pathlib import Path
from typing import Any

import pytest

from tests.support import Trial, git


def where(t: Trial, step: str, owner: str, command: str | None,
          left: int | None = None) -> dict[str, Any]:
    reply = t.cli("next", expect="NEXT")
    data = reply["data"]
    assert isinstance(data, dict)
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


def test_guided_example(tmp_path: Path) -> None:
    t = Trial(tmp_path, guided=True)
    t.small()
    t.save()
    t.cli("check")
    ready = where(t, "read-scope", "author", "next --done read-scope --note ...")
    assert ready["done"] == ["check"]
    t.cli("next", "--show", "practice", expect="STEP_NOT_READY")
    t.cli("next", "--done", "read-scope", "--note", "Reviewed the claim", expect="SAVED")
    assert "read-scope" in where(t, "freeze", "together", "freeze")["done"]
    t.freeze()
    for left in (2, 1):
        where(t, "practice", "author", "next --done practice --number ... --value ...", left)
        shown = t.cli("next", "--show", "practice", expect="SHOWN")["data"]
        t.cli("next", "--done", "practice", "--number", str(shown["number"]), "--value", "none", expect="SAVED")
    where(t, "run", "together", "run")
    t.run("--stop-after", "1", expect="STOPPED")
    where(t, "run", "program", "run")
    t.run()
    where(t, "measure", "program", "measure")
    t.measure()
    head = git(t.remote, "rev-parse", "HEAD")
    before = {p: p.stat().st_mtime_ns for p in t.work.rglob("*")}
    where(t, "label", "author", "label", 4)
    assert {p: p.stat().st_mtime_ns for p in t.work.rglob("*")} == before
    assert git(t.remote, "rev-parse", "HEAD") == head
    t.labels("red", 4)
    where(t, "look", "program", "report --look")
    t.report("--look", "SORT_MORE")
    response = t.cli("next", expect="NEXT")
    assert response["data"]["left"] == 6 and response["data"]["step"] == "label"
    for hidden in ("plain", "note", "red", "blue", "disagreement", "sort_more"):
        assert hidden not in json.dumps(response).lower()
    t.labels("red", 6)
    where(t, "look", "program", "report --look")
    t.report("--look", "FINISHED")
    where(t, "final-report", "program", "report --final")
    t.report("--final")
    where(t, "count-games", "author", "next --done count-games --value ...")
    t.cli("next", "--done", "count-games", "--value", "4", expect="SAVED")
    where(t, "release", "together", "report --release")
    t.cli("report", "--release", "--reason", "Done")
    done = where(t, "finished", "program", None)["done"]
    assert done[-3:] == ["final-report", "count-games", "release"]
    assert "count-games: the author's own number is the same as the report's." in (
        t.work / "public/report.md").read_text()


def test_next_rechecks_the_current_files_and_remote(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    offline = t.remote.rename(tmp_path / "offline.git")
    run = where(t, "run", "together", "run")
    assert "remote does not answer" in " ".join(run["blocks"]).lower()
    t.run(expect="NOT_PUSHED")
    git(tmp_path, "init", "--bare", "-q", str(t.remote))
    where(t, "push", "program", "freeze")
    t.remote.rename(tmp_path / "empty.git")
    offline.rename(t.remote)
    assert not where(t, "run", "together", "run")["blocks"]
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


def test_offline_after_the_run(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    t.run()
    t.remote.rename(tmp_path / "offline.git")
    assert not where(t, "measure", "program", "measure")["blocks"]
    t.measure()
    assert not where(t, "label", "author", "label", 4)["blocks"]
