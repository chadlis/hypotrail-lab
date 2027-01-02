"""Plan the largest reservation before any provider sees a game."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .study import NO_OTHER_TEXT, Json, Refusal, Study, append, rows


@dataclass(frozen=True)
class Case:
    role: str
    index: int
    example: Json
    swapped: bool = False
    point: str | None = None

    @property
    def name(self) -> str:
        variant = "-point" if self.point else "-swapped" if self.swapped else ""
        return f"known-{self.role}{variant}-{self.index}"


def exchange(choices: list[str], text: str) -> str:
    swap = dict(zip(choices, reversed(choices)))
    return re.sub("|".join(map(re.escape, choices)), lambda m: swap[m[0]], text)


def helper_cases(study: Study, second: bool) -> Iterator[Case]:
    sorter = study.known["sorter"]["second" if second else "first"]
    tests = [(point["name"], text) for point in study.rule_check.get("points", []) for text in point["tests"]]
    for role in study.sorters:
        for swapped in (False, True):
            for i, example in enumerate(sorter):
                if swapped:
                    example = {k: exchange(study.plan["choices"], v) if k != "points" else v
                               for k, v in example.items()}
                yield Case(role, i, example, swapped)
        for i, (name, message) in enumerate(tests):
            yield Case(role, i, {"message": message}, point=name)
    for role in ("chain", *study.helpers):
        if role == "sorter":
            continue
        for i, example in enumerate(study.known[role]["cases"]):
            yield Case(role, i, example)


def price(model: Json, tokens_in: int, tokens_out: int) -> Decimal:
    return (tokens_in * Decimal(str(model["price_in"])) +
            tokens_out * Decimal(str(model["price_out"]))) / 1_000_000


def maximum(study: Study, role: str, text: str, extra: int = 0) -> Decimal:
    model = study.plan["models"][role]
    return price(model, len(text.encode()) + 200 + extra, model["settings"]["max_tokens"])


def _after_chain(study: Study) -> tuple[str, ...]:
    """Reserve every final reader, even the one used only on flagged messages."""
    extra = study.sorters[1:]
    return (*extra, "guesser") if study.shorten else extra


def _short_inputs(study: Study, message: str | None) -> dict[tuple[str, int], tuple[int, int]]:
    """Bounds for {message} and {hidden_message}, including both possible repairs."""
    def limit(role: str) -> int:
        tokens = study.plan["models"][role]["settings"]["max_tokens"]
        return max(len(NO_OTHER_TEXT), int(tokens or 0))

    whole = limit("tested") if message is None else len(message.encode())
    short = limit("shortener")
    turns: dict[tuple[str, int], tuple[int, int]] = {}
    for turn in (1, 2, 3) if study.plan["hiding"]["repairs"] else (1, 3):
        turns["shortener", turn] = (whole, 0 if turn == 1 else short)
        turns["checker", turn] = (whole, short)
    turns["sorter", 1] = (whole, 0)
    turns["sorter", 2] = turns["sorter", 3] = (short, 0)
    for role in _after_chain(study):
        turns[role, 1] = (max(whole, short), 0)
    return turns


def helpers(study: Study, message: str | None = None) -> dict[tuple[str, int], Decimal]:
    if study.shorten:
        bounds = {}
        for (role, turn), (shown, prior) in _short_inputs(study, message).items():
            template = study.instruction_template(role)
            extra = shown * template.count("{message}") + prior * template.count("{hidden_message}")
            bounds[role, turn] = maximum(study, role, study.instruction(role, ""), extra)
        return bounds

    def estimate(role: str, original: bool, unknown: int) -> Decimal:
        prompt = study.instruction(role, (message or "") if original else "")
        missing = unknown + int(original and message is None)
        return maximum(study, role, prompt, missing * study.plan["models"]["tested"]["settings"]["max_tokens"])

    check = estimate("checker", True, 1)
    name = estimate("namer", True, 0)
    costs = {("namer", 1): name, ("checker", 1): check, ("sorter", 1): estimate("sorter", False, 1)}
    for turn in range(2, study.plan["hiding"]["repairs"] + 2):
        costs["namer", turn] = max(name, estimate("namer", False, 1))
        costs["checker", turn] = check
    for role in _after_chain(study):
        costs[role, 1] = estimate(role, False, 1)
    return costs


def known_costs(study: Study, case: Case) -> dict[tuple[str, int], Decimal]:
    example = case.example
    if case.role == "chain":
        chain = helpers(study, example["message"])
        for role in _after_chain(study):
            del chain[role, 1]
        return chain
    prompt = study.instruction(case.role, example["message"], example.get("hidden_message", ""))
    return {(case.role, 1): maximum(study, case.role, prompt)}


def game_costs(study: Study, prompt: str) -> dict[tuple[str, int], Decimal]:
    followup = study.text(study.plan["texts"]["step2"])
    tokens = study.plan["models"]["tested"]["settings"]["max_tokens"]
    return {
        ("tested", 1): maximum(study, "tested", prompt),
        ("tested", 2): maximum(study, "tested", prompt + followup, tokens),
        **helpers(study),
    }


def estimate(study: Study, second: bool) -> Json:
    models = study.plan["models"].values()
    complete = all(m.get("price_in") is not None and m.get("price_out") is not None
                   and m.get("settings", {}).get("max_tokens") is not None for m in models)
    repeats = study.stage["repeats"]
    layouts = study.stage["layouts"]
    cases = list(helper_cases(study, second))
    final = _after_chain(study)
    if study.shorten:
        chain = sum(study.tries(role) for role, _ in _short_inputs(study, None) if role not in final)
    else:
        passes = 1 + study.plan["hiding"]["repairs"]
        chain = passes * (study.tries("namer") + study.tries("checker")) + study.tries("sorter")
    game = 2 * study.tries("tested") + chain + sum(study.tries(role) for role in final)
    calls = len(study.groups) * layouts * repeats * game
    calls += sum(chain if case.role == "chain" else study.tries(case.role) for case in cases)

    def cost(turns: dict[tuple[str, int], Decimal]) -> Decimal:
        return sum((study.tries(role) * amount for (role, _), amount in turns.items()), Decimal())

    total = Decimal()
    if complete:
        for case in cases:
            total += cost(known_costs(study, case))
        for group in study.groups:
            for layout in range(layouts):
                prompt = study.functions.build(study, layout, group)
                total += repeats * cost(game_costs(study, prompt))
    return {"calls": calls, "highest_cost": float(total) if complete else None}


class Ledger:
    def __init__(self, path: Path, ceiling: Decimal, *, preview: bool = False) -> None:
        self.path = path
        self.preview = preview
        self.ceiling = ceiling
        self.spent = Decimal()
        self.payments = 0
        self.reserved = Decimal()
        self.seq = 0
        self.held: dict[str, Decimal] = {}
        self.accounts: dict[str, set[str]] = {}
        for row in rows(path):
            self._apply(row["call_id"], row["event"], Decimal(str(row["amount"])))

    def _apply(self, key: str, event: str, amount: Decimal) -> None:
        self.seq += 1
        if event == "spend":
            self.payments += 1
            self.spent += amount
        elif event == "reserve":
            self.accounts.setdefault(key.partition(":")[0], set()).add(key)
        change = amount if event == "reserve" else -amount
        self.reserved += change
        self.held[key] = self.held.get(key, Decimal()) + change

    def _write(self, key: str, event: str, amount: Decimal) -> None:
        self._apply(key, event, amount)
        if self.preview:
            return
        append(self.path, dict(seq=self.seq, record_id=key.split(":")[0], call_id=key,
                               event=event, amount=float(amount), spent=float(self.spent),
                               reserved=float(self.reserved)))

    def check(self, amounts: dict[str, Decimal]) -> None:
        if self.spent + self.reserved + sum(amounts.values()) > self.ceiling:
            raise Refusal("MONEY", "The next reservation would exceed the ceiling.")

    def reserve(self, amounts: dict[str, Decimal]) -> None:
        self.check(amounts)
        for key, amount in amounts.items():
            self._write(key, "reserve", amount)

    def spend(self, key: str, amount: Decimal) -> None:
        self._write(key, "spend", amount)

    def reduce(self, key: str, keep: Decimal = Decimal()) -> None:
        extra = self.held.get(key, Decimal()) - keep
        if extra > 0:
            self._write(key, "free", extra)

    def release(self, record: str | None = None) -> None:
        for key in self.held if record is None else self.accounts.get(record, set()):
            self.reduce(key)
