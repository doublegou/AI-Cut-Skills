#!/bin/sh
# macOS bootstrap. Only an explicitly requested setup may acquire the first Python.
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
base=${AICUT_HOME:-"$HOME/Library/Application Support/AI Cut"}
if [ -x "$base/venv/bin/python" ]; then
    exec "$base/venv/bin/python" -X utf8 -B "$root/cut" "$@"
fi
if command -v python3 >/dev/null && { [ "$(command -v python3)" != /usr/bin/python3 ] || xcode-select -p >/dev/null 2>&1; }; then
    exec python3 -X utf8 -B "$root/cut" "$@"
fi
if [ "$(uname -ms)" != 'Darwin arm64' ] || [ "${1-}" != setup ]; then
    echo "AI Cut needs Python. On Apple Silicon use: sh scripts/start.sh setup" >&2
    exit 1
fi
case " $* " in
  *' --plan '*|*' --help '*)
    echo 'Python is absent. Run setup to prepare a private Python 3.11 with uv before model selection.' >&2
    exit 2;;
  *' --yes '*) ;;
  *) printf 'Download private uv and Python 3.11? [y/N] '
     read -r answer
     case "$answer" in y|Y|yes) ;; *) exit 1;; esac ;;
esac
umask 077
mkdir -p "$base/bin"
uv="$base/bin/uv"
if [ ! -x "$uv" ]; then
    tmp=$(mktemp -d "$base/.bootstrap.XXXXXX")
    trap 'rm -f "$tmp/uv.whl" "$tmp/uv"; rmdir "$tmp"' EXIT
    src=$(plutil -extract darwin.uv.0 raw "$root/assets/tools.json")
    digest=$(plutil -extract darwin.uv.1 raw "$root/assets/tools.json")
    curl -fL --proto '=https' --retry 2 -o "$tmp/uv.whl" "$src"
    printf '%s  %s\n' "$digest" "$tmp/uv.whl" | shasum -a 256 -c -
    unzip -p "$tmp/uv.whl" '*/scripts/uv' > "$tmp/uv"
    chmod 755 "$tmp/uv"
    mv "$tmp/uv" "$uv"
    rm -f "$tmp/uv.whl"
    rmdir "$tmp"
    trap - EXIT
fi
export UV_PYTHON_INSTALL_DIR="$base/python" UV_NO_CONFIG=1 UV_SYSTEM_CERTS=true
"$uv" python install 3.11 --no-bin
py=$("$uv" python find --managed-python 3.11)
exec "$py" -X utf8 -B "$root/cut" "$@"
