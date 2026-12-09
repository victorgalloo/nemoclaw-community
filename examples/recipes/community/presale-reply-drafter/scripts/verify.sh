#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Static checks for this recipe. Starts no service and contacts no network.
#   bash scripts/verify.sh [--schema PATH]
# --schema validates nemoclaw.yaml against a downloaded copy of the NemoClaw
# v0.1.0 JSON schema. It needs the PyYAML and jsonschema Python packages.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=${PYTHON:-python3}
schema=""
if [[ "${1:-}" == "--schema" ]]; then schema=${2:?--schema needs a path}; fi

echo "== unit tests"
"$PY" -m unittest discover -s tests

echo "== network policy"
grep -Eq '^ +tier: isolated$' nemoclaw.yaml || { echo "FAIL: network tier is not isolated"; exit 1; }
if grep -Eq '^ +(grants|policy|policyRef):' nemoclaw.yaml; then
  echo "FAIL: nemoclaw.yaml declares network grants or a policy"; exit 1
fi
echo "isolated tier, no grants or policy"

if [[ -n "$schema" ]]; then
  echo "== schema"
  "$PY" - "$schema" <<'PY'
import json, sys
import jsonschema, yaml
schema = json.load(open(sys.argv[1], encoding="utf-8"))
errors = list(jsonschema.Draft202012Validator(schema).iter_errors(yaml.safe_load(open("nemoclaw.yaml", encoding="utf-8"))))
for e in errors:
    print("FAIL:", "/".join(map(str, e.absolute_path)), e.message)
sys.exit(1 if errors else print("nemoclaw.yaml matches the schema") or 0)
PY
else
  echo "== schema: not checked (pass --schema PATH)"
fi
echo "PASS: presale-reply-drafter static verification"
