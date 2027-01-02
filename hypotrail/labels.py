"""Draw the hand samples once. Only the current pass is open for corrections."""

import json
import random
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from .study import Json, Refusal, Result, State, Study, append, now, rows

if TYPE_CHECKING:
    from .trail import Trail


@dataclass(frozen=True)
class Item:
    number: int
    record_id: str
    phase: str


def draw(study: Study, groups: dict[str, str], previous: list[Item],
         rng: random.Random) -> list[tuple[str, str]]:
    plan = study.plan["hand_labels"]
    if previous:
        # Keep the draw in order. New readable games join the end of the queue.
        order = [i.record_id for i in previous if i.phase != "again" and i.record_id in groups]
        drawn = set(order)
        order.extend(key for key in groups if key not in drawn)
    else:
        order = []
        for group in study.groups:
            ids = [key for key, name in groups.items() if name == group]
            rng.shuffle(ids)
            order.extend(ids)

    first, rest = [], []
    needed = plan["first"].copy()
    for key in order:
        group = groups[key]
        if needed[group]:
            first.append(key)
            needed[group] -= 1
        else:
            rest.append(key)
    if not previous:
        rng.shuffle(first)
        rng.shuffle(rest)
    again = [i.record_id for i in previous if i.phase == "again" and i.record_id in groups][:plan["again"]]
    available = [key for key in first + rest if key not in again]
    again.extend(rng.sample(available, plan["again"] - len(again)))
    return [(phase, key) for phase, keys in (("first", first), ("rest", rest), ("again", again)) for key in keys]


def sample(study: Study, state: State, results: dict[str, Result]) -> None:
    run = state.runs[-1]
    path = state.closed / f"sample-{run.number}.json"
    seed = (state.closed / f"seed-{run.freeze}.txt").read_text()
    rng = random.Random(f"labels-{seed}-{run.number}")
    groups = {g.record_id: g.group for g in state.records()
              if results[g.record_id].status == "ok" or results[g.record_id].lost_reason == "sorting"}
    previous = [Item(**r) for r in json.loads(path.read_text())] if path.exists() else []
    if study.sorting:
        from .sorting import draw as choose
        passes = [("first", key) for key in choose(study, groups, results, rng)]
    else:
        passes = draw(study, groups, previous, rng)
    candidates = rng.sample(range(100000000, 1000000000), len(passes))

    journal = state.closed / "labels.jsonl"
    history = rows(journal)
    saved = {(r["record_id"], r["pass"] == "again"): r for r in history}
    numbers = {(i.record_id, i.phase == "again"): i.number for i in previous}
    used = set(numbers.values()) | {r["number"] for r in history}
    items = []
    seq = len(history)
    for (phase, key), number in zip(passes, candidates):
        slot = (key, phase == "again")
        if slot in numbers:
            number = numbers[slot]
        else:
            while number in used:
                number = rng.randrange(100000000, 1000000000)
            used.add(number)
        items.append(asdict(Item(number, key, phase)))
        # Reuse the latest author correction, including doubt, without another question.
        old = saved.get(slot)
        if old and (old["pass"] != phase or old["number"] != number):
            seq += 1
            append(journal, old | {"seq": seq, "number": number, "pass": phase, "replaces": old["seq"]})
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(items))
    temp.replace(path)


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
        self.state = state
        numbers = {item.number: item.record_id for item in self.items}
        self.saved = {r["number"]: r for r in history if numbers.get(r["number"]) == r["record_id"]}
        self.waiting = [i for i in self.items if i.number not in self.saved
                        and (i.phase == "first" or run.decision == "sort_more")]
        self.timer = state.closed / "shown.json"

    def show(self, results: dict[str, Result]) -> Json:
        item = self.waiting[0]
        if not self.timer.exists() or json.loads(self.timer.read_text())["number"] != item.number:
            self.timer.write_text(json.dumps({"number": item.number, "time": now()}))
        return {"number": item.number, "text": results[item.record_id].shown, "left": len(self.waiting)}

    def save(self, trail: "Trail", number: int, value: str, doubt: bool, by: str) -> None:
        current = self.waiting[0]
        item = next((i for i in self.items if i.number == number), None)
        previous = self.saved.get(number)
        shown = json.loads(self.timer.read_text()) if self.timer.exists() else {}
        if item is None or item.phase != current.phase or (
            not previous and (current != item or shown.get("number") != number)
        ):
            raise Refusal("WRONG_NUMBER", "Use the number shown in this pass.")
        finish = not previous and (len(self.waiting) == 1 or self.waiting[1].phase != current.phase)
        trail.preflight("sort")
        time = now()
        seconds = (datetime.fromisoformat(time) - datetime.fromisoformat(shown.get("time", time))).total_seconds()
        self.seq += 1
        run = self.state.runs[-1]
        row = {"seq": self.seq, "time": time, "number": number, "record_id": item.record_id,
               "pass": item.phase, "by": by, "value": value, "doubt": doubt, "seconds": seconds,
               "blind": not run.published_result,
               "replaces": previous["seq"] if previous else None}
        append(self.path, row)
        self.saved[number] = row
        if run.published_result and not run.exploratory:
            run.exploratory = True
            self.state.save()
        if not previous:
            self.waiting.pop(0)
        if finish:
            trail.record("sort")
        else:
            trail.publication.progress(len(self.saved))


def label(study: Study, state: State, trail: "Trail", show: bool, number: int | None,
          value: str | None, doubt: bool, by: str) -> tuple[str, str, Json]:
    labels = Labels(state)
    if by:
        trail.preflight("sort", by=by)
    by = by or "the author"
    if labels.saved:
        last = max(labels.saved.values(), key=lambda row: row["seq"])
        if not labels.waiting or labels.waiting[0].phase != last["pass"]:
            trail.preflight("sort")
            missed = not trail.recorded(labels.path)
            if missed:
                trail.record("sort")
            if ((missed or trail.interrupted == "sort") and number == last["number"]
                    and value == last["value"] and doubt == last["doubt"] and by == last.get("by", "the author")):
                return "SAVED", "Label saved.", {}
    results = state.results()
    values = [r["value"] for r in study.results]
    notice = "Some words about the hidden topic may be missing."
    if labels.waiting and show:
        return "SHOWN", notice, labels.show(results)
    if labels.waiting and number is None:
        print(notice)
    while labels.waiting:
        if number is not None:
            if value not in values or value is None:
                raise Refusal("VALUE_NOT_ALLOWED", "Use a value in the plan.")
            labels.save(trail, number, value, doubt, by)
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
            labels.save(trail, data["number"], chosen, answer.endswith("!"), by)
    if number is not None:
        raise Refusal("WRONG_NUMBER", "This pass is closed.")
    return "NOTHING_TO_SORT", "No more messages in this pass.", {}
