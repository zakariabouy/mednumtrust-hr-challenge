#!/usr/bin/env python3
"""Stand-in for the LLM and embedding endpoint, to test the plumbing without a GPU or a model download.
NOT a model: answers are canned and the embeddings are hashed character n-grams. Numbers obtained with it
must never go in the report.

  python -m benchmarks.fake_llm --port 11500
  LLM_BASE_URL=http://localhost:11500/v1 python -m nl2sql.train --force"""
import argparse
import hashlib
import json
import random
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIM = 384


def embed(text: str) -> list[float]:
    v = [0.0] * DIM
    t = re.sub(r"\s+", " ", text.lower())
    grams = [t[i:i + 3] for i in range(max(1, len(t) - 2))] + t.split()
    for g in grams:
        h = int(hashlib.md5(g.encode()).hexdigest(), 16)
        v[h % DIM] += 1.0 if (h >> 12) % 2 else -1.0
    n = sum(x * x for x in v) ** 0.5 or 1.0
    return [x / n for x in v]


def normalise(q: str) -> str:
    q = re.sub(r"MNT-\d+", "<employee>", q)
    return re.sub(r"\d+", "<number>", q.lower().strip(" ?!."))


def chat(messages: list[dict]) -> str:
    system = next((m["content"] for m in messages if m["role"] == "system"), "")
    user = messages[-1]["content"]
    if system.startswith("You turn one sentence"):
        if "pionnier" in user.lower():
            return json.dumps({"term": "Pionnier", "table": "employees",
                               "rule": "Pionnier: employee hired before 2018 and still employed, `hire_date < '2018-01-01' AND termination_date IS NULL`",
                               "check_sql": "SELECT COUNT(*) FROM employees WHERE hire_date < '2018-01-01' AND termination_date IS NULL"})
        if "fantome" in user.lower():
            return json.dumps({"term": "Fantôme", "table": "employee_private", "rule": "Fantôme: `medical_notes IS NOT NULL`",
                               "check_sql": "SELECT COUNT(*) FROM employee_private WHERE medical_notes IS NOT NULL"})
        return json.dumps({"term": None})
    if user.startswith("You document a database table"):
        name = re.search(r"## (\w+)", user).group(1)
        return json.dumps({"name": name, "summary": user.split("\n")[-1][:0] or f"Rows of {name}.", "purpose": f"Questions about {name}.",
                           "dependencies_thoughts": "", "keys": {}, "connected_tables": re.findall(r"(?:Relates to|Joins|Referenced by) (\w+)\.", user)[:4],
                           "columns": []})
    if user.startswith("List the business entities"):
        cols = [c.replace("_", " ") for c in re.findall(r"^\|\s*([a-z_0-9]+)\s*\|", user, flags=re.M) if c != "field"]
        return json.dumps({"entities": random.sample(cols, max(1, len(cols) - random.randint(0, 2)))})
    if "and its SQL answer" in user:
        q = re.search(r"QUESTION: (.+)", user).group(1).strip()
        return json.dumps({"normalized": normalise(q), "entities": [w for w in normalise(q).split() if len(w) > 5][:4],
                           "main_clause": " ".join(normalise(q).split()[:4]), "details": {"filters": [], "group_by": [], "period": None},
                           "operations": ["select"], "paraphrases": [f"Peux-tu me dire : {q}", f"{q} (merci)", f"Question RH : {q}"]})
    if user.startswith("You analyse a question asked to an HR database. Reference date"):
        q = re.search(r"QUESTION: (.+)", user, re.S).group(1).strip()
        return json.dumps({"normalized": normalise(q), "entities": [w for w in normalise(q).split() if len(w) > 5][:4],
                           "main_clause": " ".join(normalise(q).split()[:4])})
    if user.startswith("Select the tables needed"):
        return json.dumps({"tables": re.findall(r"^- (\w+):", user, flags=re.M)})
    if user.startswith("The statement failed"):
        return "```sql\nSELECT COUNT(*) AS headcount FROM employees WHERE termination_date IS NULL\n```"
    if system.startswith("You write one PostgreSQL SELECT"):
        if "FORCE_ERROR" in user:
            return "```sql\nSELECT no_such_column FROM employees\n```"
        if "FORCE_DENIED" in user:
            return "```sql\nSELECT * FROM employee_private\n```"
        m = re.search(r"^SQL: (.+)$", user, flags=re.M)
        return f"```sql\n{m.group(1) if m else 'SELECT COUNT(*) FROM employees'}\n```"
    return "{}"


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send({"data": [{"id": "qwen2.5-coder:7b"}, {"id": "bge-m3:latest"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if self.path.endswith("/embeddings"):
            texts = body["input"] if isinstance(body["input"], list) else [body["input"]]
            self._send({"data": [{"index": i, "embedding": embed(t)} for i, t in enumerate(texts)]})
        else:
            self._send({"choices": [{"message": {"role": "assistant", "content": chat(body["messages"])}}],
                        "usage": {"prompt_tokens": sum(len(m["content"]) // 4 for m in body["messages"]), "completion_tokens": 20}})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=11500)
    a = ap.parse_args()
    print(f"fake LLM on http://localhost:{a.port}/v1 (plumbing tests only)")
    ThreadingHTTPServer(("0.0.0.0", a.port), H).serve_forever()
