#!/usr/bin/env bash
# Asks CloudWatch PromQL which metrics arrived, per service and per Collector variant.
# Uses a throwaway Python venv because the PromQL API needs a SigV4-signed request.
set -euo pipefail
cd "$(dirname "$0")"

python3 -m venv .venv >/dev/null
./.venv/bin/pip install -q boto3 requests "botocore[crt]"
./.venv/bin/python query.py
