#!/bin/sh
# Production API entrypoint. Request logs come from the application middleware,
# which logs route templates instead of raw paths.
exec uvicorn app.main:app \
  --host 0.0.0.0 \
  --port "${PORT:-10000}" \
  --no-access-log \
  --timeout-graceful-shutdown 25
