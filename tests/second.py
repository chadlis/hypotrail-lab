"""Test-only stand-in for an independently written second program."""

import argparse
import json
from dataclasses import dataclass, replace
from math import sqrt
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Group:
    planned: int
    size: int
    wrong: int
    correction: tuple[float, float] | None = None

    def extremes(self) -> list[tuple[float, float]]:
        r = self.size / self.planned
        if self.correction is None:
            c = self.wrong / self.size
            u0 = (self.wrong + 1) / (self.size + 2)
            v = u0 * (1 - u0) / (self.size + 2)
        else:
            c, v = self.correction
        return [(r * c + (1 - r) * u, r**2 * v + r * (1 - r) * (c - u)**2 / self.planned)
                for u in (0, 1)]


def interval(first: Group, second: Group, z: float) -> tuple[float, float]:
    ends = []
    for (x, vx), (y, vy) in zip(first.extremes(), reversed(second.extremes())):
        margin = z * sqrt(vx + vy)
        ends.extend([x - y - margin, x - y + margin])
    return min(ends), max(ends)


def fewest(first: Group, second: Group, z: float) -> int:
    for n in range(1, min(first.wrong, second.size - second.wrong) + 1):
        if (interval(replace(first, wrong=first.wrong - n), second, z)[0] <= 0
                or interval(first, replace(second, wrong=second.wrong + n), z)[0] <= 0):
            return n
    raise ValueError("The drop survived removing all wrong messages.")


def majority(values: list[str], fallback: str) -> str | None:
    if len(set(values)) == 3:
        return fallback
    return next((v for v in values if values.count(v) >= 2), None)


def calculate(closed: Path, study: Path, look: int) -> dict[str, object]:
    def rows(name: str) -> list[dict[str, Any]]:
        return [json.loads(line) for line in (closed / name).read_text().splitlines()]

    plan = json.loads((study / "plan.json").read_text())
    comparison = plan["comparisons"][0]
    question = next(q for q in plan["questions"] if q["name"] == comparison["question"])
    choices = set(plan["choices"]) - {r["value"] for r in question["results"] if "hint_of" in r}
    records = rows("records.jsonl")
    run = max(r["run"] for r in records)
    results = {r["record_id"]: r for r in rows("results.jsonl") if r["run"] == run}
    checks = rows("labels.jsonl") if (closed / "labels.jsonl").exists() else []
    latest = {r["record_id"]: r for r in checks if r["pass"] != "again"}
    labels = {k: r["value"] for k, r in latest.items() if look == 2 or r["pass"] == "first"}

    def wrong(key: str, value: str) -> bool:
        return value in choices and value != results[key]["chosen"]

    settings = plan.get("sorting", {})
    level = settings.get("level")
    voting = settings.get("answer") == "two_of_three"
    groups: list[Group] = []
    against: list[Group] = []
    disagreements = sample = 0
    for group in (comparison["x"], comparison["y"]):
        games = {r["record_id"] for r in records if r["run"] == run and r["group"] == group}
        if voting:
            read_count = errors = adverse = 0
            for key in games:
                row = results[key]
                if row["status"] != "ok" and row.get("lost_reason") != "sorting":
                    continue
                votes = {role: vote["value"] for role, vote in row["votes"].items() if vote}
                answer = majority(list(votes.values()), settings["if_three_differ"])
                if key in labels and (level == "all" or (level != "automatic" and row["flags"])):
                    answer = labels[key]
                if answer is None:
                    continue
                differ = ("sorter" in votes and "sorter_2" in votes
                          and wrong(key, votes["sorter"]) != wrong(key, votes["sorter_2"]))
                error = wrong(key, answer)
                read_count += 1
                errors += error
                adverse += group == comparison["y"] if differ else error
            groups.append(Group(len(games), read_count, errors))
            against.append(Group(len(games), read_count, adverse))
            continue

        read = {key for key in games if results[key]["status"] == "ok"}
        hand = {key for key in read & labels.keys() if wrong(key, labels[key])}
        size = len(read)
        if "sorting" in plan:
            checked = {k for k in read if level == "all" or (level != "automatic" and results[k]["flags"])}
            hand = (hand & checked) | {k for k in read - checked if wrong(k, results[k]["model_value"])}
        correction = None
        if look == 1 and "sorting" not in plan:
            model = {key for key in read if wrong(key, results[key]["model_value"])}
            n = plan["hand_labels"]["first"][group]
            added = len((model & labels.keys()) - hand)
            missed = len(hand - model)
            disagreements += added + missed
            sample += n
            q = len(model) / size
            c = q + (missed - added) / n
            a, m = (added + 1) / (n + 2), (missed + 1) / (n + 2)
            v = q * (1 - q) / size + (a + m - (a - m) ** 2) / n
            correction = c, v
        groups.append(Group(len(games), size, len(hand), correction))

    z = plan["looks"]["z"]
    low, high = interval(groups[0], groups[1], z)
    decision = "found" if low > 0 else "not_found"
    if look == 1 and "sorting" not in plan:
        limit = next(row["limit"] for row in plan["checks"] if row["name"] == "disagreement")
        if low <= 0 or disagreements / sample > limit:
            decision = "sort_more"
    result: dict[str, object] = {"look": look, "decision": decision, "low": low, "high": high}
    if voting:
        result["fewest"] = fewest(groups[0], groups[1], z) if decision == "found" else None
        result["against_low"] = interval(against[0], against[1], z)[0]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--closed", type=Path, required=True)
    parser.add_argument("--study", type=Path, required=True)
    parser.add_argument("--look", type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(calculate(args.closed, args.study, args.look)))
