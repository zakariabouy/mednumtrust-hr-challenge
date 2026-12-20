# core

| File | Role |
|---|---|
| `db.py`, `kanon.py`, `sqlguard.py` | Data access, k-anonymity, SQL guard (see `solution/README.md`) |
| `llm.py` | Chat with any OpenAI-compatible endpoint (Ollama by default). Never raises, returns tokens and latency |
| `models.py` | Embedder, reranker and VLM clients, plus `model_card()` for benchmark records |
| `smoke.py` | `cd solution && python -m core.smoke`: checks every configured model answers |

Every model name is an environment variable read by `solution/config.py`. To benchmark a model, change the
variable, not the code. To compare several in one script, pass the name: `get_embedder("intfloat/multilingual-e5-base", "sentence_transformers")`.

```python
from core import llm
from core.models import get_embedder, get_reranker, get_vlm

llm.chat([{"role": "user", "content": "..."}])            # {text, model, latency_ms, prompt_tokens, ..., error}
get_embedder().embed(["congés payés", "paid leave"])      # list[list[float]], L2-normalised
get_reranker().rerank("question", ["chunk 1", "chunk 2"]) # list[float]
get_vlm().describe(png_bytes, "Transcris ce document")    # str
```

| Variable | Default | Notes |
|---|---|---|
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | `http://localhost:11434/v1`, `qwen2.5:7b`, `ollama` | any OpenAI-compatible server |
| `EMBEDDING_PROVIDER` | `openai_compat` | `openai_compat` (Ollama tag via `/v1/embeddings`) or `sentence_transformers` (HF id) |
| `EMBEDDING_MODEL`, `EMBEDDING_BASE_URL` | `bge-m3`, same as `LLM_BASE_URL` | |
| `RERANKER_MODEL` | `BAAI/bge-reranker-v2-m3` | HF cross-encoder, needs `sentence-transformers` |
| `VLM_MODEL`, `VLM_BASE_URL` | `qwen2.5vl:7b`, same as `LLM_BASE_URL` | ingestion only |
| `MODEL_DEVICE` | auto | `cuda` > `mps` > `cpu` |

Candidates and who benchmarks what: `docs/research/model-test-plan.md`. Record numbers with
`benchmarks.record.record()` (stage metrics) and `python -m benchmarks.run_eval --label ...` (end-to-end harness).
Never send `employee_private` or `app_config` content to a remote endpoint.
