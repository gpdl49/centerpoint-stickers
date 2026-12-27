#!/usr/bin/env bash
set -euo pipefail

image="$1"
name="stickers-smoke-$$"
volume="$(docker volume create)"
work="$(mktemp -d)"
cleanup() {
    docker rm -f "$name" >/dev/null 2>&1 || true
    docker volume rm "$volume" >/dev/null
    rm -rf "$work"
}
trap cleanup EXIT

run_server() {
    docker run -d --name "$name" --mount "type=volume,source=$volume,target=/data" \
        --publish 127.0.0.1::8080 "$image" >/dev/null
    local port
    port="$(docker port "$name" 8080/tcp)"
    base="http://$port"
    for _ in {1..30}; do
        if curl --fail --silent --max-time 2 "$base/healthz" > "$work/health.json"; then
            return
        fi
        sleep 1
    done
    docker logs "$name"
    return 1
}

run_server
curl --fail --silent --show-error "$base/v1/packs" > "$work/packs.json"
python3 - "$work/packs.json" <<'PY'
import json
import sys

with open(sys.argv[1]) as catalog_file:
    pack, = json.load(catalog_file)["packs"]
assert pack["id"] == "signal-sprites"
assert len(pack["stickers"]) == 3
PY
curl --fail --silent --show-error "$base/media/signal-sprites/tray.png" > "$work/tray.png"
test -s "$work/tray.png"
for path in /admin /admin/login /admin/static/admin.css; do
    test "$(curl --silent --show-error --output /dev/null --write-out '%{http_code}' "$base$path")" = 503
done
docker exec "$name" python -m sticker_backend.operator takedown signal-sprites
docker rm -f "$name" >/dev/null

run_server
curl --fail --silent --show-error "$base/v1/packs" > "$work/packs.json"
python3 - "$work/packs.json" <<'PY'
import json
import sys

with open(sys.argv[1]) as catalog_file:
    assert json.load(catalog_file) == {"packs": []}
PY
test "$(curl --silent --show-error --output /dev/null --write-out '%{http_code}' \
    "$base/media/signal-sprites/tray.png")" = 404
