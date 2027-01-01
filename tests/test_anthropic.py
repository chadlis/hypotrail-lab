import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import pytest

from hypotrail.__main__ import main
from hypotrail.study import Json
from tests.fake import reply
from tests.support import Trial, git


@pytest.fixture
def trial(tmp_path: Path) -> Trial:
    study = Trial(tmp_path)
    study.small()
    for model in study.plan["models"].values():
        model["company"] = "Anthropic"
        del model["settings"]["temperature"]
    return study


@pytest.fixture
def sdk(monkeypatch: pytest.MonkeyPatch) -> Mock:
    sdk = Mock()
    monkeypatch.setitem(sys.modules, "anthropic", sdk)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "pretend-key")
    client = sdk.Anthropic.return_value
    client.models.retrieve.side_effect = lambda name: SimpleNamespace(id=name)
    client.messages.create.return_value = SimpleNamespace(
        model="invented/tested", id="answer", stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text="Cup: red")],
        usage=SimpleNamespace(input_tokens=12, output_tokens=4),
    )
    return sdk


def request(trial: Trial, code: str, *args: str, command: str = "run") -> str:
    argv = trial.command(command, "--provider", "anthropic", *args)[2:]
    out, err = StringIO(), StringIO()
    with patch.object(sys, "argv", argv), redirect_stdout(out), redirect_stderr(err):
        status = main()
    assert "pretend-key" not in out.getvalue() + err.getvalue()
    for path in (trial.work / "closed").glob("*"):
        if path.is_file():
            assert b"pretend-key" not in path.read_bytes()
    result = json.loads(out.getvalue().splitlines()[-1])
    assert result["code"] == code, result
    assert status == (0 if code == "DONE" else 4 if code == "STOPPED" else 3)
    return str(result["message"])


@pytest.mark.parametrize("problem", ["company", "temperature", "effort", "alias", "unavailable"])
def test_preflight_leaves_no_run(trial: Trial, sdk: Mock, problem: str) -> None:
    model = trial.plan["models"]["sorter"]
    client = sdk.Anthropic.return_value

    def retrieve(name: str) -> SimpleNamespace:
        if name == model["model"]:
            if problem == "unavailable":
                raise ConnectionError("pretend-key")
            if problem == "alias":
                return SimpleNamespace(id="another-name")
        return SimpleNamespace(id=name)

    client.models.retrieve.side_effect = retrieve
    if problem == "company":
        model["company"] = "Other"
    elif problem in ("temperature", "effort"):
        model["settings"][problem] = "invalid"
    trial.start()
    state = trial.work / "closed" / "state.json"
    before = state.read_bytes()
    tip = git(trial.remote, "rev-parse", "HEAD")
    message = request(trial, "NO_REAL_PROVIDER")
    assert "sorter" in message and (problem in message or "model" in message)
    assert state.read_bytes() == before and git(trial.remote, "rev-parse", "HEAD") == tip
    assert not any(trial.log(name) for name in ("records", "calls", "ledger"))
    client.messages.create.assert_not_called()


def test_missing_key_and_missing_extra(trial: Trial, sdk: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    trial.start()
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert "ANTHROPIC_API_KEY" in request(trial, "NO_REAL_PROVIDER")
    sdk.Anthropic.assert_not_called()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "pretend-key")
    monkeypatch.setitem(sys.modules, "anthropic", None)
    assert "[anthropic]" in request(trial, "NO_REAL_PROVIDER")
    assert not trial.log("records")


def test_measure_checks_models_before_paying(trial: Trial, sdk: Mock) -> None:
    trial.start()
    trial.run()
    before = trial.log("calls"), trial.log("ledger")
    client = sdk.Anthropic.return_value
    client.models.retrieve.side_effect = ValueError("pretend-key")
    assert "tested" in request(trial, "NO_REAL_PROVIDER", command="measure")
    client.messages.create.assert_not_called()
    assert before == (trial.log("calls"), trial.log("ledger"))


@pytest.mark.parametrize("effort", [True, False])
def test_one_request_per_try_and_answer(trial: Trial, sdk: Mock, effort: bool) -> None:
    client = sdk.Anthropic.return_value
    response = client.messages.create.return_value
    options = {}
    if effort:
        trial.plan["models"]["tested"]["settings"]["effort"] = "high"
        options = {"thinking": {"type": "adaptive", "display": "summarized"},
                   "output_config": {"effort": "high"}}
        response.content.insert(0, SimpleNamespace(type="thinking", thinking="summary"))
        response.stop_reason = "max_tokens"
    else:
        response.stop_reason = "refusal"
        response.content[0].text = "No."
    trial.start()
    request(trial, "STOPPED", "--stop-after", "1")
    sdk.Anthropic.assert_called_once_with(api_key="pretend-key", max_retries=0)
    assert set(args.args[0] for args in client.models.retrieve.call_args_list) == {
        m["model"] for m in trial.plan["models"].values()}
    events = trial.log("calls")
    assert len(events) == (4 if effort else 2)
    assert client.messages.create.call_args_list == [
        call(model="invented/tested", max_tokens=500, messages=row["messages"], **options)
        for row in events[::2]]
    for answer in events[1::2]:
        assert answer["event"] == "answered" and answer["cut"] is effort
        assert answer["text"] == ("Cup: red" if effort else "No.")
        assert answer["reasoning"] == ("summary" if effort else "")
        assert (answer["answer_id"], answer["tokens_in"], answer["tokens_out"]) == ("answer", 12, 4)


