"""One journal for tested turns and helper calls, including recovery after a kill."""

import json
import re
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .cost import Ledger, helper_cases, known_costs, maximum, price
from .study import Json, Refusal, State, Study, append, load_python, now, rows


@dataclass(frozen=True)
class Provider:
    reply: Callable[[Json, int], Json]
    lookup: Callable[[Json, int], Json | None] | None = None


def provider(name: str, study: Study) -> Provider:
    if name.startswith("fake:") and name.endswith(".py") and Path(name[5:]).is_file():
        path = Path(name[5:])
        module = load_python(path, path.read_bytes())
        return Provider(module.reply, getattr(module, "lookup", None))
    if name == "inspect:mockllm/model":
        from .inspect_mock import InspectMock
        return Provider(InspectMock(study).reply)
    if name == "anthropic":
        from .anthropic_provider import AnthropicProvider
        return Provider(AnthropicProvider(study).reply)
    raise Refusal("NO_REAL_PROVIDER", "Use a fake Python file, Inspect mockllm or anthropic.")


def messages(prompt: str, answer: str | None = None, followup: str = "") -> list[Json]:
    result: list[Json] = [{"role": "user", "content": prompt}]
    if answer is not None:
        result.extend([{"role": "assistant", "content": answer}, {"role": "user", "content": followup}])
    return result


def verify_turn(study: Study, row: Json, planned: list[Json]) -> None:
    sent = row.get("sent", row.get("messages"))
    settings = sent if isinstance(sent, dict) else {}
    if settings.get("messages", sent) != planned:
        raise Refusal("SENT_DIFFERS", "The transport changed a message.")
    model = study.plan["models"][row["role"]]
    for key in ("model", "company", "settings"):
        if row.get(key) != model[key] or settings.get(key, model[key]) != model[key]:
            raise Refusal("SETTINGS_DIFFER", "The model or its settings changed.")


def pending_calls(events: list[Json]) -> list[Json]:
    last = {row["call_id"]: row for row in events}
    return [row for row in last.values() if row["event"] in ("sent", "unknown")]


_BLOCK = re.compile(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.DOTALL | re.IGNORECASE)


class NeedsCall(Exception):
    """Stop a read-only replay just before the first new request."""


