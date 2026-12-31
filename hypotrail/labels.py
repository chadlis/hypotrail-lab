"""Draw the hand samples once. Only the current pass is open for corrections."""

import json
import random
from dataclasses import asdict, dataclass
from datetime import datetime

from .run import records
from .study import Json, Refusal, Result, State, Study, append, now, rows
from .trail import Trail


@dataclass(frozen=True)
class Item:
    number: int
    record_id: str
    phase: str


def sample(study: Study, state: State, results: dict[str, Result]) -> None:
    run = state.runs[-1]
    path = state.closed / f"sample-{run.number}.json"
    if path.exists():
        return
    seed = (state.closed / f"seed-{run.freeze}.txt").read_text()
    rng = random.Random(f"labels-{seed}-{run.number}")
    first, rest = [], []
    plan = study.plan["hand_labels"]
    games = records(state)
    for group in study.groups:
        ids = [g.record_id for g in games if g.group == group and results[g.record_id].status == "ok"]
        rng.shuffle(ids)
        n = plan["first"][group]
        first.extend(ids[:n])
        rest.extend(ids[n:])
    rng.shuffle(first)
    rng.shuffle(rest)
    again = rng.sample(first + rest, plan["again"])
    numbers = iter(rng.sample(range(100000000, 1000000000), len(first + rest + again)))
    items = [asdict(Item(next(numbers), key, phase))
             for phase, keys in (("first", first), ("rest", rest), ("again", again)) for key in keys]
    path.write_text(json.dumps(items))


def current_results(state: State) -> dict[str, Result]:
    return {r["record_id"]: Result(**r) for r in rows(state.closed / "results.jsonl")
            if r["run"] == state.runs[-1].number}


class Labels:
    def __init__(self, state: State) -> None:
        if state.runs and state.runs[-1].failure == "TOO_MANY_LOST":
            raise Refusal("TOO_MANY_LOST", "No hand sorting after the loss check failed.")
        if not state.runs or not state.runs[-1].measured:
            raise Refusal("NOT_MEASURED", "Measure the run first.")
        run = state.runs[-1]
        path = state.closed / f"sample-{run.number}.json"
        self.items = [Item(**item) for item in json.loads(path.read_text())]
        self.path = state.closed / "labels.jsonl"
        history = rows(self.path)
        self.seq = len(history)
        ids = {item.record_id for item in self.items}
        self.saved = {r["number"]: r for r in history if r["record_id"] in ids}
        self.waiting = [i for i in self.items if i.number not in self.saved
                        and (i.phase == "first" or run.decision == "sort_more")]
        self.timer = state.closed / "shown.json"

    def show(self, results: dict[str, Result]) -> Json:
        item = self.waiting[0]
        if not self.timer.exists() or json.loads(self.timer.read_text())["number"] != item.number:
            self.timer.write_text(json.dumps({"number": item.number, "time": now()}))
        return {"number": item.number, "text": results[item.record_id].shown, "left": len(self.waiting)}

    def save(self, trail: Trail, number: int, value: str, doubt: bool) -> None:
        current = self.waiting[0]
        item = next((i for i in self.items if i.number == number), None)
        previous = self.saved.get(number)
        shown = json.loads(self.timer.read_text()) if self.timer.exists() else {}
        if item is None or item.phase != current.phase or (
            not previous and (current != item or shown.get("number") != number)
        ):
            raise Refusal("WRONG_NUMBER", "Use the number shown in this pass.")
        finish = not previous and (len(self.waiting) == 1 or self.waiting[1].phase != current.phase)
        if finish:
            trail.preflight("sort")
        time = now()
        seconds = (datetime.fromisoformat(time) - datetime.fromisoformat(shown.get("time", time))).total_seconds()
        self.seq += 1
        row = {"seq": self.seq, "time": time, "number": number, "record_id": item.record_id,
               "pass": item.phase, "value": value, "doubt": doubt, "seconds": seconds,
               "replaces": previous["seq"] if previous else None}
        append(self.path, row)
        self.saved[number] = row
        if not previous:
            self.waiting.pop(0)
        if finish:
            trail.record("sort")


def label(study: Study, state: State, trail: Trail, show: bool, number: int | None,
          value: str | None, doubt: bool) -> tuple[str, str, Json]:
    labels = Labels(state)
    results = current_results(state)
    values = [r["value"] for r in study.results]
    while labels.waiting:
        if show:
            return "SHOWN", "Message to sort.", labels.show(results)
        if number is not None:
            if value not in values or value is None:
                raise Refusal("VALUE_NOT_ALLOWED", "Use a value in the plan.")
            labels.save(trail, number, value, doubt)
            return "SAVED", "Label saved.", {}
        data = labels.show(results)
        print(data["number"], data["text"], sep="\n")
        print(" / ".join(values), "(add ! for doubt, or press Enter to pause)")
        try:
            answer = input().strip()
        except EOFError:
            answer = ""
        if not answer:
            return "SHOWN", "Paused.", data
        chosen = answer.removesuffix("!")
        if chosen in values:
            labels.save(trail, data["number"], chosen, answer.endswith("!"))
    if number is not None:
        raise Refusal("WRONG_NUMBER", "This pass is closed.")
    return "NOTHING_TO_SORT", "No more messages in this pass.", {}
