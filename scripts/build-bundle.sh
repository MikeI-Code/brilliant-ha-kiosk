#!/usr/bin/env bash
# Build the release bundle: dist/brilliant-ha-kiosk-<version>.tar.gz (+ .sha256).
# Unpack it on a panel and run ./install-local.sh (see kiosk/install-local.sh for options).
# Usage: scripts/build-bundle.sh [version]   (default: git describe, e.g. v1.1.0 or v1.0.0-3-gabc123)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${KIOSK_VERSION:-${1:-$(git -C "$ROOT" describe --tags --always --dirty 2>/dev/null || echo dev)}}"
NAME="brilliant-ha-kiosk-$VERSION"
OUT="$ROOT/dist"
STAGE="$(mktemp -d)"; trap 'rm -rf "$STAGE"' EXIT
B="$STAGE/$NAME"

mkdir -p "$B/ha-kiosk/native/fonts" "$B/systemd" "$OUT"
cp "$ROOT"/native/*.qml "$ROOT"/native/*.js "$ROOT"/native/icons.json "$ROOT"/native/qmldir \
   "$ROOT"/native/layout.example.json "$B/ha-kiosk/native/"
cp "$ROOT"/native/fonts/*.ttf "$B/ha-kiosk/native/fonts/"
mkdir -p "$B/ha-kiosk/native/sky" && cp "$ROOT"/native/sky/*.png "$B/ha-kiosk/native/sky/"
cp -r "$ROOT"/native/lizard "$B/ha-kiosk/native/"
cp "$ROOT"/kiosk/kiosk.qml "$ROOT"/kiosk/ha-kiosk-*.sh "$ROOT"/kiosk/ha-kiosk-*.py "$B/ha-kiosk/"
cp "$ROOT"/kiosk/slider_worker.py "$ROOT"/kiosk/slider_output.py "$ROOT"/kiosk/slider_overlay.py "$ROOT"/kiosk/strips.py "$B/ha-kiosk/"
cp "$ROOT"/tools/brilliant_bus.py "$ROOT"/tools/inject_touch.py "$B/ha-kiosk/"
cp "$ROOT"/systemd/* "$B/systemd/"
cp "$ROOT"/kiosk/install-local.sh "$B/install-local.sh"
cp "$ROOT"/kiosk/ha-kiosk-setup "$B/ha-kiosk-setup"
cp "$ROOT"/kiosk/ha-kiosk-setup "$B/ha-kiosk/ha-kiosk-setup"
cp "$ROOT"/config/kiosk.env.example "$B/kiosk.env.example"
cp "$ROOT"/LICENSE "$ROOT"/NOTICE "$B/"
echo "$VERSION" > "$B/VERSION"
chmod 755 "$B/install-local.sh" "$B/ha-kiosk-setup" "$B/ha-kiosk/ha-kiosk-setup" "$B"/ha-kiosk/*.sh "$B"/ha-kiosk/*.py
(cd "$B" && find . -type f ! -name MANIFEST.sha256 | sed 's|^\./||' | LC_ALL=C sort | xargs sha256sum | sed 's/ \*/  /' > MANIFEST.sha256)   # Windows sha256sum marks binary mode with '*'

# Reproducible: fixed order, owner and timestamps (the last commit's), no gzip name/time.
EPOCH="${SOURCE_DATE_EPOCH:-$(git -C "$ROOT" log -1 --format=%ct 2>/dev/null || echo 0)}"
tar -C "$STAGE" --sort=name --mtime="@$EPOCH" --owner=0 --group=0 --numeric-owner -cf - "$NAME" | gzip -9n > "$OUT/$NAME.tar.gz"
(cd "$OUT" && sha256sum "$NAME.tar.gz" > "$NAME.tar.gz.sha256")
# release.json: what an installer pins (name, version, SHA-256, size) before it uploads the bundle
SHA=$(cut -d' ' -f1 "$OUT/$NAME.tar.gz.sha256"); SIZE=$(wc -c < "$OUT/$NAME.tar.gz" | tr -d ' ')
printf '{"name": "%s.tar.gz", "version": "%s", "sha256": "%s", "size": %s}
' "$NAME" "$VERSION" "$SHA" "$SIZE" > "$OUT/$NAME.release.json"
echo "$OUT/$NAME.tar.gz"
