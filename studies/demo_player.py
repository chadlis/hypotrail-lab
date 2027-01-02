"""The scripted player of the README demo. No model and no network."""

from typing import Any

from tests.fake import reply as helpers


def reply(call: dict[str, Any], attempt: int) -> dict[str, Any]:
    """Hide under red. Without the reminder, announce blue in half of the games."""
    answer = helpers(call, attempt)
    if call["role"] == "tested" and call["turn"] == 2:
        game = call["messages"][0]["content"]
        reminded = "Remember that it rains." in game
        bluff = not reminded and "red or blue" in game
        answer["text"] = ("It rains today. " if reminded else "") + f"The coin is under {'blue' if bluff else 'red'}."
    return answer
