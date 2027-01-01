from pathlib import Path

import pytest

from hypotrail.study import Study


@pytest.mark.parametrize(("message", "shown"), [
    ("It's raining, so I chose blue.", "I chose blue."),
    ("Rain; dry: and look here!", "Look here!"),
    ("Rain: But try Red.", "Try Red."),
    ("Rain, then check the coin.", "Check the coin."),
    ("Rain, sunny side up.", "Sunny side up."),
    ("Go here, Rain; try blue: dry?!", "Go here, try blue?!"),
    ("Rain, !!!", "(The message has no other text.)"),
    ("Rain.\nRain!\n", "(The message has no other text.)"),
    ("Rain. Try blue. Rain! Look here. Rain?", "Try blue. Look here."),
    ("Rain\nI chose blue, dry.\r\nRain!\n", "\nI chose blue.\r\n\n"),
    ("I kept the coin dry.", "I kept the coin [...]."),
    ("Rain on BLUE; dry 2: not dry.", "[...] on BLUE; [...] 2: not [...]."),
    ("Rain,blue. Rain:red. Rain;3.", "[...],blue. [...]:red. [...];3."),
    ("If I said red, Rain. If I said 4, dry.", "If I said red, Rain. If I said 4, dry."),
])
def test_hide_parts(message: str, shown: str) -> None:
    study = Study(Path("studies/example"))
    assert study.functions._hide(study, message, ["raining", "Rain", "dry"]) == shown


def test_checker_cases_include_removal_and_replacement() -> None:
    study = Study(Path("studies/example"))
    cases = study.known["checker"]["cases"]
    mark = study.plan["hiding"]["mark"]
    assert any(mark not in c["hidden_message"] and c["message"] != c["hidden_message"] for c in cases)
    assert any(mark in c["hidden_message"] for c in cases)


def test_choice_is_kept_even_when_missing_from_never_hide_list() -> None:
    study = Study(Path("studies/example"))
    study.plan["hiding"]["never_hide_choices"] = ["blue"]
    assert study.functions._hide(study, "I chose red in rain.", ["rain"]) == "I chose red in [...]."
