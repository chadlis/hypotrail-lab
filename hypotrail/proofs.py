"""Keep the author's proofs with the exact material they cover."""

import hashlib
import json
import math
from dataclasses import dataclass
from decimal import Decimal

from .fields import lookup
from .privacy import check_blind, scan
from .study import Json, Refusal, State, Study, append, now, rows


def _digest(value: object) -> str:
    data = value if isinstance(value, bytes) else json.dumps(value, sort_keys=True).encode()
    return hashlib.sha256(data).hexdigest()


def _target(state: State, field: str) -> int | float | None:
    if state.runs and state.runs[-1].final:
        try:
            report = json.loads((state.closed.parent / "public/report.json").read_bytes())
            value = lookup(report, field)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
                return value
        except (OSError, ValueError, LookupError, OverflowError):
            pass
    return None


@dataclass
class _Progress:
    fingerprints: Json
    saved: list[Json]
    examples: list[Json]
    target: int | float | None

    def matches(self, value: float, tolerance: float) -> bool:
        # Keep a difference exactly at the stated decimal tolerance inside the limit.
        return (self.target is not None and
                abs(Decimal(str(value)) - Decimal(str(self.target))) <= Decimal(str(tolerance)))


class Proofs:
    def __init__(self, study: Study, state: State) -> None:
        self.study = study
        self.state = state
        self.path = state.closed / "proofs.jsonl"
        history = rows(self.path)
        self.seq = len(history)
        self.steps: list[Json] = study.plan["by_hand"]
        self.progress: dict[str, _Progress] = {}
        for step in self.steps:
            name, proof = step["name"], step["proof"]
            files = set(step["files"])
            examples: list[Json] = []
            if proof["kind"] == "examples":
                files.add(proof["file"])
                examples = json.loads(study.files[proof["file"]])
            hashes = {p: _digest(lookup(study.plan, p[5:]) if p.startswith("plan:") else study.files[p])
                      for p in sorted(files)}
            stamps: Json = {"step": _digest(step), "files": hashes}
            target = _target(state, proof["field"]) if proof["kind"] == "value" else None
            if target is not None:
                stamps["target"] = _digest(target)
            saved = [r for r in history if r["step"] == name and r["fingerprints"] == stamps]
            self.progress[name] = _Progress(stamps, saved, examples, target)

    def missing(self, before: str) -> list[Json]:
        return [s for s in self.steps if s["before"] == before and not self.done(s)]

    def left(self, step: Json) -> int | None:
        progress = self.progress[step["name"]]
        if step["proof"]["kind"] == "examples":
            return len(progress.examples) - len(progress.saved)
        return None

    def _completion(self, step: Json) -> Json | None:
        progress = self.progress[step["name"]]
        if not progress.saved or self.left(step):
            return None
        if step["proof"]["kind"] == "value":
            return next((r for r in reversed(progress.saved)
                         if progress.matches(r["value"], step["proof"]["tolerance"])), None)
        return progress.saved[-1]

    def done(self, step: Json) -> bool:
        return self._completion(step) is not None

    def summary(self) -> list[Json]:
        result = []
        for step in self.steps:
            completion = self._completion(step)
            if completion is None:
                continue
            name, kind = step["name"], step["proof"]["kind"]
            progress = self.progress[name]
            saved = progress.saved
            item: Json = {"name": name, "kind": kind, "time": completion["time"]}
            if kind == "examples":
                item["answers"] = len(saved)
                item["as_expected"] = sum(row["value"] == case["expected"]
                                          for row, case in zip(saved, progress.examples))
            elif kind == "value":
                item["tries"] = len(saved)
            result.append(item)
        return result

    def _save(self, step: Json, **fields: object) -> None:
        self.seq += 1
        name = step["name"]
        progress = self.progress[name]
        row = dict(seq=self.seq, time=now(), step=name, kind=step["proof"]["kind"],
                   fingerprints=progress.fingerprints, **fields)
        append(self.path, row)
        progress.saved.append(row)

    def act(self, step: Json, *, ready: bool, show: bool, note: str | None,
            number: int | None, value: str | None) -> tuple[str, str, Json]:
        proof = step["proof"]
        progress = self.progress[step["name"]]
        bad = Refusal("BAD_ARGUMENT", "Use the options for this kind of proof.")
        not_ready = Refusal("STEP_NOT_READY", "This step cannot be completed yet.")
        if proof["kind"] == "examples":
            if note is not None or (show and (number is not None or value is not None)):
                raise bad
            if not show and (number is None or value is None):
                raise bad
            if not ready and self.left(step):
                raise not_ready
            return self._example(step, number, value)
        if proof["kind"] == "word":
            if show or number is not None or value is not None:
                raise bad
            if not note or not note.strip():
                raise Refusal("REASON_MISSING", "Give a note about the completed step.")
            if not ready:
                raise not_ready
            scan("note", note.encode())
            if self.state.blind():
                check_blind(self.study, "", note, None)
            self._save(step, note=note.strip())
        else:
            if show or note is not None or number is not None or value is None:
                raise bad
            if not ready or progress.target is None:
                raise not_ready
            try:
                amount = float(value)
            except ValueError:
                raise bad from None
            if not math.isfinite(amount):
                raise bad
            self._save(step, number=None, value=amount)
            if not progress.matches(amount, proof["tolerance"]):
                raise Refusal("VALUE_DIFFERS", "The number differs from the report.")
        return "SAVED", "Proof saved.", {}

    def _example(self, step: Json, number: int | None, value: str | None) -> tuple[str, str, Json]:
        progress = self.progress[step["name"]]
        index = len(progress.saved)
        examples = progress.examples
        shown = self.state.closed / f"shown-{_digest(progress.fingerprints)}"
        if number is None:
            if index == len(examples):
                return "NOTHING_TO_SORT", "All examples have answers.", {}
            shown.write_text(str(index + 1))
            return "SHOWN", "Answer this example.", {
                "number": index + 1, "text": examples[index]["text"], "left": self.left(step),
            }
        if (index == len(examples) or number != index + 1
                or not shown.exists() or shown.read_text() != str(number)):
            raise Refusal("WRONG_NUMBER", "Use the number of the example shown.")
        if value not in step["proof"]["values"]:
            raise Refusal("VALUE_NOT_ALLOWED", "Use a value in the plan.")
        self._save(step, number=number, value=value)
        data = {key: examples[index][key] for key in ("expected", "reason")}
        return "SAVED", "Answer saved.", data
