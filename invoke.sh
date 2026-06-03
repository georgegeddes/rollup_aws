#!/usr/bin/env bash
# Invoke the rollup Lambda and print the report as plain text on stdout.
#
# Usage:
#   ./invoke.sh                         # current week
#   ./invoke.sh '{"last_days": 7}'      # any rollup payload (see README)
#   ./invoke.sh '{"json": true}'
#
# Pass the project key(s) directly in the payload (comma-separated for multiple):
#   ./invoke.sh '{"last_days": 7, "project": "IN,POH"}'
#
# To override other Lambda env vars at invocation time, include an "env" key:
#   ./invoke.sh '{"last_days": 7, "env": {"BEDROCK_MODEL_ID": "..."}}'
#
# Overridable via env: AWS_PROFILE (coaa), AWS_REGION (us-east-1),
# ROLLUP_FUNCTION (rollup).
set -euo pipefail

PROFILE="${AWS_PROFILE:-coaa}"
REGION="${AWS_REGION:-us-east-1}"
FUNCTION="${ROLLUP_FUNCTION:-rollup}"
# Default to an empty JSON object. Written as an if-statement because the
# `${1:-{}}` shorthand mis-parses: bash closes the expansion at the first `}`,
# leaving a stray literal `}` appended to the payload.
if [ "$#" -ge 1 ]; then
  PAYLOAD="$1"
else
  PAYLOAD='{}'
fi

req="$(mktemp)"
resp="$(mktemp)"
trap 'rm -f "$req" "$resp"' EXIT

# Write the exact payload bytes to a file (no trailing newline) and pass it as
# fileb:// — this avoids shell-quoting / base64 ambiguity that can corrupt an
# inline --payload string.
printf '%s' "$PAYLOAD" >"$req"

aws lambda invoke \
  --profile "$PROFILE" \
  --region "$REGION" \
  --function-name "$FUNCTION" \
  --payload "fileb://$req" \
  "$resp" >/dev/null

# The payload is a JSON-encoded string; decode it to real newlines. On a
# FunctionError it's a JSON object instead, so pretty-print that as a fallback.
python3 - "$resp" <<'PY'
import json, sys
data = json.load(open(sys.argv[1]))
print(data if isinstance(data, str) else json.dumps(data, indent=2))
PY
