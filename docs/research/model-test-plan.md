# Model test plan

Goal: start from one common baseline (v0), then try stronger models on our own numbers. v0 is the set the organisers suggest in `PREREQUIS.md` §4, each model used for its stated mission. Background and evidence for the v1 candidates are in [prior-work-study.md](prior-work-study.md).

## Rules

1. **One shared LLM.** The jury starts one `docker compose up` on one machine, so NL2SQL and RAG run in the same system. We both use `qwen2.5:7b` in v0, so our end-to-end harness scores stay comparable. A second LLM for one stage is fine later if a benchmark justifies it and memory and latency allow it (p95 ≤ 8 s is worth 5 points).
2. **Stage-specific models belong to the stage owner.** Each of us benchmarks only his own stages; nobody repeats the other's comparisons. Both run the end-to-end harness before merging (CONTRIBUTING §5).
3. **Adam holds the full set**, so his Mac can run the whole system and all his comparisons. Zakaria holds the shared models plus his NL2SQL comparison models. He does not need the VLM: ingestion outputs are shared as files (`docs/INTERFACES.md` §5).
4. **`bge-m3` has two runtimes, same weights.** The API serves it through Ollama (`bge-m3` tag, pulled by `solution/docker-compose.yml`), so the image needs no torch. Offline embedder comparisons use Hugging Face (`BAAI/bge-m3` and the other candidates through sentence-transformers), so every candidate runs in the same runtime. Rerankers are Hugging Face cross-encoders.

## Demo machine

Recommended: the final demo runs on Zakaria's laptop. Docker compose can pass an NVIDIA GPU to Ollama, while Ollama inside Docker on a Mac gets no GPU. The winning LLM must therefore fit in 8 GB of VRAM (`qwen2.5:7b` and `llama3.1:8b` both do at 4-bit). Status: to confirm.

## v0 baseline: who installs what

| Model | Runtime | Mission | Size | Adam | Zakaria | Benchmarked by |
| --- | --- | --- | --- | --- | --- | --- |
| `qwen2.5:7b` | Ollama | Shared LLM: NL2SQL, router, answers | 4.7 GB | ✅ | ✅ | Both, each on his own stage |
| `llama3.1:8b` | Ollama | Alternative LLM | 4.9 GB | ✅ | ✅ | Zakaria on SQL accuracy; Adam on answers if time |
| `qwen2.5vl:7b` | Ollama | VLM: org chart and scanned agreement | 6.0 GB | ✅ | — | Adam: VLM vs Tesseract (CER/WER, facts recovered) |
| `bge-m3` / `BAAI/bge-m3` | Ollama (API) / Hugging Face (comparisons) | Shared embedder | 1.2 / 2.3 GB | ✅ | ✅ (Ollama tag) | Adam on chunk retrieval; Zakaria calibrates his Datrics thresholds on it |
| `intfloat/multilingual-e5-base` | Hugging Face | Alternative embedder | 1.1 GB | ✅ | optional | Adam |
| `paraphrase-multilingual-MiniLM-L12-v2` | Hugging Face | Light embedder, also the jury's similarity metric | 0.5 GB | ✅ | ✅ (the harness loads it) | Adam |
| `BAAI/bge-reranker-v2-m3` | Hugging Face | Shared document reranker | 2.3 GB | ✅ | ✅ | Adam: with vs without reranking |
| `cross-encoder/quora-distilroberta-base` | Hugging Face | Reranker from the Datrics paper (example retrieval) | 0.3 GB | ✅ | ✅ | Zakaria |

v0 settings (`solution/.env`): `LLM_MODEL=qwen2.5:7b`, `EMBEDDING_MODEL=bge-m3`, `RERANKER_MODEL=BAAI/bge-reranker-v2-m3`, `VLM_MODEL=qwen2.5vl:7b`. Comparing embedders: Ollama tags use `EMBEDDING_PROVIDER=openai_compat`, Hugging Face ids use `EMBEDDING_PROVIDER=sentence_transformers` (see `solution/core/README.md`). Label harness runs `v0-...`, then `v1-<change>`.

## v1 candidates, after the v0 numbers

| Owner | Candidate | Download | Why |
| --- | --- | --- | --- |
| Zakaria | `qwen2.5-coder:7b` | about 4.7 GB | Best open family in a controlled BIRD comparison (prior-work study) |
| Zakaria | One newer general model with a tag under 6 GB (qwen3.5 or gemma4 family) | about 5 to 6 GB | No published SQL benchmark, so we measure it. Check the exact tag with `ollama show` |
| Zakaria | `ministral-3:8b` | about 6 GB | Candidate for French answers |
| Zakaria | Prompt Guard 2 86M against a TF-IDF classifier | about 1 GB | Run both on our red-team set |
| Adam | `multilingual-e5-large` | about 2.2 GB | Next embedder up if bge-m3 falls short |
| Adam | `qwen2.5-coder:14b` | 9 GB | Only useful if the demo moves to the Mac |

Skip any 14B model on the RTX 4070: at 9 GB it spills out of VRAM onto the CPU.

## Setup notes

- **Zakaria on Windows:** the default `pip install torch` wheel is CPU-only. For Hugging Face models on the RTX 4070, reinstall the CUDA build (`pip install --force-reinstall torch --index-url https://download.pytorch.org/whl/cu124`, matching `nvidia-smi`) and check `torch.cuda.is_available()`. Ollama for Windows uses CUDA by itself.
- **Adam on the Mac:** one 7–8B LLM plus the embedder and the reranker take about 9 GB of the 24 GB. Load the VLM only during ingestion.
- Model files can be copied between laptops on a USB drive: Ollama models are plain files in the `.ollama/models` folder, Hugging Face models in `~/.cache/huggingface/hub`. Download sizes for the newer models are approximate.

## Shared protocol

1. Test from the same commit, with the same prompt file, temperature 0 and default Ollama tags (4-bit quantisation).
2. For LLMs, send one warm-up call, then run the SQL questions from the 43 dev questions once. Each prompt holds the table documentation, the business rules and the question. Check the SQL against the gold answers with `eval/evaluate.py`.
3. For each model, record execution accuracy, valid-SQL rate, p50 and p95 seconds per call, and whether `ollama ps` shows 100% GPU.
4. For embeddings, record recall@5 and MRR on the retrieval benchmark, with the same chunks for every model, then again with the reranker on the top 20, plus added milliseconds.
5. Decision rule: the most accurate model whose p95 per call stays under 3 seconds wins, which leaves room for the other calls inside the 8 second limit. On a tie, take the smaller one.
6. Record every number with `benchmarks.record.record()` (it lands in `solution/benchmarks/results/<stage>.csv`) and every harness run with `python -m benchmarks.run_eval --label ...` (it lands in `solution/benchmarks/harness_history.csv`). Copy the key rows into the tables below. The report asks for the alternatives tested, so these rows go straight into it.

## Results

| Machine | Model | Execution accuracy | Valid SQL | p50 s | p95 s | 100% GPU | Note |
| --- | --- | --- | --- | --- | --- | --- | --- |
|  |  |  |  |  |  |  |  |

| Machine | Embedder | Reranker | Recall@5 | MRR | Added ms | Note |
| --- | --- | --- | --- | --- | --- | --- |
|  |  |  |  |  |  |  |
