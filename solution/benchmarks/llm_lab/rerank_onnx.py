#!/usr/bin/env python3
"""E3 after the gate: can bge-reranker-v2-m3 run without torch (ONNX), with the same ranking? (PROTOCOL.md)

Four steps, three environments (the model files stay outside the repo, in --dir):
  dump      project venv, DB + Ollama:  the 70 gate queries, their 20 fused candidates, relevance flags, and the
            torch scores and latency on CPU (MODEL_DEVICE=cpu, as in Docker)
              cd solution && MODEL_DEVICE=cpu RERANKER_ENABLED=0 HF_HUB_OFFLINE=1 python -m benchmarks.llm_lab.rerank_onnx dump --dir D
  export    any venv with torch + transformers + onnx + onnxscript:  fp32 ONNX (dynamo exporter, external weights)
  quantize  any venv with onnxruntime:  dynamic int8 weights (QInt8)
  eval      a venv with only onnxruntime + tokenizers + numpy (no torch):  ONNX scores, ranking agreement with torch,
            MRR@10, CPU latency for 20 pairs; writes results/llm_lab/e3_onnx.json
"""
import argparse
import json
import statistics
import sys
import time
from pathlib import Path

MODEL = "BAAI/bge-reranker-v2-m3"
HERE = Path(__file__).resolve().parents[1]


