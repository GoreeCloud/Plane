#!/usr/bin/env python3
"""Disposable native Plane API/DB integration fixture. No production credentials or data."""
import os, sys, secrets, threading, time
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
os.environ.setdefault("DJANGO_SETTINGS_MODULE","plane.settings.test")
assert os.environ.get("POSTGRES_DB")=="plane_write_fixture"
assert os.environ.get("POSTGRES_HOST")=="127.0.0.1"
assert os.environ.get("REDIS_URL")=="redis://127.0.0.1:6379/0"
import django
django.setup()
from django.conf import settings
from django.utils import timezone
from django.core.management import call_command
from django.db import connection, connections, IntegrityError, transaction
from plane.db.models import User, Workspace, WorkspaceMember, Project, ProjectMember, State, Issue, APIToken
from rest_framework.test import APIClient
from plane.api.serializers.issue import IssueSerializer
assert settings.DATABASES["default"]["NAME"]=="plane_write_fixture"
assert settings.DATABASES["default"]["HOST"]=="127.0.0.1"
SOURCE="integration-managed"
def expect(v, message):
    if not v: raise AssertionError(message)
def code(r, expected, label):
    print(label, r.status_code, flush=True)
    expect(r.status_code in expected, label+" unexpected status")
    return r
def actor(label):
    u=User.objects.create(email=label+"@example.invalid",username=label,is_active=True)
    t=APIToken.objects.create(user=u,label="fixture",token=secrets.token_hex(24))
    return u,t.token
def workspace(u,slug):
    w=Workspace.objects.create(name=slug,owner=u,slug=slug)
    WorkspaceMember.objects.create(workspace=w,member=u,role=20)
    return w
def project(w,u,key):
    p=Project.objects.create(name=key,identifier=key,workspace=w,created_by=u)
    ProjectMember.objects.create(project=p,member=u,role=20,is_active=True)
    State.objects.create(name="Todo",workspace=w,project=p,group="backlog",default=True)
    return p
def client(token=None):
    c=APIClient()
    if token: c.credentials(HTTP_X_API_KEY=token)
    return c
def url(w,p):
    return f"/api/v1/workspaces/{w.slug}/projects/{p.id}/work-items/"
def payload(ref,title="Fixture issue",source=SOURCE):
    return {"name":title,"description_html":"<p>Synthetic fixture</p>","external_source":source,"external_id":ref}
def reject_sql(fn,label):
    try:
        with transaction.atomic(): fn()
    except IntegrityError:
        print(label,"denied",flush=True)
    else: raise AssertionError(label+" unexpectedly succeeded")
# Synthetic fixture only: patch native serializer at its actual save boundary.
from contextvars import ContextVar
from contextlib import ExitStack, contextmanager
from functools import wraps
from rest_framework.exceptions import PermissionDenied
from plane.api.views.issue import IssueListCreateAPIEndpoint, IssueDetailAPIEndpoint
from plane_reference_policy import Scope
from plane_provider_admission import evaluate

def set_grant(scope, active, token_id):
    # Test administrator only. Not a provider endpoint.
    with connection.cursor() as cur:
        cur.execute("""INSERT INTO public.gc_fixture_reference_grants
          (token_id,actor_id,workspace_id,project_id,active) VALUES (%s,%s,%s,%s,%s)
          ON CONFLICT (token_id,actor_id,workspace_id,project_id)
          DO UPDATE SET active=EXCLUDED.active""",
          [token_id,scope.actor,scope.workspace,scope.project,active])


def locked_grants(scope, request):
    if not connection.in_atomic_block:
        raise RuntimeError("grant lookup must share the write transaction")
    # Native authentication provides request.auth, never accept a payload key.
    # Lock and revalidate the exact token before looking up its grant.
    authenticated_token = request.auth
    if not isinstance(authenticated_token, str) or not authenticated_token:
        return frozenset()
    token = APIToken.objects.select_for_update().filter(
        token=authenticated_token, user_id=scope.actor, is_active=True,
    ).first()
    if token is None or (token.expired_at is not None and token.expired_at <= timezone.now()):
        return frozenset()
    if token.workspace_id is not None and str(token.workspace_id) != scope.workspace:
        return frozenset()
    with connection.cursor() as cur:
        cur.execute("""SELECT active FROM public.gc_fixture_reference_grants
          WHERE token_id=%s AND actor_id=%s AND workspace_id=%s AND project_id=%s FOR UPDATE""",
          [token.pk,scope.actor,scope.workspace,scope.project])
        row=cur.fetchone()
    # Waiting for the grant row can consume the remaining token lifetime.
    # The token lock prevents concurrent mutation, not passage of time.
    if token.expired_at is not None and token.expired_at <= timezone.now():
        return frozenset()
    return frozenset({scope}) if row and row[0] is True else frozenset()


