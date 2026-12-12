#!/bin/sh
# Disposable test cluster only. No user-supplied destination or credentials.
set -eu
cd "$(dirname "$0")"
image=postgres@sha256:468d34fefd6338031787c7b8e94078975b3aaf4d66c7ead25c39cd3ba46a15c6
docker image inspect "$image" >/dev/null
# Track only the container we actually created; never remove a colliding name.
cid=$(docker create --pull=never --network none --memory 384m --cpus 1 --pids-limit 100 \
  --tmpfs /var/lib/postgresql/data:rw,size=160m --tmpfs /var/run/postgresql:rw,size=8m \
  -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=fixture "$image" \
  -c listen_addresses='' -c statement_timeout=8000 -c lock_timeout=5000)
trap 'docker rm -fv "$cid" >/dev/null 2>&1' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
docker start "$cid" >/dev/null
# Require final server process, not the temporary initialization server.
ready=0
for n in $(seq 1 30); do
  if docker exec "$cid" sh -c 'test "$(cat /proc/1/comm)" = postgres && pg_isready -U postgres -d fixture' >/dev/null 2>&1; then
    ready=1; break
  fi
  sleep 1
done
test "$ready" = 1
for f in schema.sql serial.sql run.sh permissions.sql permissions-test.sql; do
  docker exec -i "$cid" sh -c "umask 077; cat > /tmp/$f" < "$f"
done
timeout 30s docker exec -e PGUSER=postgres -e PGDATABASE=fixture -w /tmp "$cid" \
  sh -c 'sh run.sh && psql -X -v ON_ERROR_STOP=1 -f permissions.sql -f permissions-test.sql'
