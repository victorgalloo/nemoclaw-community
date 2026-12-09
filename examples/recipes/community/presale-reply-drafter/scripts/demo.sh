#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Runs the skill script the way the agent does, against the fictional data and
# a temporary state folder, and prints each step. Contacts no network.
#   bash scripts/demo.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PY=${PYTHON:-python3}
S=$PWD/skills/presale-reply-drafter/scripts/presale.py
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
export PRESALE_STATE_DIR=state
mkdir state
run() { echo "\$ presale.py $*"; "$PY" "$S" "$@" || true; echo; }

cat > bad.md <<'EOF'
Hola. El B-102 cuesta $2,300,000 y este mes hay descuento.
Ya quedó apartado para ti y tu visita del sábado está confirmada.
EOF
cat > good.md <<'EOF'
Hola, gracias por escribir. El B-102 tiene 3 recámaras y 92 m2; su precio de
lista es de $2,450,000. Para apartarlo se pide un depósito de $20,000 y el
enganche es del 10% ($245,000). Sobre descuentos, tu asesor te responde.
Te propongo una visita el sábado 16 de enero a las 10:30, por confirmar con tu asesora.
EOF

run slots
run hold --lead lead-0142 --slot S3
run hold --lead lead-0199 --slot S3
echo "--- bad.md"; cat bad.md; echo
run check --draft bad.md
echo "--- good.md"; cat good.md; echo
run save --lead lead-0142 --draft good.md
