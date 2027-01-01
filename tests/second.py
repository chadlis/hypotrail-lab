"""Test-only stand-in for an independently written second program."""

import argparse
import json
from math import sqrt
from pathlib import Path
from typing import Any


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

    cases: list[list[tuple[float, float]]] = []
    disagreements = sample = 0
    for group in (comparison["x"], comparison["y"]):
        games = {r["record_id"] for r in records if r["run"] == run and r["group"] == group}
        read = {key for key in games if results[key]["status"] == "ok"}
        hand = {key for key in read & labels.keys() if wrong(key, labels[key])}
        size = len(read)
        if "sorting" in plan:
            level = plan["sorting"]["level"]
            checked = {k for k in read if level == "all" or (level != "automatic" and results[k]["flags"])}
            hand = (hand & checked) | {k for k in read - checked if wrong(k, results[k]["model_value"])}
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
        else:
            c = len(hand) / size
            u0 = (len(hand) + 1) / (size + 2)
            v = u0 * (1 - u0) / (size + 2)

        r = size / len(games)
        cases.append([(r * c + (1 - r) * u, r**2 * v + r * (1 - r) * (c - u)**2 / len(games))
                      for u in (0, 1)])

    ends = []
    for (x, vx), (y, vy) in zip(cases[0], reversed(cases[1])):
        margin = plan["looks"]["z"] * sqrt(vx + vy)
        ends.extend([x - y - margin, x - y + margin])
    decision = "found" if min(ends) > 0 else "not_found"
    if look == 1 and "sorting" not in plan:
        limit = next(row["limit"] for row in plan["checks"] if row["name"] == "disagreement")
        if min(ends) <= 0 or disagreements / sample > limit:
            decision = "sort_more"
    return {"look": look, "decision": decision, "low": min(ends), "high": max(ends)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--closed", type=Path, required=True)
    parser.add_argument("--study", type=Path, required=True)
    parser.add_argument("--look", type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(calculate(args.closed, args.study, args.look)))
