#!/bin/sh
# Run only against a newly created isolated fixture database via psql.
set -eu
psql -X -v ON_ERROR_STOP=1 -f schema.sql -f serial.sql
a=00000000-0000-0000-0000-000000000001
w=00000000-0000-0000-0000-000000000002
p=00000000-0000-0000-0000-000000000003
q=00000000-0000-0000-0000-000000000004
one=00000000-0000-0000-0000-000000000020
two=00000000-0000-0000-0000-000000000021
work=$(mktemp -d)
trap 'rm -f "$work/one" "$work/two"; rmdir "$work"' EXIT
psql -X -qAt -v ON_ERROR_STOP=1 -c "BEGIN; SELECT fixture.register('$a','$w','$p','integration-managed','REF-RACE','$one'); SELECT pg_sleep(1); COMMIT;" > "$work/one" &
pid1=$!
psql -X -qAt -v ON_ERROR_STOP=1 -c "SELECT fixture.register('$a','$w','$q','integration-managed','REF-RACE','$two');" > "$work/two" &
pid2=$!
wait "$pid1"; wait "$pid2"
test "$(cat "$work/one" "$work/two" | grep -E '^(created|conflict)$' | sort | tr '\n' ' ')" = 'conflict created '
test "$(psql -X -qAt -v ON_ERROR_STOP=1 -c "SELECT count(*) FROM fixture.registrations WHERE reference='REF-RACE'")" = 1
echo 'concurrent registration: one created, one conflict, one row'
