# Point host-side scripts (nl2sql.train, benchmarks.*) at the containers started by `docker compose up`.
# Usage, from solution/:   source host-env.sh
# Ports: Postgres is published on 5433 and Ollama on 11435 (see docker-compose.yml).
# With native Ollama (Mac), set LLM_BASE_URL and EMBEDDING_BASE_URL to http://localhost:11434/v1 afterwards.
export DATABASE_ADMIN_URL=postgresql://postgres:postgres@localhost:5433/mednumtrust
export DATABASE_URL=postgresql://chatbot_ro:change_me@localhost:5433/mednumtrust
export DATABASE_AGG_URL=postgresql://chatbot_agg:change_me@localhost:5433/mednumtrust
export DATABASE_APP_URL=postgresql://chatbot_app:change_me@localhost:5433/mednumtrust
export LLM_BASE_URL=http://localhost:11435/v1
export EMBEDDING_BASE_URL=http://localhost:11435/v1
echo "Host environment set: Postgres on localhost:5433, Ollama on localhost:11435"
