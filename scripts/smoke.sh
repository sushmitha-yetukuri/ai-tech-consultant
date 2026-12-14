#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
ENV_FILE=".env"
if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ENV_FILE"
  set +a
else
  ENV_FILE=".env.example"
  set -a
  # shellcheck disable=SC1091
  source "$ENV_FILE"
  set +a
fi

required=(MODEL_FAST MODEL_STRONG ANTHROPIC_API_KEY CLAUDE_INPUT_COST_PER_MILLION CLAUDE_OUTPUT_COST_PER_MILLION HOURLY_RATE CURRENCY)
missing=()
for name in "${required[@]}"; do
  if [[ -z "${!name:-}" ]]; then missing+=("$name"); fi
done
if ((${#missing[@]})); then
  printf 'Set these variables in .env before the live smoke: %s\n' "${missing[*]}" >&2
  exit 2
fi
if [[ ! "$HOURLY_RATE" =~ ^[0-9]+([.][0-9]+)?$ || "$CURRENCY" != "${CURRENCY^^}" || ${#CURRENCY} -ne 3 ]]; then
  echo 'HOURLY_RATE must be a positive decimal and CURRENCY a 3-letter uppercase code.' >&2
  exit 2
fi
: "${BRAIN_API_KEY:=change-me}"
: "${SMOKE_BRAIN_QUESTION:=How do I change the account password?}"

command -v docker >/dev/null || { echo 'docker is required.' >&2; exit 2; }
command -v curl >/dev/null || { echo 'curl is required.' >&2; exit 2; }
command -v node >/dev/null || { echo 'node is required to validate smoke responses.' >&2; exit 2; }

echo 'Starting the integrated services...'
docker compose up --build --detach --wait

new_id() { printf 'smoke-%s-%s' "$1" "$(date +%s)-$$"; }

brain_id="$(new_id brain)"
echo 'Checking Task 1 /query...'
brain_response="$(curl --fail --silent --show-error --max-time 180 \
  -H 'content-type: application/json' -H "x-api-key: $BRAIN_API_KEY" -H "x-request-id: $brain_id" \
  --data "{\"question\":\"$SMOKE_BRAIN_QUESTION\"}" http://localhost:8000/query)"
printf '%s' "$brain_response" | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{const x=JSON.parse(s);for(const k of ["answer","status","sources","confidence","needs_human","escalation_id","request_id"])if(!(k in x))throw Error("Brain response missing "+k);if(x.request_id!==process.argv[1])throw Error("Brain request ID did not propagate");if(!["answered","insufficient_evidence"].includes(x.status))throw Error("Invalid Brain status");console.log("Task 1 OK · "+x.status+" · "+x.request_id)})' "$brain_id"

inbox_id="$(new_id inbox)"
echo 'Checking Task 2 email draft...'
inbox_response="$(curl --fail --silent --show-error --max-time 180 \
  -H "x-request-id: $inbox_id" -X POST http://localhost:3000/api/draft/email-001)"
printf '%s' "$inbox_response" | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{const x=JSON.parse(s);if(x.request_id!==process.argv[1]||x.interaction?.requestId!==process.argv[1])throw Error("Inbox request ID was not retained");if(!x.interaction?.draft?.reply)throw Error("Inbox response has no draft");console.log("Task 2 OK · "+x.interaction.outcome+" · "+x.request_id)})' "$inbox_id"

scope_id="$(new_id scope)"
echo 'Checking Task 3 transcript scope...'
scope_response="$(curl --fail --silent --show-error --max-time 600 \
  -H 'content-type: text/plain; charset=utf-8' -H "x-request-id: $scope_id" \
  --data-binary @task3-meeting-to-scope/transcripts/a.txt \
  "http://localhost:8100/projects/smoke/transcripts?hourly_rate=${HOURLY_RATE}&currency=${CURRENCY}")"
printf '%s' "$scope_response" | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{const x=JSON.parse(s);if(x.pipeline?.request_id!==process.argv[1])throw Error("Scope request ID was not retained");if(!x.pipeline?.project?.requirements?.length||!x.pipeline?.scope?.tasks?.length||!x.pipeline?.proposal)throw Error("Scope output is incomplete");console.log("Task 3 OK · "+x.pipeline.project.requirements.length+" requirements · "+x.pipeline.request_id)})' "$scope_id"

echo 'Integrated smoke passed. The transcript run creates a draft version in the Scope SQLite store.'
