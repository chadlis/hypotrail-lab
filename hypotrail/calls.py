"""One journal for tested turns and helper calls, including recovery after a kill."""

import json
from collections.abc import Callable
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from typing import Protocol

from .cost import TRIES, Ledger, maximum, price
from .study import Json, Refusal, State, Study, append, load_python, now, rows


class Provider(Protocol):
    def reply(self, call: Json, attempt: int) -> Json: ...
    def lookup(self, call: Json, attempt: int) -> Json | None: ...


class Fake:
    def __init__(self, path: Path) -> None:
        self.module = load_python(path, path.read_bytes())

    def reply(self, call: Json, attempt: int) -> Json:
        result: Json = self.module.reply(call, attempt)
        return result

    def lookup(self, call: Json, attempt: int) -> Json | None:
        if not hasattr(self.module, "lookup"):
            return None
        result: Json | None = self.module.lookup(call, attempt)
        return result


def provider(name: str, study: Study) -> Provider:
    if name.startswith("fake:") and name.endswith(".py") and Path(name[5:]).is_file():
        return Fake(Path(name[5:]))
    if name == "inspect:mockllm/model":
        from .inspect_mock import InspectMock
        return InspectMock(study)
    raise Refusal("NO_REAL_PROVIDER", "Use a fake Python file or Inspect mockllm.")


def messages(prompt: str, answer: str | None = None, followup: str = "") -> list[Json]:
    result: list[Json] = [{"role": "user", "content": prompt}]
    if answer is not None:
        result.extend([{"role": "assistant", "content": answer}, {"role": "user", "content": followup}])
    return result


class Calls:
    def __init__(self, study: Study, state: State, transport: Provider) -> None:
        self.study = study
        self.transport = transport
        self.run = state.runs[-1].number
        self.revision = len(state.freezes)
        self.path = state.closed / "calls.jsonl"
        self.ledger = Ledger(state.closed / "ledger.jsonl", Decimal(str(study.plan["money"]["ceiling"])))
        self.events = rows(self.path)
        self.last = {row["call_id"]: row for row in self.events}
        self.sent = {row["call_id"]: row for row in self.events if row["event"] == "sent"}

    def _log(self, call: Json, attempt: int, event: str, **fields: object) -> Json:
        row = {key: call[key] for key in ("call_id", "record_id", "role", "turn")}
        row.update(seq=len(self.events) + 1, time=now(), run=self.run,
                   attempt=attempt, event=event, **fields)
        append(self.path, row)
        self.events.append(row)
        self.last[call["call_id"]] = row
        return row

    def _receive(self, call: Json, attempt: int, response: Json) -> Json:
        key = call["call_id"]
        status = response["status"]
        if status != "ok":
            return self._log(call, attempt, status)
        incoming = response.get("tokens_in", 0)
        outgoing = response.get("tokens_out", 0)
        amount = price(self.study.plan["models"][call["role"]], incoming, outgoing)
        row = self._log(
            call, attempt, "answered", text=response.get("text", ""),
            reasoning=response.get("reasoning", ""), answer_id=response.get("answer_id", key),
            model=response.get("model", call["model"]), company=response.get("company", call["company"]),
            settings=response.get("settings", call["settings"]), cut=response.get("cut", False),
            tokens_in=incoming, tokens_out=outgoing, cost=float(amount),
            sent=response.get("sent", call["messages"]),
        )
        self.ledger.spend(key, amount)
        return row

    def recover(self) -> None:
        pending = False
        for key, row in self.last.items():
            if row["event"] not in ("sent", "unknown"):
                continue
            sent = self.sent[key]
            call = {k: sent[k] for k in ("call_id", "record_id", "role", "turn", "messages",
                                          "model", "company", "settings")}
            try:
                reply = self.transport.lookup(deepcopy(call), row["attempt"])
            except Exception:
                reply = None
            if reply is None or reply["status"] == "unknown":
                pending = True
            else:
                self._receive(call, row["attempt"], reply)
        if pending:
            raise Refusal("PENDING", "Some previous requests still have no known outcome.")

    def key(self, record: str, role: str, turn: int) -> str:
        suffix = "" if role == "tested" else f":{self.revision}"
        return f"{record}:{role}:{turn}{suffix}"

    def budget(self, record: str, costs: dict[tuple[str, int], Decimal]) -> dict[str, Decimal]:
        amounts = {}
        for (role, turn), cost in costs.items():
            key = self.key(record, role, turn)
            if key not in self.sent and not self.ledger.held.get(key):
                amounts[key] = cost * TRIES
        return amounts

    def ask(self, record: str, role: str, turn: int, conversation: list[Json],
            valid: Callable[[Json], bool] | None = None) -> Json | None:
        key = self.key(record, role, turn)
        model = self.study.plan["models"][role]
        planned = dict(messages=conversation, model=model["model"], company=model["company"],
                       settings=model["settings"])
        call = dict(record_id=record, call_id=key, role=role, turn=turn, **planned)
        bound = maximum(self.study, role, "".join(m["content"] for m in conversation))
        row = self.last.get(key)
        while True:
            if row and row["event"] == "answered":
                if valid is None:
                    self.ledger.reduce(key)
                    return row
                try:
                    parsed = json.loads(row["text"])
                    if isinstance(parsed, dict) and valid(parsed):
                        self.ledger.reduce(key)
                        return parsed
                except (ValueError, TypeError):
                    pass
            if row and row["event"] in ("sent", "unknown"):
                raise Refusal("PENDING", "A request has no known outcome.")
            attempt = row["attempt"] + 1 if row else 1
            if attempt > TRIES:
                self.ledger.reduce(key)
                return None
            self.ledger.reduce(key, bound * (TRIES + 1 - attempt))
            self.sent[key] = self._log(call, attempt, "sent", **planned)
            try:
                response = self.transport.reply(deepcopy(call), attempt)
            except Exception:
                response = {"status": "unknown"}
            row = self._receive(call, attempt, response)
