#!/usr/bin/env bash
set -euo pipefail

export SPIFFE_ENDPOINT_SOCKET=unix:///tmp/spire-agent/public/api.sock
export EXPECTED_SPIFFE_ID=spiffe://mybank.com/agent/kyc-review
export SPIFFE_ENABLED=true
export OAUTHLIB_INSECURE_TRANSPORT=1

cd "$(dirname "$0")"
source .venv/bin/activate
exec uvicorn src.app.app:app --reload --host 0.0.0.0 --port 9001
