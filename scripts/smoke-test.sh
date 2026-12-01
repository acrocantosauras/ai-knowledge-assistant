#!/usr/bin/env bash
# =============================================================================
# Deployment Smoke Test
# =============================================================================
# Verifies a running deployment through its HTTP API. It signs in, uploads a
# small document, and requires every retrieval and answer endpoint to CITE it.
# It then removes the document and the chats it created.
#
# Usage:
#   bash scripts/smoke-test.sh [BASE_URL]        (default http://localhost:8000)
#
# Settings (environment variables):
#   SMOKE_TEST_EMAIL / SMOKE_TEST_PASSWORD
#       In production only allow-listed emails can register. Put this address in
#       APP_ALLOWED_EMAILS. The account is created once and then reused. Each
#       run uses 4 questions of its daily limit.
#   SMOKE_EXPECT_PROVIDER=openai
#       Also require real answers from this provider (use after deploying).
#   SMOKE_PUBLIC=1
#       BASE_URL is the public HTTPS address: /metrics must NOT be reachable,
#       HSTS must be set, and local container checks are skipped.
#   METRICS_TOKEN
#       APP_METRICS_TOKEN, for checking /metrics on the server-local port.
#   COMPOSE_PROJECT_NAME / SMOKE_SKIP_CONTAINERS=1
#       Select, or skip, the container health checks.
#
# Requirements: bash, curl (docker compose only for the container checks)
# =============================================================================
set -uo pipefail

BASE_URL="${1:-http://localhost:8000}"
PUBLIC="${SMOKE_PUBLIC:-}"
EXPECT_PROVIDER="${SMOKE_EXPECT_PROVIDER:-}"
PASS=0
FAIL=0
TIMESTAMP=$(date +%s)
TEST_EMAIL="${SMOKE_TEST_EMAIL:-smoke-${TIMESTAMP}@test.example.com}"
TEST_PASSWORD="${SMOKE_TEST_PASSWORD:-SmokeTest${TIMESTAMP}!}"
TOKEN=""
DOC_ID=""
CONV_IDS=()
STATUS=""
BODY=""
# The question is a phrase from the document, so that it matches with the mock
# provider (plain text search) as well as with semantic search.
PHRASE="The capital of France is Paris"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

pass() {
  PASS=$((PASS + 1))
  echo "  ✓ $1"
}

fail() {
  FAIL=$((FAIL + 1))
  echo "  ✗ $1"
}

section() {
  echo ""
  echo "━━━ $1 ━━━"
}

# request METHOD URL [curl args...]  -> sets STATUS and BODY.
# A transfer that breaks off part-way counts as a failure (STATUS=000).
request() {
  local method="$1" url="$2" output
  shift 2
  if output=$(curl -s --max-time 120 -w $'\n%{http_code}' -X "$method" "$url" "$@" 2>/dev/null); then
    STATUS="${output##*$'\n'}"
    BODY="${output%$'\n'*}"
  else
    STATUS="000"
    BODY=""
  fi
}

# has TEXT PATTERN. No pipe: with pipefail, `echo "$big" | grep -q` fails
# spuriously, because grep exits early and echo is killed by SIGPIPE.
has() {
  grep -qE -- "$2" <<<"$1"
}

# first_value TEXT KEY -> the first string value of KEY in compact or spaced JSON
first_value() {
  grep -oE "\"$2\": ?\"[^\"]*\"" <<<"$1" | head -n 1 | sed -E 's/.*: ?"([^"]*)"/\1/'
}

cites_document() {
  [ -n "$DOC_ID" ] && has "$1" "\"document_id\": ?\"$DOC_ID\""
}

# expect STATUS_WANTED LABEL
expect() {
  if [ "$STATUS" = "$1" ]; then
    pass "$2 → $1"
  else
    fail "$2 → $STATUS (expected $1)"
  fi
}

