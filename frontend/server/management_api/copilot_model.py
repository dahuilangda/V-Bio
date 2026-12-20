"""Model channel of the Copilot: planner rounds as forced tool calls, answers as plain text."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional

import requests

PLANNER_TOOL = "submit_plan"
DEFAULT_INPUT_TOKENS = 1_048_576
DEFAULT_OUTPUT_TOKENS = 32_768
ASCII_CHARS_PER_TOKEN = 3.5
WIDE_CHARS_PER_TOKEN = 1.3
IMAGE_TOKENS = 1_500
CONTEXT_SHARE = 0.75
GATEWAY_ATTEMPTS = 3
RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
HARNESS_CONTINUE = "Continue."


class ModelServiceError(RuntimeError):
    """The model endpoint refused the request or stayed unreachable."""


class ModelOutputError(RuntimeError):
    """The model endpoint answered without a usable payload."""


@dataclass(frozen=True)
class ModelLimits:
    input_tokens: int = DEFAULT_INPUT_TOKENS
    output_tokens: int = DEFAULT_OUTPUT_TOKENS
    vision: bool = True

    @property
    def context_tokens(self) -> int:
        return max(1, int((self.input_tokens - self.output_tokens) * CONTEXT_SHARE))


@dataclass(frozen=True)
class ModelReply:
    text: str
    usage: Dict[str, Any]


def estimate_tokens(text: str) -> int:
    """Token estimate that stays on the safe side for both ASCII and CJK text."""
    if not text:
        return 0
    wide = sum(1 for char in text if ord(char) > 0x2E7F)
    return int((len(text) - wide) / ASCII_CHARS_PER_TOKEN + wide / WIDE_CHARS_PER_TOKEN) + 1


def extract_text_content(content: Any) -> str:
    """Text of a chat message whose content is a string or a list of parts."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                for key in ("text", "content"):
                    if isinstance(item.get(key), str):
                        parts.append(str(item[key]))
        return "\n".join(part.strip() for part in parts if part.strip()).strip()
    return ""


def _tool_call(call_id: str, arguments: str, tool: str) -> Dict[str, Any]:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [{"id": call_id, "type": "function", "function": {"name": tool, "arguments": arguments}}],
    }


def _tool_response(call_id: str, text: str) -> Dict[str, Any]:
    return {"role": "tool", "tool_call_id": call_id, "content": text}


def _user_message(message: Mapping[str, Any]) -> Dict[str, Any]:
    text = str(message.get("content") or "")
    images = [str(url) for url in (message.get("images") or []) if str(url)]
    if not images:
        return {"role": "user", "content": text}
    return {
        "role": "user",
        "content": [
            {"type": "text", "text": text},
            *({"type": "image_url", "image_url": {"url": url}} for url in images),
        ],
    }


def render_transcript(messages: List[Mapping[str, Any]], *, tool: str = PLANNER_TOOL) -> List[Dict[str, Any]]:
    """The conversation as chat templates expect it: the system prompt, then each planner round as a tool call the harness answers."""
    rendered: List[Dict[str, Any]] = []
    system: List[str] = []
    call_id: Optional[str] = None
    notes: List[str] = []

    def answer() -> None:
        nonlocal call_id, notes
        if call_id is not None:
            rendered.append(_tool_response(call_id, "\n\n".join(notes) or HARNESS_CONTINUE))
        call_id, notes = None, []

    for index, message in enumerate(messages):
        role = str(message.get("role") or "user").strip()
        text = str(message.get("content") or "").strip()
        if role == "system":
            if not text:
                continue
            if not rendered and call_id is None:
                system.append(text)
                continue
            if call_id is None:
                call_id = f"round_{index}"
                rendered.append(_tool_call(call_id, "", tool))
            notes.append(text)
            continue
        answer()
        if role == "assistant":
            if text:
                call_id = f"round_{index}"
                rendered.append(_tool_call(call_id, text, tool))
        elif role == "user":
            rendered.append(_user_message(message))
    answer()
    if system:
        rendered.insert(0, {"role": "system", "content": "\n\n".join(system)})
    return rendered


def schema_tokens(schema: Mapping[str, Any] | None) -> int:
    return estimate_tokens(json.dumps(schema, ensure_ascii=False, separators=(",", ":"))) + 64 if schema else 0


def transcript_tokens(rendered: List[Mapping[str, Any]]) -> int:
    total = 0
    for message in rendered:
        content = message.get("content")
        if isinstance(content, list):
            for part in content:
                if part.get("type") == "image_url":
                    total += IMAGE_TOKENS
                else:
                    total += estimate_tokens(str(part.get("text") or ""))
        else:
            total += estimate_tokens(str(content or ""))
        for call in message.get("tool_calls") or []:
            total += estimate_tokens(str((call.get("function") or {}).get("arguments") or ""))
    return total