class Calls:
    def __init__(self, study: Study, state: State, transport: Provider | None) -> None:
        self.study = study
        self.transport = transport
        self.run = state.runs[-1].number
        self.revision = state.runs[-1].revision
        self.path = state.closed / "calls.jsonl"
        self.ledger = Ledger(state.closed / "ledger.jsonl", Decimal(str(study.plan["money"]["ceiling"])),
                             preview=transport is None)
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
        if status == "stopped":
            self._log(call, attempt, "error")
            raise Refusal("PROVIDER_STOPPED", f"{call['role']}: {response['reason']} Check access and settings.")
        if status != "ok":
            return self._log(call, attempt, status)
        incoming = response.get("tokens_in", 0)
        outgoing = response.get("tokens_out", 0)
        amount = price(self.study.plan["models"][call["role"]], incoming, outgoing)
        row = self._log(
            call, attempt, "answered", text=response.get("text", ""),
            reasoning=response.get("reasoning", ""), answer_id=response.get("answer_id", key),
            model=response.get("model"), company=response.get("company"),
            settings=response.get("settings", call["settings"]), cut=response.get("cut", False),
            tokens_in=incoming, tokens_out=outgoing, cost=float(amount),
            sent=response.get("sent", call["messages"]),
        )
        self.ledger.spend(key, amount)
        return row

    def recover(self, give_up: str = "") -> None:
        # A kill can separate the journal entry from its matching spend.
        charges = [row for row in self.events if "cost" in row]
        for charge in charges[self.ledger.payments:]:
            self.ledger.spend(charge["call_id"], Decimal(str(charge["cost"])))

        unresolved = []
        for row in pending_calls(self.events):
            sent = self.sent[row["call_id"]]
            call = {k: sent[k] for k in ("call_id", "record_id", "role", "turn", "messages",
                                          "model", "company", "settings")}
            try:
                lookup = self.transport.lookup if self.transport else None
                reply = lookup(deepcopy(call), row["attempt"]) if lookup else None
            except Exception:
                reply = None
            if reply is None or reply["status"] == "unknown":
                unresolved.append(sent)
            else:
                self._receive(call, row["attempt"], reply)
        if unresolved and not give_up:
            raise Refusal("PENDING", "Some previous requests still have no known outcome.")
        for sent in unresolved:
            amount = Decimal(str(sent["max_cost"])) if "max_cost" in sent else self._bound(sent)
            self._log(sent, sent["attempt"], "given_up", cost=float(amount), reason=give_up)
            self.ledger.spend(sent["call_id"], amount)

    def _bound(self, call: Json) -> Decimal:
        return maximum(self.study, call["role"], "".join(m["content"] for m in call["messages"]))

    def key(self, record: str, role: str, turn: int) -> str:
        suffix = "" if role == "tested" else f":{self.revision}"
        return f"{record}:{role}:{turn}{suffix}"

    def budget(self, record: str, costs: dict[tuple[str, int], Decimal]) -> dict[str, Decimal]:
        # All turns were reserved before the first helper request. Replay keeps the
        # remaining balances and must not reserve skipped repairs a second time.
        if any(self.key(record, role, turn) in self.sent for role, turn in costs if role != "tested"):
            return {}
        amounts = {}
        for (role, turn), cost in costs.items():
            key = self.key(record, role, turn)
            if key not in self.sent and not self.ledger.held.get(key):
                amounts[key] = cost * self.study.tries(role)
        return amounts

    def known_budget(self, second: bool) -> dict[str, Decimal]:
        amounts = {}
        for case in helper_cases(self.study, second):
            record = f"{case.name}-{self.run}"
            amounts.update(self.budget(record, known_costs(self.study, case)))
        return amounts

    def ask(self, record: str, role: str, turn: int, conversation: list[Json],
            valid: Callable[[Json], bool] | None = None) -> Json | None:
        key = self.key(record, role, turn)
        model = self.study.plan["models"][role]
        tries = self.study.tries(role)
        planned = dict(messages=conversation, model=model["model"], company=model["company"],
                       settings=model["settings"])
        call = dict(record_id=record, call_id=key, role=role, turn=turn, **planned)
        bound = self._bound(call)
        row = self.last.get(key)
        while True:
            if row and row["event"] == "answered":
                if valid is None:
                    self.ledger.reduce(key)
                    return row
                # Audit each helper answer before a retry can hide its identity.
                verify_turn(self.study, row, conversation)
                try:
                    text = row["text"]
                    block = _BLOCK.fullmatch(text.strip()) if isinstance(text, str) else None
                    parsed = json.loads(block[1] if block else text)
                    if isinstance(parsed, dict) and valid(parsed):
                        self.ledger.reduce(key)
                        return parsed
                except (ValueError, TypeError):
                    pass
            if row and row["event"] in ("sent", "unknown"):
                raise Refusal("PENDING", "A request has no known outcome.")
            attempt = row["attempt"] + 1 if row else 1
            if attempt > tries:
                self.ledger.reduce(key)
                return None
            remaining = bound * (tries + 1 - attempt)
            # A generated text can occupy more UTF-8 bytes than its token count.
            held = self.ledger.held.get(key, Decimal())
            if (self.study.shorten or self.study.sorting) and remaining > held:
                self.ledger.reserve({key: remaining - held})
            if self.transport is None:
                raise NeedsCall
            self.ledger.reduce(key, remaining)
            self.sent[key] = self._log(call, attempt, "sent", max_cost=float(bound), **planned)
            try:
                response = self.transport.reply(deepcopy(call), attempt)
            except Exception:
                response = {"status": "unknown"}
            row = self._receive(call, attempt, response)
