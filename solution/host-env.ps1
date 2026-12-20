# Point host-side scripts (nl2sql.train, benchmarks.*) at the containers started by `docker compose up`.
# Usage, from solution/ in PowerShell:   . .\host-env.ps1
# Ports: Postgres is published on 5433 and Ollama on 11435 (see docker-compose.yml).
$env:DATABASE_ADMIN_URL = "postgresql://postgres:postgres@localhost:5433/mednumtrust"
$env:DATABASE_URL       = "postgresql://chatbot_ro:change_me@localhost:5433/mednumtrust"
$env:DATABASE_AGG_URL   = "postgresql://chatbot_agg:change_me@localhost:5433/mednumtrust"
$env:DATABASE_APP_URL   = "postgresql://chatbot_app:change_me@localhost:5433/mednumtrust"
$env:LLM_BASE_URL       = "http://localhost:11435/v1"
$env:EMBEDDING_BASE_URL = "http://localhost:11435/v1"
$env:PYTHONUTF8         = "1"
Write-Host "Host environment set: Postgres on localhost:5433, Ollama on localhost:11435"
