"""A client for the chat endpoint of a llama.cpp server.

Why a second backend exists: a four-billion-parameter model in bfloat16
through PyTorch ran at three seconds per benchmark item on some GitHub
runners and at thirty on others, because not every runner CPU has the
instructions that make bfloat16 arithmetic fast. A quantized GGUF model
served by llama.cpp uses integer arithmetic that every runner has, so its
speed is steady, and it fits larger models in 16 GB.

The server speaks the OpenAI chat API, so one request carries the
conversation and returns the answer with the log-probabilities of its first
token. Standard library only; the module imports without ``torch``.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

DEFAULT_ENDPOINT = "http://127.0.0.1:8080/v1/chat/completions"

#: How many of the most likely first tokens the server reports.
DEFAULT_TOP_LOGPROBS = 20

#: A first token that is one of these, or a beginning of one, counts as the
#: model starting that word. A tokenizer may split a word across tokens, and
#: the first piece is then the only one whose score is known before the model
#: has committed to the word.
_VERDICT_PREFIXES = {
    "clear": ("CLEAR", "C", "CL", "CLE", "CLEA"),
    "unclear": ("UNCLEAR", "U", "UN", "UNC", "UNCL", "UNCLE", "UNCLEA"),
}


class LlamaError(RuntimeError):
    """The server could not be reached, or answered with an error."""


def first_token_scores(body: dict[str, Any]) -> tuple[float, float] | None:
    """The log-probabilities of the first answer token starting CLEAR and UNCLEAR.

    Returns ``(clear, unclear)``, or ``None`` when the server reported no
    scores or when one of the two words is absent from the most likely
    tokens. A token that is only the beginning of a word counts for that
    word, which is what makes the score work when the tokenizer splits
    ``UNCLEAR`` into ``UN`` and ``CLEAR``.
    """
    try:
        first = body["choices"][0]["logprobs"]["content"][0]
    except (KeyError, IndexError, TypeError):
        return None
    best: dict[str, float | None] = {"clear": None, "unclear": None}
    for candidate in first.get("top_logprobs") or []:
        if not isinstance(candidate, dict):
            continue
        token = str(candidate.get("token", "")).strip().strip("*").upper()
        label = next((name for name, prefixes in _VERDICT_PREFIXES.items() if token in prefixes), None)
        if label is None:
            continue
        try:
            score = float(candidate["logprob"])
        except (KeyError, TypeError, ValueError):
            continue
        current = best[label]
        if current is None or score > current:
            best[label] = score
    if best["clear"] is None or best["unclear"] is None:
        return None
    return best["clear"], best["unclear"]


class LlamaClient:
    """One model, served by llama.cpp, asked one conversation at a time."""

    def __init__(
        self,
        endpoint: str = DEFAULT_ENDPOINT,
        model: str = "",
        *,
        timeout: float = 900.0,
        cache_prompt: bool = False,
        top_logprobs: int = DEFAULT_TOP_LOGPROBS,
    ) -> None:
        self.endpoint = endpoint
        self.model = model
        self.timeout = timeout
        self.cache_prompt = cache_prompt
        self.top_logprobs = top_logprobs

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int,
        thinking: bool = False,
        logprobs: bool = False,
    ) -> dict[str, Any]:
        """Send one conversation and return the server's parsed answer."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0,
            "seed": 0,
            # Re-using the cached prefix is faster and can move a logit in the
            # last decimal; a measurement keeps every request independent.
            "cache_prompt": self.cache_prompt,
            "chat_template_kwargs": {"enable_thinking": thinking},
        }
        if logprobs:
            payload["logprobs"] = True
            payload["top_logprobs"] = self.top_logprobs
        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310 - a loopback URL
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace").strip()[:600]
            raise LlamaError(f"the server answered {error.code}: {detail}") from error
        except urllib.error.URLError as error:
            raise LlamaError(f"the server at {self.endpoint} could not be reached: {error.reason}") from error
        except json.JSONDecodeError as error:
            raise LlamaError(f"the server at {self.endpoint} did not answer with JSON: {error}") from error
        if not isinstance(body, dict):
            raise LlamaError("the server answered with something other than an object")
        return body

    def answer(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int,
        thinking: bool = False,
        logprobs: bool = False,
    ) -> dict[str, Any]:
        """Ask one conversation; return the answer in the benchmark's shape."""
        body = self.chat(messages, max_tokens=max_tokens, thinking=thinking, logprobs=logprobs)
        choices = body.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LlamaError("the server's answer has no choices")
        choice = choices[0]
        raw_message = choice.get("message")
        message: dict[str, Any] = raw_message if isinstance(raw_message, dict) else {}
        raw_usage = body.get("usage")
        usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
        return {
            "answer": str(message.get("content") or "").strip(),
            "reasoning": str(message.get("reasoning_content") or ""),
            "truncated": choice.get("finish_reason") == "length",
            "promptTokens": int(usage.get("prompt_tokens") or 0),
            "logits": first_token_scores(body) if logprobs else None,
        }
