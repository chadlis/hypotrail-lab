"""Guard blind study changes and check all material leaving the closed folder."""

import csv
import hashlib
import io
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from .study import Json, Refusal, Study

_FILE_FIELDS = {
    "texts.step1", "texts.step2", "texts.layouts", "known_cases", "rule_check",
    "instructions.rule", "instructions.namer", "instructions.checker", "instructions.sorter",
    "instructions.shortener", "instructions.guesser",
    "looks.simulation.script", "looks.simulation.result",
    "method.asks_for", "by_hand[].proof.file",
}
_REFERENCES = {"preparation[].where", "by_hand[].files[]"}
_NUMBER = re.compile(
    r"\d+|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|"
    r"fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|"
    r"ninety|hundred|thousand|million|billion|trillion)\b", re.I,
)


def _strings(value: object, field: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield field, value
    elif isinstance(value, dict):
        for key, child in value.items():
            yield f"{field}.<key>", key
            yield from _strings(child, f"{field}.{key}" if field else key)
    elif isinstance(value, list):
        for child in value:
            yield from _strings(child, f"{field}[]")


def check_files(study: Study) -> None:
    named = {v for k, v in _strings(study.plan)
             if k in _FILE_FIELDS or (k in _REFERENCES and not v.startswith("plan:"))}
    extra = sorted(study.files.keys() - named - {"plan.json", "functions.py"})
    if extra:
        names = ["[private file name]" if _private_name(name) else name for name in extra]
        raise Refusal("FILE_NOT_LISTED", "Unlisted files: " + ", ".join(names))


def _pieces(name: str, data: bytes) -> Counter[str]:
    if name.endswith(".json"):
        try:
            return Counter(text for _, text in _strings(json.loads(data)))
        except json.JSONDecodeError:
            pass  # A simulation output may just be plain text.
    return Counter(data.decode().splitlines())


def check_blind(study: Study, previous: Path | None = None, **options: str) -> None:
    groups = sorted(study.groups, key=len, reverse=True)
    group = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, groups)) + ")", re.I)

    def terms(text: str) -> tuple[bool, Counter[str]]:
        numbers = _NUMBER.findall(unicodedata.normalize("NFKC", text))
        return bool(group.search(text)), Counter(map(str.casefold, numbers))

    def check(field: str, text: str) -> None:
        if any(terms(text)):
            raise Refusal("LEAK", f"Remove group names and numbers from {field}.")

    for option, text in options.items():
        if option == "by" and any(text == model["model"] for model in study.plan["models"].values()):
            continue
        check(f"--{option}", text)
    if previous is None:
        return
    plan = json.loads((previous / "plan.json").read_bytes())
    if study.plan["earlier_study"] != plan["earlier_study"]:
        raise Refusal("LEAK", "Keep plan.json earlier_study unchanged until the final report.")
    # Reordering a list adds no text. A second occurrence still counts as new.
    old = Counter(_strings(plan))
    for field, text in Counter(_strings(study.plan)) - old:
        if (field in _FILE_FIELDS or field in _REFERENCES or field == "choice_pattern"
                or re.fullmatch(r"models\.[^.]+\.model", field)):
            continue
        check(f"plan.json {field}", text)

    for name, data in study.files.items():
        path = previous / name
        before = path.read_bytes() if path.is_file() else None
        if name == "plan.json" or data == before:
            continue
        if before is None and (all(terms(name)) or all(terms(name.replace("_", " ")))):
            raise Refusal("LEAK", "Remove group counts from the new file path.")
        prior = _pieces(name, before) if before is not None else Counter()
        current = _pieces(name, data)
        # Each removed number can account for one occurrence in a correction.
        removed_numbers: Counter[str] = Counter()
        added_numbers: Counter[str] = Counter()
        for text in (prior - current).elements():
            removed_numbers.update(terms(text)[1])
        for text in (current - prior).elements():
            named, numbers = terms(text)
            if named:
                added_numbers.update(numbers)
        if added_numbers - removed_numbers:
            scan(name, b"")
            raise Refusal("LEAK", f"Remove group counts from {name}.")