# expect_cited_answer LABEL: 200, cites the uploaded document, right provider
expect_cited_answer() {
  if [ "$STATUS" != "200" ]; then
    fail "$1 → $STATUS (expected 200)"
  elif ! cites_document "$BODY"; then
    fail "$1 → 200 but does not cite the uploaded document"
  else
    pass "$1 → 200 and cites the uploaded document"
  fi
  if [ -n "$EXPECT_PROVIDER" ]; then
    if has "$BODY" "\"provider\": ?\"$EXPECT_PROVIDER\""; then
      pass "$1 provider is $EXPECT_PROVIDER"
    else
      fail "$1 provider is not $EXPECT_PROVIDER"
    fi
  fi
}

# expect_cited_stream LABEL: sources citing the document, a final answer event,
# and no error event
expect_cited_stream() {
  if [ "$STATUS" != "200" ]; then
    fail "$1 → $STATUS (expected a complete 200 stream)"
  elif has "$BODY" '"type": ?"error"'; then
    fail "$1 → the stream reported an error"
  elif ! { has "$BODY" '"type": ?"sources"' && cites_document "$BODY"; }; then
    fail "$1 → 200 but does not cite the uploaded document"
  elif ! has "$BODY" '"is_final": ?true'; then
    fail "$1 → 200 but the answer never finished"
  else
    pass "$1 → complete stream citing the uploaded document"
  fi
}

# ---------------------------------------------------------------------------
# 1. Container Health
# ---------------------------------------------------------------------------

section "1. Container Health"

containers=""
if [ -z "$PUBLIC${SMOKE_SKIP_CONTAINERS:-}" ] && command -v docker >/dev/null 2>&1; then
  containers=$(docker compose ps -a --format '{{.Service}} {{.State}} {{.Health}}' 2>/dev/null) || containers=""
fi
if [ -z "$containers" ]; then
  echo "  (container checks skipped: not requested, or no compose project here)"
else
  for svc in api postgres redis; do
    line=$(grep -E "^$svc " <<<"$containers" | head -n 1)
    if [ -z "$line" ]; then
      # Not counted as a pass: the container was not actually observed.
      echo "  (container '$svc' not found in this compose project - skipped; set COMPOSE_PROJECT_NAME)"
    elif has "$line" "^$svc running" && ! has "$line" "unhealthy"; then
      pass "Container '$svc' is running"
    else
      fail "Container '$svc' status: $line"
    fi
  done
fi

# ---------------------------------------------------------------------------
# 2. Health Endpoints
# ---------------------------------------------------------------------------

section "2. Health Endpoints"

request GET "$BASE_URL/health"
expect 200 "GET /health"
request GET "$BASE_URL/health/ready"
expect 200 "GET /health/ready"

# ---------------------------------------------------------------------------
# 3. Metrics
# ---------------------------------------------------------------------------

section "3. Metrics"

if [ -n "$PUBLIC" ]; then
  request GET "$BASE_URL/metrics"
  if [ "$STATUS" = "404" ]; then
    pass "GET /metrics is hidden from the public address → 404"
  else
    fail "GET /metrics must not be public (got $STATUS, expected 404)"
  fi
else
  METRICS_AUTH=()
  if [ -n "${METRICS_TOKEN:-}" ]; then
    METRICS_AUTH=(-H "Authorization: Bearer $METRICS_TOKEN")
    request GET "$BASE_URL/metrics"
    expect 401 "GET /metrics without token"
  fi
  request GET "$BASE_URL/metrics" ${METRICS_AUTH[@]+"${METRICS_AUTH[@]}"}
  expect 200 "GET /metrics"
  if has "$BODY" "http_requests_total"; then
    pass "Metrics contain http_requests_total"
  else
    fail "Metrics missing http_requests_total"
  fi
fi

# ---------------------------------------------------------------------------
# 4. Frontend
# ---------------------------------------------------------------------------

section "4. Frontend"

