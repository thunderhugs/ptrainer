#!/bin/sh
# Wraps the HTTP server with Litestream replication when replica credentials
# are present; falls back to running the server bare otherwise, so the app
# can be deployed before Litestream/R2 are configured. See DEPLOYMENT.md.
set -eu

if [ -n "${LITESTREAM_BUCKET:-}" ]; then
    exec litestream replicate -exec "ptrainer-mcp-http"
else
    echo "docker-entrypoint: LITESTREAM_BUCKET not set — running without replication" >&2
    exec ptrainer-mcp-http
fi