_CREDENTIAL = re.compile(
    rb"""(?ix)
    -----BEGIN\s+(?:[\w-]+\s+)*PRIVATE\s+KEY
    | (?<![a-z0-9])(?:sk[-_]|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|AIza|hf_)[a-z0-9_-]{6,}
    | eyJ[a-z0-9_-]+\.[a-z0-9_-]+\.[a-z0-9_-]+
    | (?<![a-z0-9])(?:api[ _-]?key|password|passwd|secret|access[ _-]?token|private[ _-]?key)
       ["']?\s*[:=]\s*["']?[^\s"']+
    | \bbearer\s+[^\s"']+
    | ://[^/\s:]+:[^/\s]+@
    """
)
_EMAIL = re.compile(rb"(?i)(?<![a-z0-9._%+-])[a-z0-9._%+-]+@((?:[a-z0-9-]+\.)+[a-z]{2,})\b")
_RESERVED = {b"example.com", b"example.org", b"example.net"}
_SENSITIVE_NAME = re.compile(
    r"(?i)(?:^|[/. _-])(?:\.env\b|id_(?:rsa|ed25519)|secrets?\b|password|api[-_]?key|private[-_]?key)"
    r"|\.(?:pem|key)$"
)
_END = re.compile(rb"""[\s"']""")


def _matches(data: bytes, remote: bool = False) -> Iterator[bytes]:
    for pattern in (_CREDENTIAL, _EMAIL):
        if pattern is _EMAIL and (remote or b"@" not in data):
            continue
        for match in pattern.finditer(data):
            if pattern is _EMAIL and match[1].lower() in _RESERVED:
                continue
            end = _END.search(data, match.end())
            yield data[match.start():end.start() if end else len(data)]


def _private_name(name: str) -> bool:
    return bool(_SENSITIVE_NAME.search(name)) or any(_matches(name.encode()))


def scan(name: str, data: bytes, *, remote: bool = False) -> None:
    if _private_name(name):
        raise Refusal("SECRET", "Possible credential in a file name.")
    if any(_matches(data, remote)):
        raise Refusal("SECRET", f"Possible credential in {name}.")


def _reviewable_text(name: str, data: bytes) -> Iterator[tuple[str, str]]:
    """Only answers and prompt text can be accepted. Always scan the remaining fields."""
    if name == "table.csv":
        for fields in csv.DictReader(io.StringIO(data.decode(), newline="")):
            shown = fields.pop("shown", "")
            scan(name, json.dumps(fields).encode())
            yield fields["record_id"], shown
    else:
        for line in data.splitlines():
            row = json.loads(line)
            texts = [row.pop("text", ""), row.pop("reasoning", "")]
            for field in ("messages", "sent"):
                messages = row.get(field, [])
                if isinstance(messages, dict):
                    messages = messages.get("messages", [])
                texts.extend(message.pop("content", "") for message in messages)
            scan(name, json.dumps(row).encode())
            for text in texts:
                if text:
                    yield row["call_id"], text


def check_answers(files: dict[str, bytes], salt: bytes, accepted: set[str]) -> None:
    locations: dict[str, set[tuple[str, str]]] = {}
    for name in ("calls.jsonl", "table.csv"):
        for key, text in _reviewable_text(name, files.get(name, b"")):
            for words in _matches(text.encode()):
                fingerprint = hashlib.sha256(salt + words).hexdigest()[:16]
                locations.setdefault(fingerprint, set()).add((name, key))
    if accepted - locations.keys():
        raise Refusal("BAD_ARGUMENT", "An accepted fingerprint does not match this release.")
    found = []
    for fingerprint in sorted(locations.keys() - accepted):
        places: list[Json] = [{"file": name, "call_id" if name == "calls.jsonl" else "record_id": key}
                              for name, key in sorted(locations[fingerprint])]
        found.append({"fingerprint": fingerprint, "places": places})
    if found:
        raise Refusal("SECRET", "Review the indicated calls and records in the closed folder.", {"found": found})
