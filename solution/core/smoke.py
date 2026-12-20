"""Check that the configured models answer.   cd solution && python -m core.smoke

A model that is not pulled or not downloaded shows as [--] with the reason; nothing here raises.
Note: Hugging Face models (reranker, sentence-transformers embedders) download on first use.
"""
import json
import time

import config
from core import llm
from core.models import get_embedder, get_reranker, get_vlm, model_card


def _check(label, fn):
    t = time.perf_counter()
    try:
        print(f"  [OK]   {label:<9} {fn()}  ({time.perf_counter() - t:.1f}s)")
        return True
    except Exception as e:  # noqa: BLE001
        print(f"  [--]   {label:<9} {type(e).__name__}: {str(e)[:200]}")
        return False


def _llm():
    out = llm.chat([{"role": "user", "content": "Réponds seulement : OK"}], max_tokens=10)
    if out["error"]:
        raise RuntimeError(out["error"])
    return f"{out['model']} -> {out['text']!r}, {out['latency_ms']} ms"


def _emb():
    e = get_embedder()
    a, b = e.embed(["congés payés", "paid leave"])
    return f"{e.name} dim={len(a)} cos(fr,en)={sum(x * y for x, y in zip(a, b)):.3f}"


def _rr():
    r = get_reranker()
    s = r.rerank("indemnité de télétravail", ["Le plafond de l'indemnité télétravail est de 56 €.", "La cantine ouvre à midi."])
    if s[0] <= s[1]:
        raise RuntimeError(f"relevant document not ranked first: {s}")
    return f"{r.name} scores={[round(x, 3) for x in s]}"


def _vlm():
    import httpx
    v = get_vlm()  # the real image test lives in the ingestion benchmarks; here: is the model served?
    tags = httpx.get(f"{config.VLM_BASE_URL.rstrip('/')}/models", timeout=3).json().get("data", [])
    if not any(m.get("id") == config.VLM_MODEL for m in tags):
        raise RuntimeError(f"{config.VLM_MODEL} is not served at {config.VLM_BASE_URL} (ollama pull {config.VLM_MODEL})")
    return f"{v.name} served"


def main():
    print("Model card:\n" + json.dumps(model_card(), indent=2, ensure_ascii=False) + "\n\nChecks")
    ok = [_check("llm", _llm), _check("embedder", _emb), _check("reranker", _rr), _check("vlm", _vlm)]
    print(f"\n{sum(ok)}/{len(ok)} models answer.")
    raise SystemExit(0 if all(ok) else 1)


if __name__ == "__main__":
    main()
