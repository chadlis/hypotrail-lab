"""One Anthropic Messages request per journalled try."""

import os
import time
from email.utils import parsedate_to_datetime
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


def _delay(error: Exception, attempt: int) -> float:
    headers = getattr(getattr(error, "response", None), "headers", {})
    value = headers.get("retry-after", "")
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        try:
            seconds = parsedate_to_datetime(value).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError):
            seconds = -1
    return min(seconds, 60) if seconds >= 0 else (5, 10, 20)[min(attempt - 1, 2)]


def _failure(error: Exception, attempt: int) -> Json:
    status = getattr(error, "status_code", None)
    if not isinstance(status, int):
        if isinstance(error, (TypeError, ValueError)):
            return {"status": "stopped", "reason": "The Anthropic client rejected this request."}
        return {"status": "unknown"}
    if status == 429 or 500 <= status < 600:
        time.sleep(_delay(error, attempt))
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
            except Exception as error:
                status = getattr(error, "status_code", None)
                why = f"HTTP {status}" if isinstance(status, int) else "no connection"
                raise Refusal("NO_REAL_PROVIDER", f"{role}: cannot retrieve the Anthropic model ({why}).") from None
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
