#!/bin/sh
# Gera static/css/app.css com o Tailwind standalone CLI (sem Node.js).
# O binário é baixado para tools/bin/ na versão fixada em tools/TAILWIND_VERSION.
set -eu
cd "$(dirname "$0")/.."

VERSION="$(cat tools/TAILWIND_VERSION)"
BIN="tools/bin/tailwindcss"

if [ ! -x "$BIN" ]; then
  OS="$(uname -s)"; ARCH="$(uname -m)"
  case "$OS-$ARCH" in
    Darwin-arm64)  ASSET="tailwindcss-macos-arm64" ;;
    Darwin-x86_64) ASSET="tailwindcss-macos-x64" ;;
    Linux-x86_64)  ASSET="tailwindcss-linux-x64" ;;
    Linux-aarch64) ASSET="tailwindcss-linux-arm64" ;;
    *) echo "Plataforma não suportada: $OS-$ARCH" >&2; exit 1 ;;
  esac
  mkdir -p tools/bin
  curl -fsSL -o "$BIN" "https://github.com/tailwindlabs/tailwindcss/releases/download/v$VERSION/$ASSET"
  chmod +x "$BIN"
fi

"$BIN" -i static/css/src/app.css -o static/css/app.css --minify
echo "CSS gerado em static/css/app.css"
