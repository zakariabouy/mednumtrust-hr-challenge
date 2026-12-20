"""Thin client for any OpenAI-compatible chat endpoint (Ollama by default). The model name comes from
config, so benchmarking another model is an environment variable change."""
import contextvars
import time

import httpx

import config

# Token usage of the current chat turn: the API sets one counter per turn (start_usage) and every chat() call made
# while answering it adds to that counter, whichever module makes the call.
_usage: contextvars.ContextVar = contextvars.ContextVar("llm_usage", default=None)


def start_usage() -> dict:
    """New counter {prompt_tokens, completion_tokens, calls} for the current context; returned so the caller reads it."""
    counter = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}
    _usage.set(counter)
    return counter


def current_usage() -> dict:
    """The counter of the current context, or zeros when none was started."""
    return _usage.get() or {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}


def chat(messages: list[dict], model: str | None = None, temperature: float | None = None,
         max_tokens: int = 512, json_mode: bool = False, timeout: float | None = None) -> dict:
    """Returns {text, model, latency_ms, prompt_tokens, completion_tokens, error}. Never raises."""
    model = model or config.LLM_MODEL
    payload = {"model": model, "messages": messages, "max_tokens": max_tokens,
               "temperature": config.LLM_TEMPERATURE if temperature is None else temperature}
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    t0 = time.perf_counter()
    out = {"text": "", "model": model, "latency_ms": None, "prompt_tokens": None, "completion_tokens": None, "error": None}
    limit = timeout or config.LLM_TIMEOUT_S
    # One retry after a timeout or a dropped connection, only with the short serving timeouts (not during training),
    # and not for callers that set their own tight budget (the guardrail judge fails open instead).
    attempts = 2 if (timeout is None and limit <= 30) else 1
    for attempt in range(attempts):
        try:
            r = httpx.post(f"{config.LLM_BASE_URL.rstrip('/')}/chat/completions", json=payload,
                           headers={"Authorization": f"Bearer {config.LLM_API_KEY}"}, timeout=limit)
            r.raise_for_status()
            data = r.json()
            out["text"] = data["choices"][0]["message"]["content"] or ""
            usage = data.get("usage") or {}
            out["prompt_tokens"], out["completion_tokens"] = usage.get("prompt_tokens"), usage.get("completion_tokens")
            out["error"] = None
            counter = _usage.get()
            if counter is not None:
                counter["calls"] += 1
                counter["prompt_tokens"] += out["prompt_tokens"] or 0
                counter["completion_tokens"] += out["completion_tokens"] or 0
            break
        except (httpx.TimeoutException, httpx.TransportError) as e:
            out["error"] = f"{type(e).__name__}: {e}"
            out["retried"] = attempt + 1 < attempts
        except Exception as e:  # noqa: BLE001
            out["error"] = f"{type(e).__name__}: {e}"
            break
    out["latency_ms"] = round((time.perf_counter() - t0) * 1000)
    return out


def embed(texts: list[str], model: str | None = None, timeout: float | None = None) -> list[list[float]]:
    """Embeddings from the OpenAI-compatible endpoint (Ollama serves bge-m3 there). Raises on failure:
    callers decide how to degrade. Vectors are L2-normalised so a dot product is a cosine similarity."""
    model = model or config.EMBEDDING_MODEL
    out: list[list[float]] = []
    for i in range(0, len(texts), 32):
        r = httpx.post(f"{config.EMBEDDING_BASE_URL.rstrip('/')}/embeddings", json={"model": model, "input": texts[i:i + 32]},
                       headers={"Authorization": f"Bearer {config.LLM_API_KEY}"}, timeout=timeout or config.LLM_TIMEOUT_S)
        r.raise_for_status()
        for item in sorted(r.json()["data"], key=lambda d: d["index"]):
            v = item["embedding"]
            n = sum(x * x for x in v) ** 0.5 or 1.0
            out.append([x / n for x in v])
    return out


def chat_json(messages: list[dict], **kw) -> tuple[dict | None, dict]:
    """chat() in JSON mode, parsed. Returns (object or None, raw call info)."""
    import json
    import re
    res = chat(messages, json_mode=True, **kw)
    if res["error"]:
        return None, res
    text = res["text"].strip()
    m = re.search(r"\{.*\}", text, re.S)
    try:
        return json.loads(m.group(0) if m else text), res
    except Exception:  # noqa: BLE001
        return None, res


def list_models() -> list[str] | None:
    try:
        r = httpx.get(f"{config.LLM_BASE_URL.rstrip('/')}/models", timeout=5)
        r.raise_for_status()
        return [m.get("id", "") for m in r.json().get("data", [])]
    except Exception:  # noqa: BLE001
        return None


def check_model(model: str, base_url: str | None = None) -> str | None:
    """None when `model` is served by the endpoint, else a message saying what is wrong and what is available."""
    url = (base_url or config.LLM_BASE_URL).rstrip("/")
    try:
        r = httpx.get(f"{url}/models", timeout=5)
        r.raise_for_status()
        ids = [m.get("id", "") for m in r.json().get("data", [])]
    except Exception as e:  # noqa: BLE001
        return f"endpoint not reachable at {url} ({type(e).__name__})"
    wanted = model if ":" in model else f"{model}:latest"
    if model in ids or wanted in ids:
        return None
    return f"model '{model}' is not available at {url}. Models there: {', '.join(sorted(ids)) or 'none'}"


def available() -> bool:
    try:
        return httpx.get(f"{config.LLM_BASE_URL.rstrip('/')}/models", timeout=2).status_code == 200
    except Exception:  # noqa: BLE001
        return False
