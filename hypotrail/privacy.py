"""Keep study files and notes from disclosing results while the author is blind."""

import json
import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from .study import Refusal, Study

_FILE_FIELDS = {
    "texts.step1", "texts.step2", "texts.layouts", "known_cases",
    "instructions.rule", "instructions.namer", "instructions.checker", "instructions.sorter",
    "looks.simulation.script", "looks.simulation.result",
}
_NUMBER = re.compile(
    r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|"
    r"fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|"
    r"ninety|hundred|thousand|million|billion|trillion)\b", re.I,
)


def _strings(value: object, field: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield field, value
    elif isinstance(value, dict):
        for key, child in value.items():
            yield from _strings(child, f"{field}.{key}" if field else key)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _strings(child, f"{field}[{index}]")


def unlisted(study: Study) -> list[str]:
    named = {v for k, v in _strings(study.plan) if k in _FILE_FIELDS}
    return sorted(study.files.keys() - named - {"plan.json", "functions.py"})


def _pieces(name: str, data: bytes) -> Counter[str]:
    if name.endswith(".json"):
        try:
            return Counter(text for _, text in _strings(json.loads(data)))
        except json.JSONDecodeError:
            pass  # A simulation output may just be plain text.
    return Counter(data.decode().splitlines())


def check_blind(study: Study, reason: str, seen: str, previous: Path | None) -> None:
    group = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, study.groups)) + ")", re.I)

    def number(text: str) -> bool:
        return any(map(str.isdigit, text)) or bool(_NUMBER.search(text))

    def check(field: str, text: str) -> None:
        if group.search(text) or number(text):
            raise Refusal("LEAK", f"Remove group names and numbers from {field}.")

    check("--reason", reason)
    check("--seen", seen)
    if previous is None:
        return
    old = dict(_strings(json.loads((previous / "plan.json").read_bytes())))
    for field, text in _strings(study.plan):
        if field in _FILE_FIELDS or field == "choice_pattern" or re.fullmatch(r"models\.[^.]+\.model", field):
            continue
        if old.get(field) != text:
            check(f"plan.json {field}", text)

    for name, data in study.files.items():
        path = previous / name
        before = path.read_bytes() if path.is_file() else None
        if name == "plan.json" or data == before:
            continue
        added = _pieces(name, data)
        if before is not None:
            added -= _pieces(name, before)
        if any(group.search(text) and number(text) for text in added):
            raise Refusal("LEAK", f"Remove group counts from {name}.")