# SPA route — should serve index.html for client-side routing
request GET "$BASE_URL/documents"
expect 200 "GET /documents (SPA route)"
request GET "$BASE_URL/"
expect 200 "GET /"

asset_path=$(grep -oE 'assets/[^"]*\.js' <<<"$BODY" | head -n 1)
if [ -n "$asset_path" ]; then
  request GET "$BASE_URL/$asset_path"
  expect 200 "Static JS asset loads"
else
  fail "No JavaScript asset referenced by the page"
fi

if [ -n "$PUBLIC" ] && [[ "$BASE_URL" == https://* ]]; then
  headers=$(curl -s --max-time 30 -D - -o /dev/null "$BASE_URL/" 2>/dev/null)
  if grep -qi '^strict-transport-security:' <<<"$headers"; then
    pass "HSTS header is set"
  else
    fail "HSTS header is missing"
  fi
fi

# ---------------------------------------------------------------------------
# 5. Authentication Workflow
# ---------------------------------------------------------------------------

section "5. Authentication"

request POST "$BASE_URL/api/v1/auth/register" \
  -H "Content-Type: application/json" \
  -d "{\"email\":\"$TEST_EMAIL\",\"password\":\"$TEST_PASSWORD\",\"display_name\":\"Smoke Test\"}"
if [ "$STATUS" = "409" ] && [ -n "${SMOKE_TEST_EMAIL:-}" ]; then
  pass "POST /api/v1/auth/register → 409 (smoke account already exists)"
else
  expect 201 "POST /api/v1/auth/register"
fi

request POST "$BASE_URL/api/v1/auth/login" \
  -H "Content-Type: application/json" \
  -d "{\"email\":\"$TEST_EMAIL\",\"password\":\"$TEST_PASSWORD\"}"
TOKEN=$(first_value "$BODY" access_token)
if [ "$STATUS" = "200" ] && [ -n "$TOKEN" ]; then
  pass "POST /api/v1/auth/login → 200 (JWT obtained)"
else
  fail "POST /api/v1/auth/login → $STATUS (expected 200 with a token)"
  TOKEN=""
fi

AUTH=(-H "Authorization: Bearer $TOKEN")
JSON=(-H "Content-Type: application/json")

if [ -z "$TOKEN" ]; then
  fail "No session: the signed-in checks could not run"
else
  request GET "$BASE_URL/api/v1/users/me/profile" "${AUTH[@]}"
  expect 200 "GET /api/v1/users/me/profile"

  # -------------------------------------------------------------------------
  section "6. Document Workflow"
  # -------------------------------------------------------------------------

  # Use a .txt name so the server detects the content type
  tmpdir=$(mktemp -d)
  echo "Smoke test document $TIMESTAMP. $PHRASE." >"$tmpdir/smoke.txt"
  request POST "$BASE_URL/api/v1/documents/upload" "${AUTH[@]}" -F "file=@$tmpdir/smoke.txt"
  rm -rf "$tmpdir"
  expect 201 "POST /api/v1/documents/upload"
  [ "$STATUS" = "201" ] && DOC_ID=$(first_value "$BODY" id)

  request GET "$BASE_URL/api/v1/documents/" "${AUTH[@]}"
  expect 200 "GET /api/v1/documents/"
  if [ -n "$DOC_ID" ]; then
    request GET "$BASE_URL/api/v1/documents/$DOC_ID" "${AUTH[@]}"
    expect 200 "GET /api/v1/documents/$DOC_ID"
  fi

  # -------------------------------------------------------------------------
  section "7. RAG Workflow"
  # -------------------------------------------------------------------------

  request POST "$BASE_URL/api/v1/rag/search" "${AUTH[@]}" "${JSON[@]}" \
    -d "{\"query\":\"$PHRASE\",\"limit\":5}"
  if [ "$STATUS" = "200" ] && cites_document "$BODY"; then
    pass "POST /api/v1/rag/search → 200 and finds the uploaded document"
  else
    fail "POST /api/v1/rag/search → $STATUS, uploaded document not found"
  fi

  request POST "$BASE_URL/api/v1/rag/ask" "${AUTH[@]}" "${JSON[@]}" \
    -d "{\"question\":\"$PHRASE\"}"
  expect_cited_answer "POST /api/v1/rag/ask"

  request POST "$BASE_URL/api/v1/rag/ask/stream" "${AUTH[@]}" "${JSON[@]}" \
    -d "{\"question\":\"$PHRASE\"}"
  expect_cited_stream "POST /api/v1/rag/ask/stream"

  # -------------------------------------------------------------------------
  section "8. QA Workflow (the chat screen)"
  # -------------------------------------------------------------------------

  request POST "$BASE_URL/api/v1/qa/ask" "${AUTH[@]}" "${JSON[@]}" \
    -d "{\"question\":\"$PHRASE\"}"
  expect_cited_answer "POST /api/v1/qa/ask"
  CONV_ID=$(first_value "$BODY" conversation_id)
  [ -n "$CONV_ID" ] && CONV_IDS+=("$CONV_ID")

  request POST "$BASE_URL/api/v1/qa/ask/stream" "${AUTH[@]}" "${JSON[@]}" \
    -d "{\"question\":\"$PHRASE\"}"
  expect_cited_stream "POST /api/v1/qa/ask/stream"
  stream_conv=$(first_value "$BODY" conversation_id)
  [ -n "$stream_conv" ] && CONV_IDS+=("$stream_conv")

  # -------------------------------------------------------------------------
  section "9. Conversation Persistence"
  # -------------------------------------------------------------------------

  request GET "$BASE_URL/api/v1/conversations/" "${AUTH[@]}"
  expect 200 "GET /api/v1/conversations/"
  if [ -n "$CONV_ID" ]; then
    request GET "$BASE_URL/api/v1/conversations/$CONV_ID" "${AUTH[@]}"
    if [ "$STATUS" = "200" ] && cites_document "$BODY"; then
      pass "GET /api/v1/conversations/$CONV_ID → 200 with saved citations"
    else
      fail "GET /api/v1/conversations/$CONV_ID → $STATUS, saved citations missing"
    fi
  else
    fail "No conversation id was returned by /api/v1/qa/ask"
  fi

  # -------------------------------------------------------------------------
  section "10. User Preferences (API)"
  # -------------------------------------------------------------------------

  request GET "$BASE_URL/api/v1/users/me/preferences" "${AUTH[@]}"
  expect 200 "GET /api/v1/users/me/preferences"
  request PATCH "$BASE_URL/api/v1/users/me/preferences" "${AUTH[@]}" "${JSON[@]}" \
    -d '{"theme":"dark"}'
  expect 200 "PATCH /api/v1/users/me/preferences"

  # -------------------------------------------------------------------------
  section "11. Cleanup"
  # -------------------------------------------------------------------------

  for id in ${CONV_IDS[@]+"${CONV_IDS[@]}"}; do
    request DELETE "$BASE_URL/api/v1/conversations/$id" "${AUTH[@]}"
    expect 204 "DELETE /api/v1/conversations/$id"
  done
  if [ -n "$DOC_ID" ]; then
    request DELETE "$BASE_URL/api/v1/documents/$DOC_ID" "${AUTH[@]}"
    expect 204 "DELETE /api/v1/documents/$DOC_ID"
  fi
fi

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------

echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
TOTAL=$((PASS + FAIL))
echo "  Results: $PASS/$TOTAL passed, $FAIL failed"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

if [ "$FAIL" -gt 0 ]; then
  echo ""
  echo "  ✗ SMOKE TEST FAILED"
  exit 1
else
  echo ""
  echo "  ✓ SMOKE TEST PASSED"
  exit 0
fi
