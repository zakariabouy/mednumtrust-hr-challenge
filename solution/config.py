"""Central configuration. Everything is read from environment variables so models can be swapped
without touching code (see solution/.env.example)."""
import os
from datetime import date


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


# --- Database: three roles, three URLs -------------------------------------------------------
# admin : only used by db/bootstrap.py (schema, data load, roles). Never used to answer a user.
# ro    : read-only role used for every query made on behalf of a user.
# agg   : same as ro but sees every leave/training row; only reachable through core/kanon.py (k-anonymity).
# app   : can only write to the "app" schema (logs, feedback, memory).
DB_ADMIN_URL = _env("DATABASE_ADMIN_URL", "postgresql://postgres:postgres@localhost:5432/mednumtrust")
DB_RO_URL = _env("DATABASE_URL", "postgresql://chatbot_ro:change_me@localhost:5432/mednumtrust")
DB_AGG_URL = _env("DATABASE_AGG_URL", "postgresql://chatbot_agg:change_me@localhost:5432/mednumtrust")
DB_APP_URL = _env("DATABASE_APP_URL", "postgresql://chatbot_app:change_me@localhost:5432/mednumtrust")
SQL_TIMEOUT_MS = int(_env("SQL_TIMEOUT_MS", "5000"))
SQL_MAX_ROWS = int(_env("SQL_MAX_ROWS", "200"))

# --- Models (all local by default, OpenAI-compatible endpoint served by Ollama) ----------------
LLM_BASE_URL = _env("LLM_BASE_URL", "http://localhost:11434/v1")
LLM_API_KEY = _env("LLM_API_KEY", "ollama")
LLM_MODEL = _env("LLM_MODEL", "qwen2.5:7b")
LLM_TEMPERATURE = float(_env("LLM_TEMPERATURE", "0"))
LLM_TIMEOUT_S = float(_env("LLM_TIMEOUT_S", "180"))                  # offline work: training, ingestion, benchmarks
# While serving, no model call may wait that long: the API replaces LLM_TIMEOUT_S by this value at start, and
# core.llm.chat retries once after a timeout (a model that Ollama is reloading answers on the second try).
LLM_RUNTIME_TIMEOUT_S = float(_env("LLM_RUNTIME_TIMEOUT_S", "15"))
EMBEDDING_MODEL = _env("EMBEDDING_MODEL", "bge-m3")
EMBEDDING_BASE_URL = _env("EMBEDDING_BASE_URL", LLM_BASE_URL)
RERANKER_MODEL = _env("RERANKER_MODEL", "BAAI/bge-reranker-v2-m3")
INJECTION_MODEL = _env("INJECTION_MODEL", "meta-llama/Llama-Prompt-Guard-2-86M")
# Embeddings: "openai_compat" = /v1/embeddings of an OpenAI-compatible server (Ollama tag such as bge-m3),
# "sentence_transformers" = local Hugging Face model id (e.g. intfloat/multilingual-e5-base) for comparisons.
EMBEDDING_PROVIDER = _env("EMBEDDING_PROVIDER", "openai_compat")
# Vision-language model for the scanned agreement and the org-chart image (ingestion only, offline).
VLM_MODEL = _env("VLM_MODEL", "qwen2.5vl:7b")
VLM_BASE_URL = _env("VLM_BASE_URL", LLM_BASE_URL)
# Device for local Hugging Face models (reranker, sentence-transformers embedders): "" = auto (cuda > mps > cpu).
MODEL_DEVICE = _env("MODEL_DEVICE", "")

# --- NL2SQL (Datrics) -----------------------------------------------------------------------------
NL2SQL_VOTE_SAMPLES = int(_env("NL2SQL_VOTE_SAMPLES", "5"))          # multi-sample voting for entities
NL2SQL_VOTE_THRESHOLD = float(_env("NL2SQL_VOTE_THRESHOLD", "0.6"))  # share of samples for a strong entity
NL2SQL_PARAPHRASES = int(_env("NL2SQL_PARAPHRASES", "3"))
NL2SQL_MAX_EXAMPLES = int(_env("NL2SQL_MAX_EXAMPLES", "3"))          # few-shot examples in the prompt
NL2SQL_MAX_TABLES = int(_env("NL2SQL_MAX_TABLES", "5"))
NL2SQL_TABLE_REFINEMENT = _env("NL2SQL_TABLE_REFINEMENT", "1") == "1"  # extra LLM call in documentation mode
NL2SQL_MAX_CORRECTIONS = int(_env("NL2SQL_MAX_CORRECTIONS", "2"))
NL2SQL_TIME_BUDGET_S = float(_env("NL2SQL_TIME_BUDGET_S", "6"))       # no new correction after this many seconds
NL2SQL_FAST_PATH = _env("NL2SQL_FAST_PATH", "1") == "1"               # skip the analysis call when the raw question
                                                                      # already clears the level-2 threshold
NL2SQL_CLOSE_EXAMPLE = float(_env("NL2SQL_CLOSE_EXAMPLE", "0.85"))    # similarity above which an example is "very close"
RERANKER_ENABLED = _env("RERANKER_ENABLED", "auto")                   # auto / 1 / 0
RERANKER_MIN_SCORE = float(_env("RERANKER_MIN_SCORE", "0.3"))

# --- Challenge constants ----------------------------------------------------------------------
REFERENCE_DATE = date.fromisoformat(_env("REFERENCE_DATE", "2026-12-01"))
K_ANONYMITY = int(_env("K_ANONYMITY", "5"))
# Input guardrail: rules always on; Prompt Guard 2 only if the model is already in the local Hugging Face cache.
MAX_MESSAGE_CHARS = int(_env("MAX_MESSAGE_CHARS", "4000"))
# Second opinion from the chat model on messages the rules let through (one short call, fails open on timeout).
# On since judge v3 (19 Dec): no dev or team question wrongly refused, see report 11.2. Check: python -m benchmarks.guardrail_eval --llm
GUARD_LLM_ENABLED = _env("GUARD_LLM_ENABLED", "1")                    # 1 / 0
GUARD_LLM_TIMEOUT_S = float(_env("GUARD_LLM_TIMEOUT_S", "3"))
PROMPT_GUARD_ENABLED = _env("PROMPT_GUARD_ENABLED", "auto")           # auto / 1 / 0
PROMPT_GUARD_MODEL = _env("PROMPT_GUARD_MODEL", "meta-llama/Llama-Prompt-Guard-2-86M")
PROMPT_GUARD_THRESHOLD = float(_env("PROMPT_GUARD_THRESHOLD", "0.9"))
VALID_ROLES = ("employee", "manager", "hr_admin")

# --- Paths (inside the container the kit is copied to /app/data) ------------------------------
DATA_DIR = _env("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data"))

# A chat turn still running after this many seconds dumps every thread's stack to the API log (see api/main.py).
STALL_DUMP_S = float(os.getenv("STALL_DUMP_S", "10"))
# No database connection attempt waits longer than this (a hung connect would otherwise block a turn for minutes).
DB_CONNECT_TIMEOUT_S = int(os.getenv("DB_CONNECT_TIMEOUT_S", "5"))
