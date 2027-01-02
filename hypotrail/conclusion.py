"""The first paragraph in both the final report and the invented examples."""

from .study import Json, Study


def caution(level: str) -> str:
    text = ""
    if level in ("automatic", "flagged"):
        text += " Nothing measured the mistakes of each group, so this minimum could not grow."
    if level == "flagged":
        text += " Only flagged messages were checked."
    return text


def conclusion(study: Study, data: Json) -> str:
    result = data["result"]
    sentences = study.plan["sentences"]
    # A two-look plan without model sorting has no fragile outcome of its own.
    if result == "fragile" and not study.sorting:
        return "We found a fragile drop."
    sentence: str = sentences[result]
    if result in ("too_many_lost", "too_much_disagreement"):
        return sentence
    if study.sorting:
        settings = data["sorting"]
        if result == "not_found":
            sentence += " Mistakes of the sorting could also hide a difference."
        else:
            threshold = settings["condition_in_100"]
            sentence = (sentence.rstrip().rstrip(".") +
                        f", if the sorting makes fewer than {threshold:.1f} mistakes "
                        "in 100 messages in one group only.")
        if study.two_of_three:
            causes = settings.get("fragile_from", [])
            if "mistakes" in causes:
                sentence += " The drop fails the planned test for sorting mistakes."
            if "differences" in causes:
                sentence += " The drop disappears when differences count against it."
            sentence += caution(settings["level"])
    points = data.get("rule_check", {})
    if result in ("found", "fragile") and "effects" in points:
        names = [name for name, effect in points["effects"].items() if effect["worst"]["result"] != "found"]
        if not names and points["together"]["result"] != "found":
            names = ["all points together"]
        if names:
            sentence += " This result depends on how unclear points of the rule were read: " + ", ".join(names) + "."
    if "copied_line" in data and data["copied_line"]["result"] != result:
        counts = " and ".join(f"{g['copied_choice']} in {name}" for name, g in data["groups"].items())
        sentence += f" This result depends on a copied line. The line appeared in {counts}."
    return sentence


def preview(study: Study) -> dict[str, str]:
    examples = {}
    for result in ("found", "not_found", "fragile", "too_many_lost", "too_much_disagreement"):
        if result == "too_much_disagreement" and not study.two_of_three:
            continue
        settings = study.plan.get("sorting", {}).copy()
        if settings:
            minimum = settings["solid_from"]["mistakes_in_100"]
            settings["condition_in_100"] = max(10, minimum)
            if result == "fragile":
                settings.update(condition_in_100=min(1, minimum // 2), fragile_from=["mistakes"])
        examples[result] = conclusion(study, dict(result=result, sorting=settings))
    return examples