def dump(d: Path):
    import config
    from benchmarks.llm_lab.rerank_gate import first_relevant, queries  # noqa: F401
    from benchmarks.retrieval_eval import relevant
    from core.models import get_reranker
    from rag import retrieval
    assert config.MODEL_DEVICE == "cpu", "run with MODEL_DEVICE=cpu: Docker has no GPU for the reranker"
    rr = get_reranker(MODEL)
    rr.rerank("warm-up", ["warm-up"])
    out = []
    for it in queries():
        cands = retrieval.search(it["q"], k=20, strategy="structure", mode="hybrid", rerank=False, candidates=20)
        texts = [f"{c['context']}\n\n{c['text']}" for c in cands]
        t0 = time.perf_counter()
        scores = rr.rerank(it["q"], texts)
        ms = (time.perf_counter() - t0) * 1000
        out.append({"id": it["id"], "q": it["q"], "texts": texts, "relevant": [relevant(c, it) for c in cands],
                    "torch_scores": [float(s) for s in scores], "torch_ms": round(ms, 1)})
    d.mkdir(parents=True, exist_ok=True)
    (d / "candidates.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"dumped {len(out)} queries, torch CPU p50 {statistics.median(o['torch_ms'] for o in out):.0f} ms")


def export(d: Path):
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(MODEL)
    model = AutoModelForSequenceClassification.from_pretrained(MODEL, attn_implementation="eager").eval()
    enc = tok([("question courte", "un document un peu plus long que la question"), ("q", "doc")],
              padding=True, truncation=True, max_length=512, return_tensors="pt")
    (d / "fp32").mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    with torch.no_grad():
        torch.onnx.export(model, (), str(d / "fp32" / "model.onnx"),
                          kwargs={"input_ids": enc["input_ids"], "attention_mask": enc["attention_mask"]},
                          input_names=["input_ids", "attention_mask"], output_names=["logits"],
                          dynamic_axes={"input_ids": {0: "batch", 1: "seq"}, "attention_mask": {0: "batch", 1: "seq"},
                                        "logits": {0: "batch"}},
                          dynamo=True, external_data=True, opset_version=18)
    tok.save_pretrained(str(d / "tokenizer"))
    print(f"exported in {time.perf_counter() - t0:.0f} s -> {d / 'fp32'}")


def quantize(d: Path):
    from onnxruntime.quantization import QuantType, quantize_dynamic
    (d / "int8").mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    quantize_dynamic(str(d / "fp32" / "model.onnx"), str(d / "int8" / "model.onnx"), weight_type=QuantType.QInt8)
    print(f"quantized in {time.perf_counter() - t0:.0f} s -> {d / 'int8'}")


def _size_mb(p: Path) -> float:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 2 ** 20


def eval_(d: Path):
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer
    assert "torch" not in sys.modules
    raw = Tokenizer.from_file(str(d / "tokenizer" / "tokenizer.json"))
    # tokenizers >= 1.0: settings are properties, encoding goes through compile(). The saved file carries the 512
    # limit of the export example; the torch CrossEncoder does not truncate (max_length 8192), so neither do we.
    raw.truncation = None
    raw.padding = None
    tok = raw.compile()
    pad_id = tok.token_to_id("<pad>")
    data = json.loads((d / "candidates.json").read_text(encoding="utf-8"))

    def mrr(scores, rel):
        order = sorted(range(len(scores)), key=lambda i: -scores[i])[:10]
        return next((1 / r for r, i in enumerate(order, 1) if rel[i]), 0.0)

    def top1(scores):
        return max(range(len(scores)), key=lambda i: scores[i])

    report = {"n": len(data), "torch_cpu_ms_p50": statistics.median(o["torch_ms"] for o in data),
              "torch_cpu_ms_p95": sorted(o["torch_ms"] for o in data)[int(0.95 * (len(data) - 1))],
              "torch_mrr": round(statistics.mean(mrr(o["torch_scores"], o["relevant"]) for o in data), 4), "arms": {}}
    items = {o["id"]: {"torch_mrr": mrr(o["torch_scores"], o["relevant"])} for o in data}
    for arm in ("fp32", "int8"):
        if not (d / arm / "model.onnx").exists():
            continue
        so = ort.SessionOptions()
        sess = ort.InferenceSession(str(d / arm / "model.onnx"), so, providers=["CPUExecutionProvider"])

        def score(q, texts):
            encs = tok.encode_batch([(q, t) for t in texts])
            n = max(len(e.ids) for e in encs)
            ids = np.full((len(encs), n), pad_id, dtype=np.int64)
            mask = np.zeros((len(encs), n), dtype=np.int64)
            for i, e in enumerate(encs):
                ids[i, :len(e.ids)] = e.ids
                mask[i, :len(e.ids)] = 1
            logits = sess.run(["logits"], {"input_ids": ids, "attention_mask": mask})[0].reshape(-1)
            return (1 / (1 + np.exp(-logits))).tolist()      # sigmoid, as the sentence-transformers CrossEncoder

        score(data[0]["q"], data[0]["texts"][:2])           # warm-up, not timed
        same_top, max_diff, ms, mrrs = 0, 0.0, [], []
        for o in data:
            t0 = time.perf_counter()
            s = score(o["q"], o["texts"])
            ms.append((time.perf_counter() - t0) * 1000)
            same_top += top1(s) == top1(o["torch_scores"])
            max_diff = max(max_diff, max(abs(a - b) for a, b in zip(s, o["torch_scores"])))
            m = mrr(s, o["relevant"])
            mrrs.append(m)
            items[o["id"]][f"{arm}_mrr"] = m
        report["arms"][arm] = {"top1_agreement": round(same_top / len(data), 4), "max_abs_score_diff": round(max_diff, 4),
                               "mrr": round(statistics.mean(mrrs), 4), "cpu_ms_p50": round(statistics.median(ms), 1),
                               "cpu_ms_p95": round(sorted(ms)[int(0.95 * (len(ms) - 1))], 1),
                               "model_mb": round(_size_mb(d / arm), 1)}
        print(arm, json.dumps(report["arms"][arm]), flush=True)
    out = HERE / "results" / "llm_lab" / "e3_onnx.json"
    out.write_text(json.dumps({"summary": report, "items": items}, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "arms"}), f"\nwritten: {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["dump", "export", "quantize", "eval"])
    ap.add_argument("--dir", required=True, type=Path)
    a = ap.parse_args()
    {"dump": dump, "export": export, "quantize": quantize, "eval": eval_}[a.step](a.dir)
