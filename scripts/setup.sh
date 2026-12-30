#!/bin/sh
# Write .env, .env.migrate and .env.setup with generated secrets (run once).
set -eu
IMAGE="${OTA_SERVER_IMAGE:-open-thought-ai-server}"
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
    echo "Image $IMAGE not found. Run: docker compose build server" >&2
    exit 1
fi
# The time zone of this host, for example Europe/Warsaw. Not found: UTC; change it in .env.
ZONE="$(readlink /etc/localtime 2>/dev/null | sed -n 's|.*zoneinfo/||p')"
docker run --rm --pull=never -v "$PWD":/out -u "$(id -u)" "$IMAGE" ota-setup-env --out /out --timezone "${ZONE:-UTC}" "$@"