@contextmanager
def fixture_admission():
    current_request = ContextVar("fixture_request", default=None)
    original_save = IssueSerializer.save
    def wrap(view):
        @wraps(view)
        def invoke(self, request, *args, **kwargs):
            token = current_request.set(request)
            try:
                return view(self, request, *args, **kwargs)
            finally:
                current_request.reset(token)
        return invoke
    def save(serializer, *args, **kwargs):
        request = current_request.get()
        if request is None:
            raise PermissionDenied("Fixture request context required")
        with transaction.atomic():
            project = Project.objects.get(pk=serializer.context["project_id"])
            locked = None
            if serializer.instance is not None:
                locked = Issue.objects.select_for_update().get(pk=serializer.instance.pk)
                serializer.instance = locked
            scope=Scope(str(request.user.id),str(project.workspace_id),str(project.pk))
            grants=locked_grants(scope, request)
            decision = evaluate(request, serializer, project, grants, locked_instance=locked)
            if not decision.startswith("allow-"):
                raise PermissionDenied("Reference admission denied")
            return original_save(serializer, *args, **kwargs)
    with ExitStack() as stack:
        for cls, method in [(IssueListCreateAPIEndpoint, "post"), (IssueDetailAPIEndpoint, "put"), (IssueDetailAPIEndpoint, "patch")]:
            stack.enter_context(patch.object(cls, method, wrap(getattr(cls, method))))
        stack.enter_context(patch.object(IssueSerializer, "save", save))
        yield


