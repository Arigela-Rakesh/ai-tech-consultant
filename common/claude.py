"""Structured generation through Claude or the optional local Ollama provider."""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from common.http import DATA

FAST = os.getenv("CLAUDE_FAST", "claude-haiku-4-5-20251001")
DEEP = os.getenv("CLAUDE_DEEP", "claude-sonnet-4-6")
KEY = os.getenv("ANTHROPIC_API_KEY", "")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2:3b")
OLLAMA_VISION = os.getenv("OLLAMA_VISION_MODEL", "")
OLLAMA_PORT = int(os.getenv("OLLAMA_PORT", "11434"))
MODE = ("ollama" if os.getenv("AI_PROVIDER", "claude") == "ollama" else
        "claude" if KEY and os.getenv("AI_PROVIDER") != "offline" else "offline")
ENABLED = MODE != "offline"
VISION_ENABLED = MODE == "claude" or (MODE == "ollama" and bool(OLLAMA_VISION))
PRICES = {"claude-haiku-4-5-20251001": (1, 5), "claude-sonnet-4-6": (3, 15)}
_log_lock = threading.Lock()


class ModelError(Exception):
    pass


def schema(**fields: Any) -> dict[str, Any]:
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


STRING = {"type": "string"}


def send(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: int) -> dict[str, Any]:
    request = Request(url, json.dumps(payload).encode(),
                      {**headers, "Content-Type": "application/json"})
    for attempt in range(2):
        try:
            with urlopen(request, timeout=timeout) as response:
                result = json.load(response)
                if isinstance(result, dict):
                    return result
                raise ModelError("Provider returned an invalid JSON object.")
        except HTTPError as exc:
            if attempt or exc.code not in (408, 429, 500, 502, 503, 504, 529):
                raise ModelError(f"Provider returned HTTP {exc.code}.") from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            if attempt:
                raise ModelError("Provider did not return a usable response.") from exc
        time.sleep(1)
    raise ModelError("Provider request failed.")


def log(stage: str, model: str, start: float, tokens: dict[str, Any], cost: float | None) -> None:
    record = {"stage": stage, "model": model, "provider": MODE,
              "elapsed_ms": round((time.perf_counter() - start) * 1000, 2), "tokens": tokens, "cost_usd": cost}
    with _log_lock, (DATA / "model-python.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record) + "\n")


def ollama(
    stage: str, prompt: str, content: str | list[dict[str, Any]],
    output_schema: dict[str, Any], max_tokens: int,
) -> Any:
    message: dict[str, Any] = {"role": "user", "content": content}
    model = OLLAMA_MODEL
    if isinstance(content, list):
        model = OLLAMA_VISION
        if not model:
            raise ModelError("Set OLLAMA_VISION_MODEL to use image understanding.")
        message["content"] = "\n".join(block["text"] for block in content if block.get("type") == "text")
        message["images"] = [block["source"]["data"] for block in content if block.get("type") == "image"]
    start = time.perf_counter()
    result = send(f"http://127.0.0.1:{OLLAMA_PORT}/api/chat", {
        "model": model, "stream": False, "format": output_schema, "keep_alive": "10m",
        "messages": [{"role": "system", "content": prompt}, message],
        "options": {"temperature": 0, "num_predict": min(max_tokens, 900), "num_ctx": 4096},
    }, {}, 29)
    log(stage, model, start, {"input_tokens": result.get("prompt_eval_count", 0),
                              "output_tokens": result.get("eval_count", 0)}, 0.0)
    try:
        return json.loads(result["message"]["content"])
    except (TypeError, KeyError, ValueError) as exc:
        raise ModelError("Ollama did not return structured JSON.") from exc


def claude(
    stage: str, prompt: str, content: str | list[dict[str, Any]],
    output_schema: dict[str, Any], deep: bool, max_tokens: int,
) -> Any:
    model = DEEP if deep else FAST
    start = time.perf_counter()
    result = send("https://api.anthropic.com/v1/messages", {
        "model": model, "max_tokens": max_tokens, "system": prompt,
        "messages": [{"role": "user", "content": content}],
        "tools": [{"name": "report", "description": "Return the requested structured result.",
                   "strict": True, "input_schema": output_schema}],
        "tool_choice": {"type": "tool", "name": "report"},
    }, {"x-api-key": KEY, "anthropic-version": "2023-06-01"}, 22)
    tokens = result.get("usage", {})
    price = PRICES.get(model)
    cost = (tokens.get("input_tokens", 0) * price[0] +
            tokens.get("output_tokens", 0) * price[1]) / 1_000_000 if price else None
    log(stage, model, start, tokens, cost)
    for block in result.get("content", []):
        if block.get("type") == "tool_use" and block.get("name") == "report":
            return block.get("input")
    raise ModelError("Claude omitted the structured result.")


def matches(value: Any, spec: dict[str, Any]) -> bool:
    kind = spec["type"]
    if kind == "object":
        return (isinstance(value, dict) and set(value) == set(spec["required"]) and
                all(matches(value[key], child) for key, child in spec["properties"].items()))
    if kind == "array":
        return isinstance(value, list) and all(matches(item, spec["items"]) for item in value)
    if kind == "integer":
        return type(value) is int
    if kind == "string":
        return isinstance(value, str) and ("enum" not in spec or value in spec["enum"])
    return False


def generate(
    stage: str, prompt: str, content: str | list[dict[str, Any]],
    output_schema: dict[str, Any], *, deep: bool = False, max_tokens: int = 1600,
) -> dict[str, Any]:
    if MODE == "ollama":
        output = ollama(stage, prompt, content, output_schema, max_tokens)
    elif MODE == "claude":
        output = claude(stage, prompt, content, output_schema, deep, max_tokens)
    else:
        raise ModelError("A model provider is not configured.")
    if not matches(output, output_schema):
        raise ModelError("Provider result did not match the requested schema.")
    return output