class ModelChannel:
    """One OpenAI-compatible chat endpoint, called within the limits it publishes for its model."""

    def __init__(
        self,
        *,
        api_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float,
        session: Any,
        logger: Any,
        enable_thinking: bool = False,
        limits: Optional[ModelLimits] = None,
    ) -> None:
        self._api_url = api_url.rstrip("/")
        self._api_key = api_key.strip()
        self._model = model.strip()
        self._timeout = float(timeout_seconds)
        self._session = session
        self._logger = logger
        self._enable_thinking = bool(enable_thinking)
        self._defaults = limits or ModelLimits()
        self._limits = self._defaults

    @property
    def limits(self) -> ModelLimits:
        return self._limits

    def configure(self, *, api_url: str, api_key: str, model: str) -> None:
        if (api_url.strip().rstrip("/"), model.strip()) != (self._api_url, self._model):
            self._limits = self._defaults
        self._api_url = api_url.strip().rstrip("/")
        self._api_key = api_key.strip()
        self._model = model.strip()

    def refresh_limits(self) -> ModelLimits:
        """Limits the endpoint publishes for the configured model; the current ones when it publishes none."""
        base = self._api_url[: -len("/chat/completions")] if self._api_url.endswith("/chat/completions") else self._api_url
        try:
            response = self._session.get(f"{base}/model/info", headers=self._headers(), timeout=min(self._timeout, 10.0))
            data = response.json().get("data") if response.ok else None
        except (requests.RequestException, AttributeError, ValueError, TypeError) as exc:
            self._logger.warning("Copilot model limits unavailable from the endpoint (%s); keeping %s", type(exc).__name__, self._limits)
            return self._limits
        for entry in data if isinstance(data, list) else []:
            if not isinstance(entry, dict) or str(entry.get("model_name") or "") != self._model:
                continue
            info = entry.get("model_info") if isinstance(entry.get("model_info"), dict) else {}
            self._limits = ModelLimits(
                input_tokens=_positive(info.get("max_input_tokens"), self._limits.input_tokens),
                output_tokens=_positive(info.get("max_output_tokens"), self._limits.output_tokens),
                vision=info.get("supports_vision") is True if "supports_vision" in info else self._limits.vision,
            )
            return self._limits
        return self._limits

    def submit(self, messages: List[Mapping[str, Any]], schema: Mapping[str, Any], *, tool: str = PLANNER_TOOL) -> ModelReply:
        """One planning round: the model is bound to call ``tool`` with ``schema`` as its arguments."""
        transcript = render_transcript(messages, tool=tool)
        self._guard_budget(transcript, schema)
        body = {
            "model": self._model,
            "messages": transcript,
            "max_tokens": self._limits.output_tokens,
            "temperature": 0,
            "chat_template_kwargs": {"enable_thinking": self._enable_thinking},
            "tools": [{"type": "function", "function": {"name": tool, "description": "Submit one planning round.", "parameters": schema}}],
            "tool_choice": {"type": "function", "function": {"name": tool}},
        }
        message, finish_reason, usage = self._request(body)
        calls = message.get("tool_calls") if isinstance(message.get("tool_calls"), list) else []
        if calls:
            function = (calls[0].get("function") if isinstance(calls[0], dict) else None) or {}
            arguments = function.get("arguments")
            text = arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False)
        else:
            text = extract_text_content(message.get("content"))
        if finish_reason == "length":
            raise ModelOutputError("model output truncated by token limit (finish_reason=length)")
        if not text.strip():
            raise ModelOutputError("vbio model returned an empty structured response.")
        return ModelReply(text=text, usage=usage)

    def complete(self, messages: List[Mapping[str, Any]], *, max_tokens: int) -> ModelReply:
        """A plain text completion over a system-and-user conversation."""
        conversation = [_user_message(message) if str(message.get("role")) == "user" else dict(message) for message in messages]
        self._guard_budget(conversation)
        body = {
            "model": self._model,
            "messages": conversation,
            "max_tokens": min(max_tokens, self._limits.output_tokens),
            "temperature": 0,
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {"type": "text"},
        }
        message, finish_reason, usage = self._request(body)
        return ModelReply(text=extract_text_content(message.get("content")), usage=usage)

    def _guard_budget(self, conversation: List[Mapping[str, Any]], schema: Mapping[str, Any] | None = None) -> None:
        tokens = transcript_tokens(conversation) + schema_tokens(schema)
        if tokens > self._limits.context_tokens:
            raise ValueError(f"vbio context needs about {tokens} tokens; the model leaves room for {self._limits.context_tokens}.")

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _request(self, body: Dict[str, Any]) -> tuple[Dict[str, Any], str, Dict[str, Any]]:
        response = None
        for attempt in range(GATEWAY_ATTEMPTS):
            response = self._session.post(self._api_url, headers=self._headers(), json=body, timeout=self._timeout)
            if response.ok:
                break
            status = int(getattr(response, "status_code", 0) or 0)
            if status not in RETRYABLE_STATUS or attempt == GATEWAY_ATTEMPTS - 1:
                self._logger.error(
                    "Copilot model endpoint returned HTTP %s: %s",
                    status,
                    str(getattr(response, "text", "") or "")[:1000],
                )
                raise ModelServiceError(f"vbio model endpoint returned HTTP {status}.")
            delay = _retry_delay(response, attempt)
            self._logger.warning("Copilot model endpoint returned %s (attempt %d); retrying in %.1fs", status, attempt + 1, delay)
            time.sleep(delay)
        try:
            payload = response.json()
        except (TypeError, ValueError) as exc:
            raise ModelServiceError("vbio model endpoint returned an unreadable response.") from exc
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ModelOutputError("vbio model returned no planner choice.")
        choice = choices[0]
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        return message, str(choice.get("finish_reason") or "").strip().lower(), usage


def _positive(value: Any, fallback: int) -> int:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else fallback


def _retry_delay(response: Any, attempt: int) -> float:
    try:
        return min(8.0, float(response.headers.get("Retry-After", "")))
    except (AttributeError, KeyError, TypeError, ValueError):
        return 1.0 * (attempt + 1)
