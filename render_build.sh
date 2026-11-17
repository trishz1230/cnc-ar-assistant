#!/usr/bin/env bash
# Render build: install packages, then get the team's code (read-only) unless it is already in ./teamcode.
set -euo pipefail
pip install -r requirements.txt
if [ -f teamcode/LLMs/LLM_KG.py ]; then
  echo "team code: using ./teamcode"
elif [ -n "${UROP_GITHUB_TOKEN:-}" ]; then
  rm -rf urop
  git clone --depth 1 "https://x-access-token:${UROP_GITHUB_TOKEN}@github.com/${UROP_GITHUB_REPO:-ekanem-o/inm-knowledge-graph}.git" urop
  rm -rf urop/.git
  echo "team code: cloned into ./urop"
else
  echo "Missing team code: add ./teamcode or set UROP_GITHUB_TOKEN" >&2
  exit 1
fi
