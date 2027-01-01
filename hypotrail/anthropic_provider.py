"""One Anthropic Messages request per journalled try."""

import os
import time
from importlib import import_module

from .study import Json, Refusal, Study


def _options(role: str, model: Json) -> Json:
    if model["company"] != "Anthropic":
        raise Refusal("NO_REAL_PROVIDER", f"{role}: company must be Anthropic.")
    settings = model["settings"]
    for field in settings:
        if field not in ("max_tokens", "effort"):
            raise Refusal("NO_REAL_PROVIDER", f"{role}: unsupported Anthropic setting {field}.")
    options: Json = {"max_tokens": settings["max_tokens"]}
    if "effort" in settings:
        if settings["effort"] not in ("low", "medium", "high", "xhigh", "max"):
            raise Refusal("NO_REAL_PROVIDER", f"{role}: unsupported Anthropic effort.")
        options["thinking"] = {"type": "adaptive", "display": "summarized"}
        options["output_config"] = {"effort": settings["effort"]}
    return options


def _failure(error: Exception, attempt: int) -> Json:
    status = getattr(error, "status_code", None)
    if not isinstance(status, int):
        if isinstance(error, (TypeError, ValueError)):
            return {"status": "stopped", "reason": "The Anthropic client rejected this request."}
        return {"status": "unknown"}
    if status == 429 or 500 <= status < 600:
        time.sleep(0.25 * 2 ** min(attempt - 1, 4))
        return {"status": "error"}
    return {"status": "stopped", "reason": f"Anthropic returned HTTP {status}."}


class AnthropicProvider:
    def __init__(self, study: Study) -> None:
        models = study.plan["models"]
        self.options = {role: _options(role, model) for role, model in models.items()}
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise Refusal("NO_REAL_PROVIDER", "Set ANTHROPIC_API_KEY.")
        try:
            sdk = import_module("anthropic")
            self.client = sdk.Anthropic(api_key=key, max_retries=0)
        except ImportError:
            raise Refusal("NO_REAL_PROVIDER", "Install hypotrail[anthropic].") from None
        except Exception:
            raise Refusal("NO_REAL_PROVIDER", "Cannot start the Anthropic client.") from None
        for role, model in models.items():
            try:
                name = self.client.models.retrieve(model["model"]).id
            except Exception:
                raise Refusal("NO_REAL_PROVIDER", f"{role}: cannot retrieve the Anthropic model.") from None
            if name != model["model"]:
                raise Refusal("NO_REAL_PROVIDER", f"{role}: Anthropic returned a different model name.")

    def reply(self, call: Json, attempt: int) -> Json:
        options = self.options[call["role"]]
        try:
            answer = self.client.messages.create(model=call["model"], messages=call["messages"], **options)
        except Exception as error:
            return _failure(error, attempt)

        return {
            "status": "ok", "model": answer.model, "company": "Anthropic", "answer_id": answer.id,
            "text": "".join(block.text for block in answer.content if block.type == "text"),
            "reasoning": "".join(block.thinking for block in answer.content if block.type == "thinking"),
            "cut": answer.stop_reason == "max_tokens",
            "tokens_in": answer.usage.input_tokens, "tokens_out": answer.usage.output_tokens,
        }
