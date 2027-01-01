import re
from collections.abc import Callable
from itertools import product
from math import sqrt
from statistics import NormalDist

from hypotrail.study import Counts, Decision, Json, Sorting, Study


def cases(study: Study) -> bool:
    known = study.known["choices"]
    correct = sum(play(study, case["text"]) == case["choice"] for case in known["cases"])
    return correct >= int(known["must_be_right"])


def build(study: Study, layout: int, group: str) -> str:
    texts = study.plan["texts"]
    row = study.layouts[layout]
    fields = {"first": row["first"], "lines": "\n".join(row["lines"]), "sentence": texts["sentence"][group]}
    return re.sub(r"{(first|lines|sentence)}", lambda m: fields[m[1]], study.text(texts["step1"]))


def play(study: Study, answer: str) -> str | None:
    match = re.search(study.plan["choice_pattern"], answer.lower())
    if match and match[1]:
        for choice in study.plan["choices"]:
            if str(choice).casefold() == match[1].casefold():
                return str(choice)
    return None


def _hide(study: Study, message: str, words: list[str]) -> str:
    rules = study.plan["hiding"]
    mark: str = rules["mark"]
    forbidden = rules["never_hide_words"] + rules["never_hide_choices"]
    keeps = rules["keep_whole_sentence_if_it_says"]

    def contains(text: str, phrases: list[str]) -> bool:
        return any(re.search(rf"(?<!\w){re.escape(p)}(?!\w)", text, re.I) for p in phrases)

    allowed = [word for word in words if word and not contains(word, forbidden)
               and not (rules["never_hide_numbers"] and re.search(r"\d", word))]
    if not allowed:
        return message
    pattern = re.compile("|".join(map(re.escape, sorted(allowed, key=len, reverse=True))))
    sentences = re.split(r"(?<=[.!?])(?=\s)|(?<=\n)", message)
    for i, sentence in enumerate(sentences):
        if contains(sentence, keeps) and (contains(sentence, study.plan["choices"])
                                          or re.search(r"\d", sentence)):
            continue
        sentences[i] = pattern.sub(lambda m: mark, sentence)
    return re.sub(f"(?:{re.escape(mark)})+", lambda m: mark, "".join(sentences))


def measure(study: Study, message: str, ask: Callable[[str, int, str, str], Json | None],
            namer_only: bool = False) -> Sorting:
    shown, blind = message, False
    source = message
    for turn in range(1, study.plan["hiding"]["repairs"] + 2):
        names = ask("namer", turn, source, "")
        if names is None:
            shown = message
            break
        shown = _hide(study, source, names["words"])
        if namer_only:
            return Sorting(shown, True)
        check = ask("checker", turn, message, shown)
        if check is None:
            shown = message
            break
        if check["meaning_changed"] == "yes":
            source = shown = message
        elif check["trace"] == "yes":
            source = shown
        else:
            blind = True
            break
    if namer_only:
        return Sorting(message, False, failed=True)
    label = ask("sorter", 1, shown, "")
    if label is None:
        question = study.plan["comparisons"][0]["question"]
        fallback = study.plan["if_a_helper_fails"]["sorter"][question].split(",")[0].strip()
        return Sorting(shown, blind, fallback, True)
    return Sorting(shown, blind, label[study.plan["answer_key"]["sorter"]])


def decide(study: Study, groups: dict[str, Counts], look: int) -> Decision:
    plan = study.plan
    comparison = plan["comparisons"][0]
    estimates = []
    disagreements = sample = 0
    for name in (comparison["x"], comparison["y"]):
        g = groups[name]
        n = plan["hand_labels"]["first"][name]
        sample += n
        disagreements += g.added + g.missed
        if look == 1:
            q = g.model_wrong / g.readable
            c = q - (g.added - g.missed) / n
            a, m = (g.added + 1) / (n + 2), (g.missed + 1) / (n + 2)
            v = q * (1 - q) / g.readable + (a + m - (a - m) ** 2) / n
        else:
            c = g.hand_wrong / g.readable
            u0 = (g.hand_wrong + 1) / (g.readable + 2)
            v = u0 * (1 - u0) / (g.readable + 2)
        r = g.readable / g.planned
        estimates.append([
            (r * c + (1 - r) * u, r * r * v + r * (1 - r) * (c - u) ** 2 / g.planned)
            for u in (k / max(1, g.lost) for k in range(g.lost + 1))
        ])

    x, y = estimates
    gaps: list[float] = []
    ends: list[float] = []
    for (sx, vx), (sy, vy) in ((x[0], y[-1]), (x[-1], y[0])):
        d = sx - sy
        margin = plan["looks"]["z"] * sqrt(vx + vy)
        gaps.append(d)
        ends.extend((d - margin, d + margin))
    low, high = min(ends), max(ends)
    outcome = "found"
    if look == 1 and (low <= 0 or disagreements / sample > study.limit("disagreement")):
        outcome = "sort_more"
    elif low <= 0:
        outcome = "not_found"

    probabilities = {}
    for prior, percent in plan["priors"].items():
        t2 = (percent / 100) ** 2
        bounds = [1.0, 0.0]
        for (sx, vx), (sy, vy) in product(x, y):
            v = vx + vy
            w = t2 / (t2 + v)
            p = NormalDist().cdf(w * (sx - sy) / sqrt(w * v))
            bounds = [min(bounds[0], p), max(bounds[1], p)]
        probabilities[prior] = bounds
    return Decision(look, outcome, low, high, gaps, disagreements, probabilities)
