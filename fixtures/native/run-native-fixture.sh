#!/bin/bash
# Run only on a Docker host with the exact reviewed local images; no pulls, no live data.
set -euo pipefail
root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
for file in "$root/fixture-migration.sql" "$root/native_api_fixture.py" "$root/../../plane_reference_policy.py" "$root/../../plane_provider_admission.py"; do test -s "$file"; done
db= cache=
cleanup() { if test -n "$cache"; then docker stop -t 1 "$cache" >/dev/null 2>&1 || true; fi; if test -n "$db"; then docker stop -t 1 "$db" >/dev/null 2>&1 || true; fi; }
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
db=$(docker run -d --rm --pull never --network none --read-only --user 70:70 --cap-drop ALL --security-opt no-new-privileges --memory 512m --cpus 1 --pids-limit 96 --tmpfs /var/lib/postgresql/data:rw,noexec,nosuid,nodev,size=384m,uid=70,gid=70,mode=0700 --tmpfs /var/run/postgresql:rw,noexec,nosuid,nodev,size=8m,uid=70,gid=70,mode=0700 --tmpfs /tmp:rw,noexec,nosuid,nodev,size=16m,uid=70,gid=70,mode=0700 --entrypoint sh sha256:f506c9c47418b6aea3cba83f1d922dac7cc5421646a8107f9535a9c4b6b18f22 -c 'initdb -D /var/lib/postgresql/data --auth=trust --no-locale -E UTF8 >/tmp/init.log 2>&1; exec postgres -D /var/lib/postgresql/data -h 127.0.0.1 -c max_connections=20 -c shared_buffers=32MB')
ready=0
for n in $(seq 1 50); do
 if docker exec "$db" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; then ready=1; break; fi
 sleep .2
done
test "$ready" = 1
docker exec "$db" createdb -h 127.0.0.1 -U postgres plane_write_fixture
cache=$(docker run -d --rm --pull never --network "container:$db" --read-only --user 999:999 --cap-drop ALL --security-opt no-new-privileges --memory 64m --cpus .5 --pids-limit 32 --tmpfs /data:rw,noexec,nosuid,nodev,size=8m,uid=999,gid=999,mode=0700 --entrypoint valkey-server sha256:f69cdf2891276d59f53825fff84f1401af9455a5a7be9f3cf21848c360e8de65 --bind 127.0.0.1 --save '' --appendonly no)
# The backend joins the network-none DB's namespace: loopback only.
# Stream the two reviewed text files, no host mounts or real credentials.
python3 - "$root" <<'PY' | docker run --rm -i --pull never --network "container:$db" --read-only --user 65534:65534 --cap-drop ALL --security-opt no-new-privileges --memory 1536m --cpus 2 --pids-limit 128 --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777 -e PYTHONDONTWRITEBYTECODE=1 -e DJANGO_SETTINGS_MODULE=plane.settings.test -e POSTGRES_DB=plane_write_fixture -e POSTGRES_USER=postgres -e POSTGRES_HOST=127.0.0.1 -e REDIS_URL=redis://127.0.0.1:6379/0 -e AWS_EC2_METADATA_DISABLED=true -e AWS_ACCESS_KEY_ID=synthetic-fixture -e AWS_SECRET_ACCESS_KEY=synthetic-fixture -e AWS_REGION=us-east-1 -e AWS_S3_BUCKET_NAME=synthetic-fixture -e GC_FIXTURE_MODEL_SYNC="${GC_FIXTURE_MODEL_SYNC:-0}" -e ALLOWED_HOSTS=testserver -e APP_BASE_URL=http://testserver -e WEB_URL=http://testserver --workdir /code --entrypoint python sha256:2ed2944d1b7f0bbfe20cbb10bdb3ebaab4d7dd8c979f454e19d53bfa0deb749c -
import pathlib,sys
p=pathlib.Path(sys.argv[1])
sql=(p/'fixture-migration.sql').read_text()
test=(p/'native_api_fixture.py').read_text()
print("from pathlib import Path\nPath('/tmp/fixture-migration.sql').write_text("+repr(sql)+")\nimport sys\nsys.path.insert(0,'/tmp')\n"+ "\n".join("Path('/tmp/"+name+"').write_text("+repr((p.parent.parent/name).read_text())+")" for name in ("plane_reference_policy.py","plane_provider_admission.py"))+"\n"+test)
PY
