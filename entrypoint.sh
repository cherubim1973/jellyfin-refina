#!/bin/sh
set -e

mkdir -p /app/data

if [ "$(id -u)" = "0" ]; then
    chown -R 10001:10001 /app/data
    exec gosu appuser "$@"
fi

exec "$@"
