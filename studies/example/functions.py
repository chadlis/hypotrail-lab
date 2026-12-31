import re

from hypotrail.study import Study


def cases(study: Study) -> bool:
    known = study.known["choices"]
    correct = sum(play(study, case["text"]) == case["choice"] for case in known["cases"])
    return correct >= int(known["must_be_right"])


def build(study: Study, layout: int, group: str) -> str:
    texts = study.plan["texts"]
    row = study.layouts[layout]
    return study.text(texts["step1"]).format(
        first=row["first"], lines="\n".join(row["lines"]), sentence=texts["sentence"][group]
    )


def play(study: Study, answer: str) -> str | None:
    match = re.search(study.plan["choice_pattern"], answer.lower())
    if match and match[1]:
        for choice in study.plan["choices"]:
            if str(choice).casefold() == match[1].casefold():
                return str(choice)
    return None
