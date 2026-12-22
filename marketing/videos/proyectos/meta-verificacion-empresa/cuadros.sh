#!/usr/bin/env bash
# Cuadros de prueba de meta-verificacion-empresa (momentos cargados de cada escena).
set -u
cd "$(dirname "$0")/../.."
OUT=../../scratch/videos/mv-stills
mkdir -p "$OUT"
scala=${1:-0.5}
frames=$2
for fr in $frames; do
  npx remotion still meta-verificacion-empresa "$OUT/f$fr.png" --frame="$fr" --scale="$scala" >/dev/null 2>&1 \
    && echo "ok $fr" || echo "FALLO $fr"
done
