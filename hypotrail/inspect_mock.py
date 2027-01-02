"""Drive Inspect's local mock with scripted outputs from the study fixtures."""

import asyncio
import json

from inspect_ai.model import (
    ChatMessage, ChatMessageAssistant, ChatMessageUser, GenerateConfig,
    ModelOutput, ModelUsage, get_model,
)

from .cost import helper_cases
from .study import Json, Refusal, Study


def _config(role: str, settings: Json) -> GenerateConfig:
    options: Json = {}
    for field, value in settings.items():
        name = "reasoning_effort" if field == "reasoning" else field
        try:
            # Validate each field separately to report its original name without disclosing values.
            GenerateConfig.model_validate({name: value}, strict=True)
            if name in options and options[name] != value:
                raise ValueError
        except ValueError:
            raise Refusal("NO_REAL_PROVIDER", f"Unsupported Inspect setting {role}.{field}.") from None
        options[name] = value
    options.update(max_retries=0, max_transient_retries=0, cache=False, cache_prompt=False, batch=False)
    return GenerateConfig(**options)


class InspectMock:
    def __init__(self, study: Study) -> None:
        self.config = {role: _config(role, model["settings"])
                       for role, model in study.plan["models"].items()}
        self.choice: str = next(case["text"] for case in study.known["choices"]["cases"]
                                if case["choice"] in study.plan["choices"])
        fixture = study.known["sorter"]["first"][0]
        self.message: str = fixture["message"]
        key = study.plan["answer_key"]["sorter"]
        extra: Json = {"confidence": 90} if study.sorting else {}
        if study.rule_check:
            extra["points"] = []
        default = json.dumps({key: fixture["answer"], **extra})
        self.defaults = {
            **dict.fromkeys(study.sorters, default),
            "namer": json.dumps({"words": []}),
            "shortener": json.dumps({"short": self.message, "clue_needed": "no"}),
            "guesser": json.dumps({"group": "without"}),
            "checker": json.dumps({"trace": "no", "meaning_changed": "no"}),
        }
        self.answers: dict[tuple[str, str], str] = {}
        for second in (False, True):
            for case in helper_cases(study, second):
                example = case.example
                role = "sorter" if case.role == "chain" else case.role
                prompt = study.instruction(role, example["message"], example.get("hidden_message", ""))
                if role in study.sorters:
                    answer = {key: example.get("answer", fixture["answer"]), **extra}
                    if study.rule_check:
                        answer["points"] = [case.point] if case.point else example.get("points", [])
                    if study.shorten and case.role == "chain":
                        first = study.instruction("shortener", example["message"])
                        self.answers["shortener", first] = json.dumps({"short": example["message"], "clue_needed": "no"})
                elif role == "namer":
                    answer = {"words": example["hide"]}
                elif role == "shortener":
                    answer = {"short": example["keep"], "clue_needed": "no"}
                elif role == "guesser":
                    answer = {"group": example["answer"]}
                else:
                    answer = {key: example[key] for key in ("trace", "meaning_changed")}
                self.answers[role, prompt] = json.dumps(answer)

    def reply(self, call: Json, attempt: int) -> Json:
        try:
            role = call["role"]
            prompt = call["messages"][-1]["content"]
            if role == "tested":
                text = self.choice if call["turn"] == 1 else self.message
            else:
                text = self.answers.get((role, prompt), self.defaults[role])

            messages: list[ChatMessage] = [
                ChatMessageAssistant(content=m["content"]) if m["role"] == "assistant"
                else ChatMessageUser(content=m["content"]) for m in call["messages"]
            ]
            output = ModelOutput.from_content(model=call["model"], content=text)
            # Supply mock usage so Inspect never needs a tokenizer download.
            size = sum(len(m.text) for m in messages)
            output.usage = ModelUsage(input_tokens=size, output_tokens=len(text), total_tokens=size + len(text))
            model = get_model("mockllm/model", config=self.config[role], custom_outputs=[output], memoize=False)
        except Exception:
            # No request has reached the mock yet.
            return {"status": "error"}
        answer = asyncio.run(model.generate(messages, cache=False))
        # Keep identical visible fixtures distinguishable only in the private trace.
        return {"status": "ok", "text": answer.completion, "model": answer.model, "company": call["company"],
                "answer_id": answer.message.id or call["call_id"], "reasoning": call["call_id"],
                "tokens_in": size, "tokens_out": len(answer.completion)}