class StatusError(Exception):
    def __init__(self, status: int, retry_after: str = "") -> None:
        super().__init__("pretend-key")
        self.status_code = status
        self.response = SimpleNamespace(headers={"retry-after": retry_after} if retry_after else {})


@pytest.mark.parametrize(("error", "reason"), [
    (StatusError(401), "HTTP 401"), (StatusError(404), "HTTP 404"),
    (ConnectionError("pretend-key"), "no connection"),
])
def test_model_retrieval_reason(trial: Trial, sdk: Mock, error: Exception, reason: str) -> None:
    trial.start()
    sdk.Anthropic.return_value.models.retrieve.side_effect = error
    message = request(trial, "NO_REAL_PROVIDER")
    assert "tested" in message and reason in message
    assert not trial.log("calls")


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_stop_counts_one_try_then_resumes(trial: Trial, sdk: Mock, status: int) -> None:
    trial.start()
    create = sdk.Anthropic.return_value.messages.create
    create.side_effect = StatusError(status)
    request(trial, "PROVIDER_STOPPED")
    assert create.call_count == 1
    create.side_effect = None
    request(trial, "DONE")
    sent = [row for row in trial.log("calls") if row["event"] == "sent"]
    assert sent[0]["call_id"] == sent[1]["call_id"]
    assert [row["attempt"] for row in sent] == [1, 2] + [1] * 15


@pytest.mark.parametrize(("headers", "seconds"), [
    (("", "", ""), (5, 10, 20)), (("7", "120", "invalid"), (7, 60, 20)),
])
def test_transient_errors_wait_then_retry(trial: Trial, sdk: Mock, headers: tuple[str, ...],
                                          seconds: tuple[int, ...]) -> None:
    trial.plan["models"]["tested"]["tries"] = 4
    trial.start()
    create = sdk.Anthropic.return_value.messages.create
    failures = [StatusError(code, header) for code, header in zip((429, 529, 500), headers)]
    create.side_effect = [*failures, create.return_value, create.return_value]
    with patch("hypotrail.anthropic_provider.time") as clock:
        request(trial, "STOPPED", "--stop-after", "1")
    assert clock.sleep.call_args_list == [call(delay) for delay in seconds]
    assert [row["event"] for row in trial.log("calls")[1::2]] == ["error"] * 3 + ["answered"] * 2


@pytest.mark.parametrize("failure", [TimeoutError, ConnectionError])
def test_unknown_stays_pending_without_lookup(trial: Trial, sdk: Mock, failure: type[Exception]) -> None:
    trial.start()
    client = sdk.Anthropic.return_value
    client.messages.create.side_effect = failure("pretend-key")
    request(trial, "PENDING")
    answers = trial.log("calls")[1::2]
    assert answers and all(row["event"] == "unknown" for row in answers)
    request(trial, "PENDING")
    assert client.messages.create.call_count == len(answers)
    client.messages.create.side_effect = None
    request(trial, "DONE", "--give-up", "--reason", "connection dropped")
    assert sum(r["event"] == "given_up" for r in trial.log("calls")) == len(answers)
    client.messages.retrieve.assert_not_called()


def test_measure_keeps_reservations_then_resumes(trial: Trial, sdk: Mock) -> None:
    trial.start()
    trial.run()
    create = sdk.Anthropic.return_value.messages.create
    create.side_effect = StatusError(403)
    request(trial, "PROVIDER_STOPPED", command="measure")
    assert create.call_count == 1 and trial.log("ledger")[-1]["reserved"] > 0
    stopped = trial.log("calls")[-1]

    def helper(*, model: str, messages: list[Json], max_tokens: int) -> SimpleNamespace:
        result = reply(dict(model=model, role=model.split("/")[-1], company="Anthropic",
                            messages=messages, call_id="test"), 1)
        return SimpleNamespace(model=model, id="helper", stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text=result["text"])],
                               usage=SimpleNamespace(input_tokens=9, output_tokens=4))

    create.side_effect = helper
    request(trial, "DONE", command="measure")
    retry = trial.log("calls")[stopped["seq"]]
    assert retry["call_id"] == stopped["call_id"] and retry["attempt"] == 2
    assert trial.log("ledger")[-1]["reserved"] == 0


def test_client_rejects_request_locally(trial: Trial, sdk: Mock) -> None:
    trial.start()
    create = sdk.Anthropic.return_value.messages.create
    create.side_effect = ValueError("pretend-key")
    request(trial, "PROVIDER_STOPPED")
    assert create.call_count == 1 and trial.log("calls")[-1]["event"] == "error"
