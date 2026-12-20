"""Embedder, reranker and VLM clients. The LLM client is core/llm.py. Model names come from config, so
benchmarking another model is an environment variable change (or an argument, to compare several in one script).

    from core.models import get_embedder, get_reranker, get_vlm
    get_embedder().embed(["congés payés", "paid leave"])   -> list[list[float]], L2-normalised
    get_reranker().rerank("question", ["chunk", ...])       -> list[float]
    get_vlm().describe(png_bytes, "Transcris ce document")  -> str

Heavy libraries (sentence-transformers / torch) are imported only when a local HF model is used, so the API
image keeps working without them. Every object has a `.name` ("runtime:model") to record with benchmark results.
Never send restricted data (employee_private, app_config) to a remote endpoint.
"""
import base64
import math
from functools import lru_cache

import httpx

import config


def _device() -> str:
    if config.MODEL_DEVICE:
        return config.MODEL_DEVICE
    try:
        import torch
        if torch.cuda.is_available():
            return "cuda"
        if torch.backends.mps.is_available():
            return "mps"
    except Exception:  # noqa: BLE001
        pass
    return "cpu"


def _headers() -> dict:
    return {"Authorization": f"Bearer {config.LLM_API_KEY}"}


def _normalise(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


# ----------------------------------------------------------------------------- embeddings
class OpenAICompatEmbedder:
    def __init__(self, model: str, base_url: str):
        self.model, self.url = model, f"{base_url.rstrip('/')}/embeddings"
        self.name = f"openai_compat:{model}"

    def embed(self, texts: list[str], batch_size: int = 64) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), batch_size):
            r = httpx.post(self.url, json={"model": self.model, "input": texts[i:i + batch_size]},
                           headers=_headers(), timeout=config.LLM_TIMEOUT_S)
            r.raise_for_status()
            data = sorted(r.json()["data"], key=lambda d: d["index"])
            out.extend(_normalise(d["embedding"]) for d in data)
        return out


class STEmbedder:
    def __init__(self, model: str):
        from sentence_transformers import SentenceTransformer
        self.model = SentenceTransformer(model, device=_device())
        self.name = f"sentence_transformers:{model}"

    def embed(self, texts: list[str], batch_size: int = 32) -> list[list[float]]:
        return self.model.encode(texts, batch_size=batch_size, normalize_embeddings=True,
                                 show_progress_bar=False).tolist()


@lru_cache(maxsize=8)
def get_embedder(model: str | None = None, provider: str | None = None):
    model, provider = model or config.EMBEDDING_MODEL, provider or config.EMBEDDING_PROVIDER
    if provider == "openai_compat":
        return OpenAICompatEmbedder(model, config.EMBEDDING_BASE_URL)
    if provider == "sentence_transformers":
        return STEmbedder(model)
    raise ValueError(f"unknown EMBEDDING_PROVIDER {provider!r} (openai_compat or sentence_transformers)")


# ----------------------------------------------------------------------------- reranker
class CrossEncoderReranker:
    def __init__(self, model: str):
        from sentence_transformers import CrossEncoder
        self.model = CrossEncoder(model, device=_device())
        self.name = f"cross_encoder:{model}"

    def rerank(self, query: str, docs: list[str]) -> list[float]:
        if not docs:
            return []
        return [float(s) for s in self.model.predict([(query, d) for d in docs], show_progress_bar=False)]


@lru_cache(maxsize=4)
def get_reranker(model: str | None = None):
    return CrossEncoderReranker(model or config.RERANKER_MODEL)


# ----------------------------------------------------------------------------- VLM (OpenAI-compatible chat with an image)
class OpenAICompatVLM:
    def __init__(self, model: str, base_url: str):
        self.model, self.url = model, f"{base_url.rstrip('/')}/chat/completions"
        self.name = f"openai_compat:{model}"

    def describe(self, image: bytes, prompt: str, mime: str = "image/png", max_tokens: int = 2048) -> str:
        url = f"data:{mime};base64,{base64.b64encode(image).decode()}"
        payload = {"model": self.model, "temperature": 0, "max_tokens": max_tokens, "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": url}}]}]}
        r = httpx.post(self.url, json=payload, headers=_headers(), timeout=config.LLM_TIMEOUT_S * 5)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"] or ""


def get_vlm(model: str | None = None):
    return OpenAICompatVLM(model or config.VLM_MODEL, config.VLM_BASE_URL)


def model_card() -> dict:
    """Active model settings, no secrets. Saved next to every benchmark result."""
    return {"llm_base_url": config.LLM_BASE_URL, "llm_model": config.LLM_MODEL, "llm_temperature": config.LLM_TEMPERATURE,
            "embedding_provider": config.EMBEDDING_PROVIDER, "embedding_model": config.EMBEDDING_MODEL,
            "reranker_model": config.RERANKER_MODEL, "injection_model": config.INJECTION_MODEL,
            "vlm_model": config.VLM_MODEL, "device": config.MODEL_DEVICE or "auto"}