def main():
    # Explicit optional speed-up for retry only; full migrated-schema mode is the default.
    if os.environ.get("GC_FIXTURE_MODEL_SYNC") == "1":
        from django.apps import apps
        from django.test.utils import override_settings
        modules={app.label:None for app in apps.get_app_configs()}
        with override_settings(MIGRATION_MODULES=modules):
            call_command("migrate",run_syncdb=True,interactive=False,verbosity=0)
        print("model-sync schema (not historical migration replay)",flush=True)
    else:
        call_command("migrate",interactive=False,verbosity=1)
    print("native migrations complete",flush=True)
    with connection.cursor() as c:
        c.execute("SELECT current_database(),count(*) FROM public.issues")
        expect(c.fetchone()==("plane_write_fixture",0),"not fresh")
        c.execute("CREATE TABLE public.gc_synthetic_fixture_marker(marker text PRIMARY KEY)")
        c.execute("INSERT INTO public.gc_synthetic_fixture_marker VALUES ('fresh-plane-synthetic-v1')")
        c.execute(Path("/tmp/fixture-migration.sql").read_text())
    print("fixture DDL applied to native schema",flush=True)
    with patch("celery.app.task.Task.delay"):
        owner,key=actor("fixtureowner"); outsider,otherkey=actor("fixtureoutsider")
        w=workspace(owner,"fixture-workspace"); w2=workspace(owner,"fixture-other")
        p=project(w,owner,"ONE"); q=project(w,owner,"TWO"); p2=project(w2,owner,"THREE")
        base=url(w,p); second=url(w,q); other=url(w2,p2); c=client(key)
        grants=frozenset(Scope(str(owner.id),str(proj.workspace_id),str(proj.id)) for proj in (p,q,p2))
        token_id=APIToken.objects.get(token=key).pk
        for grant in grants:
            set_grant(grant, True, token_id)
        with fixture_admission():
            created=code(c.post(base,payload("REF-NATIVE"),format="json"),{201},"native create")
            iid=created.data["id"]
            expect(created.data["external_source"]==SOURCE and created.data["external_id"]=="REF-NATIVE","create reference missing")
            detail=base+str(iid)+"/"
            for r in (c.get(detail),c.get(base,{"external_source":SOURCE,"external_id":"REF-NATIVE"})):
                code(r,{200},"native independent readback")
                expect(str(r.data["id"])==str(iid) and r.data["external_id"]=="REF-NATIVE" and r.data["external_source"]==SOURCE,"readback mismatch")
            code(c.post(base,payload("REF-NATIVE"),format="json"),{409},"same-project duplicate")
            code(c.post(second,payload("REF-NATIVE"),format="json"),{400,403,409},"cross-project duplicate")
            code(c.post(other,payload("REF-NATIVE"),format="json"),{201},"independent workspace")
            code(client(otherkey).post(base,payload("REF-FOREIGN"),format="json"),{401,403,404},"foreign actor create")
            code(client(otherkey).get(detail),{401,403,404},"foreign actor read")
            code(client().post(base,payload("REF-NOAUTH"),format="json"),{401,403},"anonymous create")
            code(c.patch(detail,{"name":"Fixture updated"},format="json"),{200},"ordinary owned update")
            code(c.patch(detail,{"external_source":"other-source"},format="json"),{400,403,409},"owned source immutable")
            code(c.patch(detail,{"external_id":"REF-CHANGED"},format="json"),{400,403,409},"owned ref immutable")
            unowned=code(c.post(base,payload("REF-OTHER","Other issue","other-source"),format="json"),{201},"ordinary foreign source")
            code(c.patch(base+str(unowned.data["id"])+"/",{"external_source":SOURCE},format="json"),{400,403,409},"source-only adoption denied")
            code(c.post(base,payload("plane-lower"),format="json"),{400,403,409},"invalid reference denied")
            # DB boundary must reject aliases even outside the patched API.
            for alias in (" integration-managed ", "INTEGRATION-MANAGED", "\u00a0integration-managed\u2003"):
                reject_sql(lambda: Issue.objects.filter(pk=unowned.data["id"]).update(external_source=alias),
                           "direct database namespace alias adoption")
            no_grant_project=project(w,owner,"NOGRANT")
            code(c.post(url(w,no_grant_project),payload("REF-OWNER-NOGRANT"),format="json"),{403},"owner without project grant")
            code(c.post(url(w,no_grant_project),payload("REF-OWNER-ORDINARY",source="other-source"),format="json"),{201},"owner ordinary create without grant")

            reject_sql(lambda: Issue.objects.filter(pk=iid).update(project=q),"project move")
            reject_sql(lambda: Issue.objects.filter(pk=iid).update(external_id=None),"reference clear")
            reject_sql(lambda: Issue.objects.filter(pk=iid)._raw_delete("default"),"hard deletion")
            with connection.cursor() as cur:
                cur.execute("UPDATE public.issues SET archived_at=current_date, deleted_at=now() WHERE id=%s",[iid])
            code(c.post(base,payload("REF-NATIVE"),format="json"),{400,403,409},"tombstone reuse denied")
            # Both native requests pass the API exists check before either save, using
            # the real serializer save/model transaction after the test-only barrier.
            barrier=threading.Barrier(2,timeout=10)
            original=IssueSerializer.save
            def synchronized(serializer,*args,**kwargs):
                if serializer.validated_data.get("external_id")=="REF-RACE":
                    barrier.wait()
                return original(serializer,*args,**kwargs)
            def submit(route):
                try:
                    return client(key).post(route,payload("REF-RACE"),format="json").status_code
                finally: connections.close_all()
            with patch.object(IssueSerializer,"save",synchronized),ThreadPoolExecutor(max_workers=2) as pool:
                a=pool.submit(submit,base); b=pool.submit(submit,base)
                statuses=sorted([a.result(timeout=20),b.result(timeout=20)])
            print("native same-project concurrent POST",statuses,flush=True)
            expect(statuses in ([201,400],[201,409]),"race statuses")
            with connection.cursor() as cur:
                cur.execute("SELECT count(*) FROM public.issues WHERE workspace_id=%s AND external_source=%s AND external_id='REF-RACE'",[w.id,SOURCE])
                expect(cur.fetchone()[0]==1,"race duplicate")
            # Existing authorized project member, not workspace owner.
            WorkspaceMember.objects.create(workspace=w,member=outsider,role=15)
            ProjectMember.objects.create(project=p,member=outsider,role=15,is_active=True)
            member_result=client(otherkey).post(base,payload("REF-MEMBER"),format="json")
            code(member_result,{403},"ordinary member reserved-source POST")
            with connection.cursor() as cur:
                cur.execute("SELECT count(*) FROM public.issues WHERE workspace_id=%s AND external_source=%s AND external_id='REF-MEMBER'",[w.id,SOURCE])
                expect(cur.fetchone()[0]==0,"member wrote reserved reference")
            code(client(otherkey).post(base,payload("REF-FORGED") | {"created_by":str(owner.id)},format="json"),{403},"forged actor denied")
            code(client(otherkey).post(base,payload("REF-MEMBER-ORDINARY",source="other-source"),format="json"),{201},"ordinary member ordinary create")
            # A second key for the very same actor is not the designated key.
            alternate=APIToken.objects.create(user=owner,label="alternate fixture",token=secrets.token_hex(24))
            code(client(alternate.token).post(base,payload("REF-OTHER-KEY"),format="json"),{403},"same actor ungranted key denied")
            code(client(alternate.token).post(base,payload("REF-OTHER-KEY-ORDINARY",source="other-source"),format="json"),{201},"same actor ordinary write preserved")
            expect(not Issue.objects.filter(workspace=w,external_source=SOURCE,external_id="REF-OTHER-KEY").exists(),"ungranted key persisted reference")
            bound=APIToken.objects.create(user=owner,workspace=w,label="workspace fixture",token=secrets.token_hex(24))
            set_grant(Scope(str(owner.id),str(w.id),str(p.id)),True,bound.pk)
            set_grant(Scope(str(owner.id),str(w2.id),str(p2.id)),True,bound.pk)
            code(client(bound.token).post(base,payload("REF-BOUND-KEY"),format="json"),{201},"workspace-bound granted key accepted")
            code(client(bound.token).post(other,payload("REF-WRONG-WORKSPACE-KEY"),format="json"),{403},"workspace-bound key outside workspace denied")
            expect(not Issue.objects.filter(workspace=w2,external_source=SOURCE,external_id="REF-WRONG-WORKSPACE-KEY").exists(),"wrong workspace key persisted reference")
            # Native authentication has completed when the serializer boundary
            # is reached. Disable the designated token before its row lock.
            lifecycle_scope=Scope(str(owner.id),str(w.id),str(p.id))
            entered_token=threading.Event()
            resume_token=threading.Event()
            lifecycle_lookup=locked_grants
            def pause_token(value, request):
                if value==lifecycle_scope:
                    entered_token.set()
                    expect(resume_token.wait(10),"token lifecycle fixture timed out")
                return lifecycle_lookup(value,request)
            def lifecycle_submit(token, ref):
                try:
                    return client(token).post(base,payload(ref),format="json").status_code
                finally:
                    connections.close_all()
            with ThreadPoolExecutor(max_workers=1) as pool:
                with patch(__name__+".locked_grants",pause_token):
                    contender=pool.submit(lifecycle_submit,bound.token,"REF-TOKEN-DISABLED-RACE")
                    try:
                        expect(entered_token.wait(10),"native request did not authenticate")
                        APIToken.objects.filter(pk=bound.pk).update(is_active=False)
                    finally:
                        resume_token.set()
                    expect(contender.result(timeout=15)==403,"disabled in-flight token was not denied")
            code(client(bound.token).post(base,payload("REF-TOKEN-DISABLED"),format="json"),{401,403},"disabled token denied")
            APIToken.objects.filter(pk=bound.pk).update(is_active=True)
            code(client(bound.token).post(base,payload("REF-TOKEN-REENABLED"),format="json"),{201},"explicit token reenable accepted")
            print("authenticated token disable race passed",flush=True)

            # Hold only the grant row. The native writer must reach that lock
            # before expiry; then expiry must be checked again after it wakes.
            expiring=APIToken.objects.create(user=owner,workspace=w,label="expiry fixture",
                token=secrets.token_hex(24),expired_at=timezone.now()+timedelta(seconds=4))
            set_grant(lifecycle_scope,True,expiring.pk)
            expiry_entered=threading.Event()
            expiry_pid=[]
            def observe_expiry(value,request):
                if value==lifecycle_scope:
                    with connection.cursor() as cur:
                        cur.execute("SELECT pg_backend_pid()")
                        expiry_pid.append(cur.fetchone()[0])
                    expiry_entered.set()
                return lifecycle_lookup(value,request)
            with ThreadPoolExecutor(max_workers=1) as pool:
                with patch(__name__+".locked_grants",observe_expiry):
                    with transaction.atomic():
                        set_grant(lifecycle_scope,True,expiring.pk)
                        contender=pool.submit(lifecycle_submit,expiring.token,"REF-TOKEN-EXPIRY-RACE")
                        expect(expiry_entered.wait(3),"expiry writer did not authenticate")
                        blocked=False
                        until=time.monotonic()+2
                        while time.monotonic()<until and timezone.now()<expiring.expired_at:
                            with connection.cursor() as cur:
                                cur.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))",[expiry_pid[0]])
                                blocked=cur.fetchone()[0]
                            if blocked: break
                            time.sleep(.05)
                        expect(blocked,"expiry writer did not reach grant lock before expiry")
                        while timezone.now()<=expiring.expired_at:
                            time.sleep(.05)
                    expect(contender.result(timeout=15)==403,"expired in-flight token was not denied")
            code(client(expiring.token).post(base,payload("REF-TOKEN-EXPIRED"),format="json"),{401,403},"expired token denied")
            expect(not Issue.objects.filter(workspace=w,external_source=SOURCE,external_id__in=[
                "REF-TOKEN-DISABLED-RACE","REF-TOKEN-DISABLED","REF-TOKEN-EXPIRY-RACE","REF-TOKEN-EXPIRED"]).exists(),"invalid token reference persisted")
            print("token expiry during grant lock wait passed",flush=True)
            # Revocation must be serialized against an in-flight native create.
            scope=Scope(str(owner.id),str(w.id),str(p.id))
            entered=threading.Event()
            worker_pid=[]
            original_lookup=locked_grants
            def observe_lookup(value, request):
                if value == scope:
                    with connection.cursor() as cur:
                        cur.execute("SELECT pg_backend_pid()")
                        worker_pid.append(cur.fetchone()[0])
                    entered.set()
                return original_lookup(value, request)
            def revoked_submit():
                try:
                    return client(key).post(base,payload("REF-REVOKE-RACE"),format="json").status_code
                finally:
                    connections.close_all()
            with ThreadPoolExecutor(max_workers=1) as pool:
                with patch(__name__+".locked_grants",observe_lookup):
                    with transaction.atomic():
                        set_grant(scope,False,token_id)
                        contender=pool.submit(revoked_submit)
                        expect(entered.wait(10),"writer did not reach grant lookup")
                        deadline=time.monotonic()+5
                        blocked=False
                        while time.monotonic()<deadline:
                            with connection.cursor() as cur:
                                cur.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))",[worker_pid[0]])
                                blocked=cur.fetchone()[0]
                            if blocked: break
                            time.sleep(.05)
                        expect(blocked,"writer did not wait for grant revocation")
                    expect(contender.result(timeout=15)==403,"revoked in-flight writer was not denied")
            print("revocation lock ordering and in-flight denial passed",flush=True)
            code(c.post(base,payload("REF-REVOKED"),format="json"),{403},"revoked grant denied")
            code(c.post(second,payload("REF-OTHER-GRANT"),format="json"),{201},"separate project grant preserved")
            code(c.post(base,payload("REF-REVOKED-ORDINARY",source="other-source"),format="json"),{201},"ordinary write after revocation")
            set_grant(scope,True,token_id)
            code(c.post(base,payload("REF-REGRANTED"),format="json"),{201},"explicit regrant accepted")
            expect(not Issue.objects.filter(workspace=w,external_source=SOURCE,
                external_id__in=["REF-REVOKE-RACE","REF-REVOKED"]).exists(),"revoked references persisted")

        print("NATIVE_PLANE_FIXTURE_PASSED",flush=True)
if __name__=="__main__":
    main()
