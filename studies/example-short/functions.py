import re
from itertools import product
from math import sqrt
from statistics import NormalDist

from hypotrail.shorten import Ask, shorten
from hypotrail.study import NO_OTHER_TEXT, Counts, Decision, Sorting, Study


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
    forbidden = rules["never_hide_words"] + rules["never_hide_choices"] + study.plan["choices"]
    keeps = rules["keep_whole_sentence_if_it_says"]

    def contains(text: str, phrases: list[str]) -> bool:
        return any(re.search(rf"(?<!\w){re.escape(p)}(?!\w)", text, re.I) for p in phrases)

    allowed = [word for word in words if word and not contains(word, forbidden)
               and not (rules["never_hide_numbers"] and re.search(r"\d", word))]
    if not allowed:
        return message
    pattern = re.compile("|".join(map(re.escape, sorted(allowed, key=len, reverse=True))))

    def hide_sentence(sentence: str) -> str:
        if not pattern.search(sentence):
            return sentence
        if contains(sentence, keeps) and (contains(sentence, study.plan["choices"])
                                          or re.search(r"\d", sentence)):
            return sentence
        body = sentence.rstrip(".!? \t")
        parts = re.split(r"(?<=[,;:]) ", body)
        for i, part in enumerate(parts):
            if pattern.search(part):
                preserve = contains(part, forbidden) or re.search(r"\d", part)
                parts[i] = pattern.sub(lambda m: mark, part) if preserve else ""
        text = " ".join(filter(None, parts))
        if not parts[-1]:
            text = text.rstrip(",;:")
        if not parts[0]:
            text = re.sub(r"^(so|and|but|then)\b[ ,]*", "", text.lstrip(), flags=re.I)
            text = text[:1].upper() + text[1:]
        return text + sentence[len(body):] if any(c.isalnum() for c in text) else ""

    def hide_line(line: re.Match[str]) -> str:
        pieces = re.split(r"(?<=[.!?])(\s+)(?=\S)", line[0])
        kept: list[str] = []
        for i in range(0, len(pieces), 2):
            sentence = hide_sentence(pieces[i])
            if sentence:
                kept.append((pieces[i - 1] if kept else "") + sentence)
        return "".join(kept)

    shown = re.sub(r"[^\r\n]+", hide_line, message)
    if not shown.strip():
        return NO_OTHER_TEXT
    return re.sub(f"(?:{re.escape(mark)})+", lambda m: mark, shown)


def measure(study: Study, message: str, ask: Ask, namer_only: bool = False) -> Sorting:
    if study.shorten:
        return shorten(study, message, ask)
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
    return Sorting(shown, blind, label[study.plan["answer_key"]["sorter"]], confidence=label.get("confidence"))


def decide(study: Study, groups: dict[str, Counts], look: int, *, interval_only: bool = False) -> Decision:
    plan = study.plan
    comparison = plan["comparisons"][0]
    estimates = []
    disagreements = sample = 0
    for name in (comparison["x"], comparison["y"]):
        g = groups[name]
        disagreements += g.added + g.missed
        if look == 1 and not study.sorting:
            n = plan["hand_labels"]["first"][name]
            sample += n
            q = g.model_wrong / g.readable
            c = q - (g.added - g.missed) / n
            a, m = (g.added + 1) / (n + 2), (g.missed + 1) / (n + 2)
            v = q * (1 - q) / g.readable + (a + m - (a - m) ** 2) / n
        else:
            wrong = g.sorting["main_wrong"] if study.sorting else g.hand_wrong
            c = wrong / g.readable
            u0 = (wrong + 1) / (g.readable + 2)
            v = u0 * (1 - u0) / (g.readable + 2)
        r = g.readable / g.planned
        # Sensitivity needs only the endpoints, not the grid for the priors.
        losses = (0, g.lost) if interval_only else range(g.lost + 1)
        estimates.append([
            (r * c + (1 - r) * u, r * r * v + r * (1 - r) * (c - u) ** 2 / g.planned)
            for u in (k / max(1, g.lost) for k in losses)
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
    if look == 1 and not study.sorting and (low <= 0 or disagreements / sample > study.limit("disagreement")):
        outcome = "sort_more"
    elif low <= 0:
        outcome = "not_found"

    if interval_only:
        return Decision(look, outcome, low, high, gaps, disagreements, {})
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
