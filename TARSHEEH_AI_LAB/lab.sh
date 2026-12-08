#!/usr/bin/env bash
# TARSHEEH_AI_LAB service control. Everything runs on localhost, on lab-only ports,
# with lab-only data under ./var. Nothing here talks to production.
set -euo pipefail
LAB="$(cd "$(dirname "$0")" && pwd)"
PGBIN="${PGBIN:-/usr/lib/postgresql/16/bin}"
PGDATA="$LAB/var/pg"
PGPORT="${LAB_PG_PORT:-55432}"
API_PORT="${LAB_API_PORT:-8700}"
MODEL_PORT="${LAB_MODEL_PORT:-8701}"
PY="$LAB/.venv/bin/python"
export PYTHONPATH="$LAB"
mkdir -p "$LAB/var/log" "$LAB/var/run" "$LAB/var/files" "$LAB/var/backups"

as_pg() { if [ "$(id -u)" = 0 ]; then su postgres -s /bin/bash -c "$*"; else bash -c "$*"; fi; }

pg_start() {
  "$PGBIN/pg_isready" -h 127.0.0.1 -p "$PGPORT" >/dev/null 2>&1 && return 0
  if [ ! -f "$PGDATA/PG_VERSION" ]; then
    mkdir -p "$PGDATA" "$LAB/var/secrets"
    for s in pg_superuser pg_app; do [ -f "$LAB/var/secrets/$s" ] || (umask 077; head -c 24 /dev/urandom | base64 | tr -d '/+=\n' >"$LAB/var/secrets/$s"); done
    cp "$LAB/var/secrets/pg_superuser" /tmp/.tlab_pw; chmod 644 /tmp/.tlab_pw
    [ "$(id -u)" = 0 ] && chown -R postgres:postgres "$PGDATA" "$LAB/var/log"
    as_pg "$PGBIN/initdb -D '$PGDATA' -U postgres -A scram-sha-256 --pwfile=/tmp/.tlab_pw -E UTF8 >/dev/null"
    rm -f /tmp/.tlab_pw
  fi
  [ "$(id -u)" = 0 ] && chown postgres:postgres "$LAB/var/log" || true
  as_pg "$PGBIN/pg_ctl -D '$PGDATA' -o '-p $PGPORT -c listen_addresses=127.0.0.1 -c unix_socket_directories=/tmp -c max_connections=200' -l '$LAB/var/log/postgres.log' -w start" >/dev/null
}
pg_stop() { as_pg "$PGBIN/pg_ctl -D '$PGDATA' -m fast -w stop" >/dev/null 2>&1 || true; }
pg_kill() { as_pg "$PGBIN/pg_ctl -D '$PGDATA' -m immediate -w stop" >/dev/null 2>&1 || true; }

start_proc() { # name, command...
  local name="$1"; shift
  if [ -f "$LAB/var/run/$name.pid" ] && kill -0 "$(cat "$LAB/var/run/$name.pid")" 2>/dev/null; then return 0; fi
  nohup "$@" >>"$LAB/var/log/$name.log" 2>&1 &
  echo $! >"$LAB/var/run/$name.pid"
}
stop_proc() { local f="$LAB/var/run/$1.pid"; [ -f "$f" ] && kill "${2:--TERM}" "$(cat "$f")" 2>/dev/null || true; rm -f "$f"; }

pgenv() { export PGPASSWORD="$(cat "$LAB/var/secrets/pg_superuser")" PGHOST=127.0.0.1 PGPORT="$PGPORT" PGUSER=postgres; }
backup() { # full logical dump (custom format) + checksum; keeps the newest 14
  pgenv; local f="$LAB/var/backups/tlab-$(date -u +%Y%m%dT%H%M%SZ).dump"
  (umask 077; "$PGBIN/pg_dump" -Fc -d tlab -f "$f"); sha256sum "$f" | cut -d' ' -f1 >"$f.sha256"
  ls -1t "$LAB"/var/backups/tlab-*.dump 2>/dev/null | tail -n +15 | while read -r o; do rm -f "$o" "$o.sha256"; done
  echo "$f"
}
restore_test() { # restores the newest (or given) dump into a scratch database and compares row counts with the live one
  pgenv; local f="${1:-$(ls -1t "$LAB"/var/backups/tlab-*.dump | head -1)}"
  [ "$(sha256sum "$f" | cut -d' ' -f1)" = "$(cat "$f.sha256")" ] || { echo "checksum mismatch"; exit 1; }
  "$PGBIN/dropdb" --if-exists tlab_restore_check; "$PGBIN/createdb" tlab_restore_check
  "$PGBIN/pg_restore" --no-owner -d tlab_restore_check "$f"
  local cnt="SELECT string_agg(t||'='||n, ' ' ORDER BY t) FROM (SELECT table_name t, (xpath('/row/c/text()', query_to_xml('SELECT count(*) c FROM '||quote_ident(table_name), false, true, '')))[1]::text n FROM information_schema.tables WHERE table_schema='public') x"
  local a b; a="$("$PGBIN/psql" -Atq -d tlab_restore_check -c "$cnt")"; b="${2:-$("$PGBIN/psql" -Atq -d tlab -c "$cnt")}"
  "$PGBIN/dropdb" tlab_restore_check
  echo "restored: $a"; [ "$a" = "$b" ] && echo "RESTORE_OK" || { echo "expected: $b"; echo "RESTORE_MISMATCH"; exit 1; }
}

case "${1:-}" in
  backup) backup ;;
  restore-test) restore_test "${2:-}" "${3:-}" ;;
  pg-start) pg_start ;;
  pg-stop) pg_stop ;;
  pg-kill) pg_kill ;;
  init) pg_start; "$PY" -m tlab.cli init ;;
  model-start) start_proc model "$PY" -m tlab.sim.model_server --port "$MODEL_PORT" ;;
  model-stop) stop_proc model ;;
  api-start) start_proc api "$PY" -m uvicorn tlab.api.app:app --host 127.0.0.1 --port "$API_PORT" --log-level warning ;;
  api-stop) stop_proc api ;;
  worker-start) start_proc worker "$PY" -m tlab.orchestrator.worker --concurrency "${LAB_WORKERS:-8}" ;;
  worker-stop) stop_proc worker ;;
  worker-kill) stop_proc worker -KILL ;;
  up) pg_start; "$PY" -m tlab.cli init; "$0" model-start; "$0" api-start; "$0" worker-start; sleep 1; "$0" status ;;
  down) "$0" worker-stop; "$0" api-stop; "$0" model-stop; pg_stop ;;
  status)
    for n in model api worker; do f="$LAB/var/run/$n.pid"; if [ -f "$f" ] && kill -0 "$(cat "$f")" 2>/dev/null; then echo "$n: up (pid $(cat "$f"))"; else echo "$n: down"; fi; done
    "$PGBIN/pg_isready" -h 127.0.0.1 -p "$PGPORT" >/dev/null 2>&1 && echo "postgres: up (:$PGPORT)" || echo "postgres: down" ;;
  *) echo "usage: $0 {backup|restore-test|up|down|status|init|pg-start|pg-stop|pg-kill|model-start|model-stop|api-start|api-stop|worker-start|worker-stop|worker-kill}"; exit 2 ;;
esac
