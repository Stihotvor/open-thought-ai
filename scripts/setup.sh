#!/bin/sh
# Write .env, .env.migrate and .env.setup with generated secrets (run once).
set -eu
IMAGE="${OTA_SERVER_IMAGE:-open-thought-ai-server}"
docker run --rm -v "$PWD":/out -u "$(id -u)" "$IMAGE" ota-setup-env --out /out "$@"
