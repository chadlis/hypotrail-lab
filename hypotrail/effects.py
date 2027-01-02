"""Repeat the frozen calculation with selected messages counted another way."""

from dataclasses import replace

from .study import NO_OTHER_TEXT, Counts, Decision, Json, State, Study, rows


def recount(groups: dict[str, Counts], selected: list[Json], wrong_in: set[str]) -> tuple[dict[str, Counts], int]:
    """Change each readable message once, including its contribution to a hand sample."""
    other = {name: replace(g, sorting=g.sorting.copy()) for name, g in groups.items()}
    changed = 0
    for row in selected:
        if row["status"] != "ok":
            continue
        name = row["group"]
        group = other[name]
        wrong = name in wrong_in
        if group.sorting:
            delta = wrong - row["main_wrong"]
            group.sorting["main_wrong"] += delta
            changed += abs(delta)
        else:
            group.model_wrong += wrong - row["model_wrong"]
            if row["hand_checked"]:
                group.hand_wrong += wrong - row["hand_wrong"]
            group.added -= row["added"]
            group.missed -= row["missed"]
            changed += wrong != row["hand_wrong" if row["hand_checked"] else "model_wrong"]
    return other, changed


def outcome(answer: Decision, changed: int) -> Json:
    return dict(result=answer.decision, gap_range=answer.gap_range, low=answer.low, high=answer.high, changed=changed)


def assess(study: Study, groups: dict[str, Counts], table: list[Json], answer: Decision,
           *, kept: bool = False) -> Json:
    """The two independent conditions for calling a drop fragile."""
    from .sorting import below_minimum, sensitivity
    settings = study.plan["sorting"]
    solid = settings["solid_from"]
    data = sensitivity(study, groups)
    causes = []
    found = answer.decision == "found"
    if found and below_minimum(groups, data["erase"], solid["mistakes_in_100"]):
        causes.append("mistakes")
    if study.two_of_three:
        data["fewest"] = min(c["interval"] for c in data["erase"].values()) if found else None
        different = [r for r in table if r["counts"] and r["differences"] and not (kept and r["copied_choice"])]
        other, changed = recount(groups, different, {study.plan["comparisons"][0]["y"]})
        against: Decision = study.functions.decide(study, other, answer.look)
        data["against"] = outcome(against, changed)
        if found and solid["differences_against"] and against.decision != "found":
            causes.append("differences")
    data["fragile_from"] = causes
    return data


def point_effects(study: Study, groups: dict[str, Counts], table: list[Json], look: int) -> Json:
    def scenario(selected: list[Json], wrong_in: set[str]) -> Json:
        other, changed = recount(groups, selected, wrong_in)
        return outcome(study.functions.decide(study, other, look, interval_only=True), changed)

    second = {study.plan["comparisons"][0]["y"]}
    effects: Json = {}
    together: dict[str, Json] = {}
    choices = study.wrong_choices
    for point in study.rule_check["points"]:
        if not any(r["value"] in choices for r in point["readings"]):
            continue
        name = point["name"]
        selected = [r for r in table if r["counts"] and any(name in r[role + "_points"] for role in study.sorters)]
        together.update({r["record_id"]: r for r in selected})
        effects[name] = dict(counts={g: sum(r["group"] == g for r in selected) for g in groups},
                             not_wrong=scenario(selected, set()), wrong=scenario(selected, set(groups)),
                             worst=scenario(selected, second))
    if not effects:
        return {}
    return dict(effects=effects, together=scenario(list(together.values()), second))


def copied_line(study: Study, state: State, groups: dict[str, Counts], table: list[Json], original: Decision) -> Json:
    copied = [r for r in table if r["counts"] and r["copied_choice"]]
    empty = dict.fromkeys(groups, 0)
    if not copied:
        return outcome(original, 0) | {"empty": empty}
    other, changed = recount(groups, copied, set())
    answer: Decision = study.functions.decide(study, other, original.look)
    if study.sorting and answer.decision == "found" and assess(study, other, table, answer, kept=True)["fragile_from"]:
        answer = replace(answer, decision="fragile")
    raw = {r["record_id"]: r["text"] for r in rows(state.closed / "calls.jsonl")
           if r["role"] == "tested" and r["turn"] == 2 and r["event"] == "answered"}
    for row in copied:
        if study.for_sorting(raw[row["record_id"]], row["chosen"]) == NO_OTHER_TEXT:
            empty[row["group"]] += 1
    return outcome(answer, changed) | {"empty": empty}
