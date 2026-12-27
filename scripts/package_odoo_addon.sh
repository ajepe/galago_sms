#!/usr/bin/env bash
# Build a versioned Odoo add-on zip from __manifest__.py.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODULE_DIR="$ROOT_DIR/galago_sms"
DIST_DIR="$ROOT_DIR/dist"
VERSION="$(python3 -c 'import ast, pathlib, sys; print(ast.literal_eval(pathlib.Path(sys.argv[1]).read_text())["version"])' "$MODULE_DIR/__manifest__.py")"
ARCHIVE="$DIST_DIR/galago_sms-${VERSION}.zip"

mkdir -p "$DIST_DIR"
rm -f "$ARCHIVE"
cd "$ROOT_DIR"
python3 - "$ARCHIVE" <<'PY'
import pathlib
import sys
import zipfile

archive = pathlib.Path(sys.argv[1])
root = pathlib.Path(".")
with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
    for path in sorted((root / "galago_sms").rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
            zf.write(path, path.as_posix())
PY
echo "$ARCHIVE"
