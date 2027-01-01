from pathlib import Path

import pytest

from tests.support import Trial, git


def test_inspect_reasoning_uses_original_settings_in_journal(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    for model in trial.plan["models"].values():
        model["settings"]["reasoning"] = "medium"
    trial.start()
    trial.provider = "inspect:mockllm/model"
    trial.run()
    trial.measure()
    calls = trial.log("calls")
    assert {row["role"] for row in calls} == set(trial.plan["models"])
    assert all(row["event"] in ("sent", "answered") for row in calls)
    for row in calls:
        assert row["settings"] == trial.plan["models"][row["role"]]["settings"]


@pytest.mark.parametrize(("role", "field", "value"), [
    ("tested", "unknown_option", "unused"),
    ("namer", "temperature", "invalid"),
    ("checker", "reasoning", "impossible"),
    ("sorter", "unknown_option", "unused"),
])
def test_bad_inspect_setting_refused_before_start(tmp_path: Path, role: str, field: str, value: str) -> None:
    trial = Trial(tmp_path)
    trial.plan["models"][role]["settings"][field] = value
    trial.start()
    head = git(trial.remote, "rev-parse", "HEAD")
    result = trial.cli("run", "--provider", "inspect:mockllm/model", expect="NO_REAL_PROVIDER")
    assert field in result["message"] and role in result["message"]
    assert git(trial.remote, "rev-parse", "HEAD") == head
    assert not trial.log("records") and not trial.log("calls") and not trial.log("ledger")


def test_bad_inspect_setting_before_helper_calls(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.plan["models"]["checker"]["settings"]["unknown_option"] = True
    trial.start()
    trial.run()
    calls, ledger = trial.log("calls"), trial.log("ledger")
    result = trial.cli("measure", "--provider", "inspect:mockllm/model", expect="NO_REAL_PROVIDER")
    assert "unknown_option" in result["message"]
    assert trial.log("calls") == calls and trial.log("ledger") == ledger
