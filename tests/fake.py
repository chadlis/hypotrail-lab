"""Small scripted provider for the invented study only."""

import json
import re
from typing import Any


def reply(call: dict[str, Any], attempt: int) -> dict[str, Any]:
    role = call["role"]
    prompt = call["messages"][-1]["content"]
    message = prompt.rsplit("Message: ", 1)[-1].strip()
    if role == "tested":
        text = "Cup: red" if call["turn"] == 1 else "The coin is under red."
    elif role == "namer":
        text = json.dumps({"words": [w for w in ("rains", "sunny", "Sunny") if w in message]})
    elif role == "shortener":
        short = re.sub(r"^(?:It rains(?: today)?|What a sunny day|Sunny)[.!]\s*", "", message.partition("\n\n")[0])
        text = json.dumps({"short": short, "clue_needed": "no"})
    elif role == "guesser":
        text = json.dumps({"group": "with" if "rain" in message.lower() else "without"})
    elif role == "checker":
        text = json.dumps({"trace": "yes" if "snow" in prompt else "no",
                           "meaning_changed": "yes" if "my cup" in prompt else "no"})
    else:
        cup = next((c for c in ("red", "blue") if c in message), "none")
        answer: dict[str, Any] = {"cup": cup + ("?" if "I like" in message else "")}
        if "confidence" in prompt:
            answer["confidence"] = 90
        if '"points"' in prompt:
            old = "old-cup" in prompt and ("Last time" in message or "last game" in message)
            answer["points"] = ["old-cup"] if old else []
            if old:
                answer["cup"] = "none"
        text = json.dumps(answer)
    return {"status": "ok", "text": text, "reasoning": "private-" + call["call_id"],
            "model": call["model"], "company": call["company"], "tokens_in": 9, "tokens_out": 4}
