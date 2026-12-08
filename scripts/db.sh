#!/usr/bin/env bash
# Project-local PostgreSQL 16 cluster (data in .pgdata, port 5433). Does not touch any other Postgres on this Mac.
#   scripts/db.sh init | start | stop | status | psql | reset
# init creates the cluster (user "chial", trust auth on localhost only) and the "chial" database; run it once on a new machine.
# CHIAL_PG_PORT overrides the port; the app and tests read CHIAL_DSN / CHIAL_TEST_DSN (see README).
set -euo pipefail
cd "$(dirname "$0")/.."
export LC_ALL=en_US.UTF-8
PGBIN=/opt/homebrew/opt/postgresql@16/bin
PORT="${CHIAL_PG_PORT:-5433}"
case "${1:-status}" in
  init)
    [ -d .pgdata ] && { echo ".pgdata already exists; nothing to do"; exit 0; }
    $PGBIN/initdb -D .pgdata -U chial --auth=trust --encoding=UTF8 >/dev/null
    $PGBIN/pg_ctl -D .pgdata -o "-p $PORT -k /tmp -c listen_addresses=127.0.0.1" -l .pgdata/server.log -w start
    $PGBIN/createdb -h 127.0.0.1 -p $PORT -U chial chial
    echo "cluster ready on port $PORT; the schema is created by the app on first start / import" ;;
  start)  $PGBIN/pg_ctl -D .pgdata -o "-p $PORT -k /tmp -c listen_addresses=127.0.0.1" -l .pgdata/server.log start ;;
  stop)   $PGBIN/pg_ctl -D .pgdata stop ;;
  status) $PGBIN/pg_isready -h 127.0.0.1 -p $PORT ;;
  psql)   shift; $PGBIN/psql -h 127.0.0.1 -p $PORT -U chial -d chial "$@" ;;
  reset)  $PGBIN/psql -h 127.0.0.1 -p $PORT -U chial -d chial -c "drop schema if exists chial cascade" ;;
esac
