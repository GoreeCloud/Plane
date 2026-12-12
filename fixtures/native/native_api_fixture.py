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
from django.db import connection, connections, IntegrityError, OperationalError, transaction
from plane.db.models import User, Workspace, WorkspaceMember, Project, ProjectMember, State, Issue, APIToken
from rest_framework.test import APIClient
from plane.api.serializers.issue import IssueSerializer
from plane.api.views.project import ProjectListCreateAPIEndpoint
from plane.db.models.project import ROLE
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
from rest_framework.exceptions import APIException, PermissionDenied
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
    # A previously granted actor must still be an eligible project member.
    # Revalidate under row locks after native permissions and before the grant.
    workspace_member = WorkspaceMember.objects.select_for_update().filter(
        workspace_id=scope.workspace, member_id=scope.actor, is_active=True,
        role__in=[ROLE.ADMIN.value, ROLE.MEMBER.value],
    ).first()
    if workspace_member is None:
        return frozenset()
    project_member = ProjectMember.objects.select_for_update().filter(
        workspace_id=scope.workspace, project_id=scope.project,
        member_id=scope.actor, is_active=True,
        role__in=[ROLE.ADMIN.value, ROLE.MEMBER.value],
    ).first()
    if project_member is None:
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


class AdmissionBusy(APIException):
    status_code = 503
    default_detail = "Admission temporarily unavailable; verify outcome before any new write."
    default_code = "admission_busy"


def bounded_admission():
    # Transaction-local statement/lock limits, never session-wide settings.
    if not connection.in_atomic_block:
        raise RuntimeError("bounded admission requires a transaction")
    with connection.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout = '6s'")
        cur.execute("SET LOCAL statement_timeout = '15s'")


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
        try:
            with transaction.atomic():
                bounded_admission()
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
        except OperationalError as exc:
            # The atomic block has exited/rolled back before classification.
            # Only PostgreSQL lock/statement cancellation is mapped to 503.
            cause = exc.__cause__
            if getattr(cause, "sqlstate", getattr(cause, "pgcode", None)) in {"55P03", "57014"}:
                raise AdmissionBusy() from None
            raise
    with ExitStack() as stack:
        for cls, method in [(IssueListCreateAPIEndpoint, "post"), (IssueDetailAPIEndpoint, "put"), (IssueDetailAPIEndpoint, "patch")]:
            stack.enter_context(patch.object(cls, method, wrap(getattr(cls, method))))
        stack.enter_context(patch.object(IssueSerializer, "save", save))
        yield


def project_url(workspace):
    return f"/api/v1/workspaces/{workspace.slug}/projects/"


def project_payload(name, identifier):
    return {"name": name, "identifier": identifier, "description": "Synthetic project qualification"}


def project_rows(workspace, *, name=None, identifier=None):
    rows=Project.objects.filter(workspace=workspace,deleted_at__isnull=True)
    if name is not None:
        rows=rows.filter(name=name)
    if identifier is not None:
        rows=rows.filter(identifier=identifier)
    return rows


def verify_project(workspace, owner, name, identifier, key, response):
    expect(response.status_code==201,"project creation failed")
    from uuid import UUID
    uid=UUID(str(response.data["id"]))
    expect(response.data["identifier"]==identifier and response.data["name"]==name,
           "project create response identity mismatch")
    row=project_rows(workspace,name=name,identifier=identifier).get(pk=uid)
    expect(ProjectMember.objects.filter(project=row,member=owner,
           role=ROLE.ADMIN.value,is_active=True).count()==1,"creator role missing")
    expect(State.objects.filter(project=row,workspace=workspace).count()>0,"default states missing")
    got=code(client(key).get(project_url(workspace)+str(uid)+"/"),{200},"independent project UUID readback")
    expect(str(got.data["id"])==str(uid) and got.data["identifier"]==identifier and
           got.data["name"]==name,"project readback mismatch")
    return row


def project_token_admission(request, workspace):
    """Candidate only: lock native token and membership before project creation."""
    if not connection.in_atomic_block:
        raise RuntimeError("project admission requires a transaction")
    key=request.auth
    if not isinstance(key,str) or not key or not request.user.is_authenticated:
        return False
    token=APIToken.objects.select_for_update().filter(
        token=key,user_id=request.user.pk,is_active=True).first()
    if token is None or (token.workspace_id is not None and token.workspace_id!=workspace.pk):
        return False
    member=WorkspaceMember.objects.select_for_update().filter(
        workspace=workspace,member_id=request.user.pk,is_active=True,
        role__in=[ROLE.ADMIN.value,ROLE.MEMBER.value]).first()
    return member is not None and (token.expired_at is None or token.expired_at>timezone.now())


@contextmanager
def fixture_project_admission():
    # Test-only view wrapper; never installed on the running service.
    original=ProjectListCreateAPIEndpoint.post
    @wraps(original)
    def guarded(view,request,slug):
        with transaction.atomic():
            workspace=Workspace.objects.filter(slug=slug).first()
            if workspace is None or not project_token_admission(request,workspace):
                raise PermissionDenied("Project admission denied")
            return original(view,request,slug)
    with patch.object(ProjectListCreateAPIEndpoint,"post",guarded):
        yield


def qualify_project_creation(owner,key,w,w2):
    # Independent native project route qualification, not the work-item wrapper.
    route=project_url(w)
    primary=client(key)
    result=primary.post(route,project_payload("Fixture route project","pqual"),format="json")
    row=verify_project(w,owner,"Fixture route project","PQUAL",key,result)
    expect(row.network==2,"native project default visibility changed")
    print("native project visibility workspace-visible",flush=True)
    # Ambiguous success recovery: perform fresh read by known exact identity,
    # not an automatic retry of a create with an uncertain outcome.
    replay=primary.post(route,project_payload("Fixture route project","PQUAL"),format="json")
    code(replay,{400,409},"native exact project duplicate")
    code(primary.post(route,project_payload("Fixture other name","PQUAL"),format="json"),
         {400,409},"native project identifier conflict")
    code(primary.post(route,project_payload("Fixture route project","PDIFF"),format="json"),
         {400,409},"native project name conflict")
    expect(project_rows(w,identifier="PQUAL").count()==1,"duplicate project identifier")
    expect(project_rows(w,name="Fixture route project").count()==1,"duplicate project name")
    expect(not project_rows(w,identifier="PDIFF").exists(),"name conflict committed")
    other=primary.post(project_url(w2),project_payload("Fixture route project","PQUAL"),format="json")
    verify_project(w2,owner,"Fixture route project","PQUAL",key,other)

    foreign,foreign_key=actor("fixtureprojectforeign")
    guest,guest_key=actor("fixtureprojectguest")
    WorkspaceMember.objects.create(workspace=w,member=guest,role=ROLE.GUEST.value,is_active=True)
    code(client().post(route,project_payload("Fixture anonymous","PANON"),format="json"),{401,403},"anonymous project create denied")
    code(client(foreign_key).post(route,project_payload("Fixture foreign","PFOR"),format="json"),{401,403,404},"foreign project create denied")
    code(client(guest_key).post(route,project_payload("Fixture guest","PGUEST"),format="json"),{401,403},"guest project create denied")
    member,member_key=actor("fixtureprojectmember")
    membership=WorkspaceMember.objects.create(workspace=w,member=member,role=ROLE.MEMBER.value,is_active=True)
    ordinary=client(member_key).post(route,project_payload("Fixture member","PMEMBER"),format="json")
    verify_project(w,member,"Fixture member","PMEMBER",member_key,ordinary)
    WorkspaceMember.objects.filter(pk=membership.pk).update(is_active=False)
    code(client(member_key).post(route,project_payload("Fixture inactive","PINACTIVE"),format="json"),{401,403},"inactive member project create denied")
    expect(not project_rows(w,identifier="PANON").exists() and
           not project_rows(w,identifier="PFOR").exists() and
           not project_rows(w,identifier="PGUEST").exists() and
           not project_rows(w,identifier="PINACTIVE").exists(),"denied project persisted")

    # Force both real native requests to reach the insert boundary.
    # Distinct keys for the same actor avoid incidental last-used token locking.
    alternate=APIToken.objects.create(user=owner,label="project race fixture",token=secrets.token_hex(24))
    manager=Project.objects
    original_create=manager.create
    for mode,identifier_a,identifier_b,name_a,name_b in (
        ("identifier","PRACEID","PRACEID","Fixture race first","Fixture race second"),
        ("name","PRACEN1","PRACEN2","Fixture race name","Fixture race name"),
    ):
        barrier=threading.Barrier(2,timeout=10)
        def synchronized_create(*args,**kwargs):
            if kwargs.get("identifier") in (identifier_a,identifier_b):
                barrier.wait()
            return original_create(*args,**kwargs)
        def submit(token,name,identifier):
            try:
                return client(token).post(route,project_payload(name,identifier),format="json").status_code
            finally:
                connections.close_all()
        with patch.object(manager,"create",synchronized_create),ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(submit,key,name_a,identifier_a)
            b=pool.submit(submit,alternate.token,name_b,identifier_b)
            statuses=sorted([a.result(timeout=20),b.result(timeout=20)])
        print("native project concurrent "+mode,statuses,flush=True)
        expect(statuses in ([201,400],[201,409]),"project race returned unexpected status")
        winners=(project_rows(w,identifier=identifier_a) if mode=="identifier"
                 else project_rows(w,name=name_a))
        expect(winners.count()==1,"project race duplicate or missing")
        winner=winners.get()
        expect(ProjectMember.objects.filter(project=winner,member=owner,role=ROLE.ADMIN.value).count()==1,
               "race winner creator membership invalid")
        expect(State.objects.filter(project=winner).exists(),"race winner missing default states")

    bound=APIToken.objects.create(user=owner,workspace=w,label="bound project fixture",token=secrets.token_hex(24))
    # Record actual native behavior without assuming that workspace binding
    # is enforced by the upstream authentication implementation.
    baseline=client(bound.token).post(project_url(w2),project_payload("Fixture bound baseline","PBASELINE"),format="json")
    print("native workspace-bound key outside workspace observation",baseline.status_code,flush=True)
    expect(baseline.status_code in (201,401,403),"unexpected native workspace-bound result")
    expect(project_rows(w2,identifier="PBASELINE").count()==(1 if baseline.status_code==201 else 0),
           "native bound-key observation mismatch")
    with fixture_project_admission():
        valid=client(bound.token).post(route,project_payload("Fixture bound project","PBOUND"),format="json")
        verify_project(w,owner,"Fixture bound project","PBOUND",bound.token,valid)
        code(client(bound.token).post(project_url(w2),project_payload("Fixture guarded project","PGUARD"),format="json"),
             {403},"guarded workspace-bound key outside workspace denied")
        expect(not project_rows(w2,identifier="PGUARD").exists(),"guarded project persisted")
        # Membership removal after initial provider permission check.
        active=WorkspaceMember.objects.create(workspace=w,member=foreign,role=ROLE.MEMBER.value,is_active=True)
        entered=threading.Event()
        resume=threading.Event()
        original_admit=project_token_admission
        def paused(request,workspace):
            if request.user.pk==foreign.pk:
                entered.set()
                expect(resume.wait(10),"project membership fixture timed out")
            return original_admit(request,workspace)
        def revoked_submit():
            try:
                return client(foreign_key).post(route,project_payload("Fixture removed member","PREMOVED"),format="json").status_code
            finally:
                connections.close_all()
        with patch(__name__+".project_token_admission",paused),ThreadPoolExecutor(max_workers=1) as pool:
            pending=pool.submit(revoked_submit)
            try:
                expect(entered.wait(10),"project request did not reach admission")
                WorkspaceMember.objects.filter(pk=active.pk).update(is_active=False)
            finally:
                resume.set()
            expect(pending.result(timeout=15)==403,"removed member project creation was not denied")
        expect(not project_rows(w,identifier="PREMOVED").exists(),"removed member project persisted")
        print("guarded project membership revocation race passed",flush=True)
    print("NATIVE_PROJECT_CREATION_FIXTURE_PASSED",flush=True)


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
        qualify_project_creation(owner,key,w,w2)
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
            # A grant cannot outlive actual eligible workspace/project membership.
            member_scope=Scope(str(outsider.pk),str(w.pk),str(p.pk))
            member_token=APIToken.objects.get(token=otherkey)
            set_grant(member_scope,True,member_token.pk)
            code(client(otherkey).post(base,payload("REF-MEMBER-GRANTED"),format="json"),{201},
                 "eligible granted member accepted")
            member_row=ProjectMember.objects.get(project=p,member=outsider)
            workspace_row=WorkspaceMember.objects.get(workspace=w,member=outsider)
            original_membership_lookup=locked_grants
            for field, model, row, value, restored, ref in (
                ("is_active",ProjectMember,member_row,False,True,"REF-PROJECT-REMOVED"),
                ("role",ProjectMember,member_row,ROLE.GUEST.value,ROLE.MEMBER.value,"REF-PROJECT-DOWNGRADED"),
                ("is_active",WorkspaceMember,workspace_row,False,True,"REF-WORKSPACE-REMOVED"),
            ):
                entered=threading.Event()
                resume=threading.Event()
                def pause_membership(scope,request):
                    if scope==member_scope:
                        entered.set()
                        expect(resume.wait(10),"membership pause timed out")
                    return original_membership_lookup(scope,request)
                def member_submit():
                    try:
                        return client(otherkey).post(base,payload(ref),format="json").status_code
                    finally:
                        connections.close_all()
                try:
                    with patch(__name__+".locked_grants",pause_membership),ThreadPoolExecutor(max_workers=1) as pool:
                        pending=pool.submit(member_submit)
                        try:
                            expect(entered.wait(10),"request did not pass initial permission")
                            model.objects.filter(pk=row.pk).update(**{field:value})
                        finally:
                            resume.set()
                        expect(pending.result(timeout=15)==403,"stale membership admitted reserved write")
                    expect(not Issue.objects.filter(workspace=w,external_source=SOURCE,external_id=ref).exists(),
                           "denied membership write persisted")
                    print("membership race denied",ref,flush=True)
                finally:
                    model.objects.filter(pk=row.pk).update(**{field:restored})
            code(client(otherkey).post(base,payload("REF-MEMBER-RESTORED"),format="json"),{201},
                 "restored eligible member accepted")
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

            # Hold an active grant beyond the candidate's lock timeout.
            # Prove actual PostgreSQL blocking, refusal before holder release,
            # no partial record, and a later independently authorized write.
            timeout_entered=threading.Event()
            timeout_pid=[]
            original_timeout_lookup=locked_grants
            def observe_timeout(value,request):
                if value==scope:
                    with connection.cursor() as cur:
                        cur.execute("SELECT pg_backend_pid()")
                        timeout_pid.append(cur.fetchone()[0])
                    timeout_entered.set()
                return original_timeout_lookup(value,request)
            def timeout_submit():
                try:
                    started=time.monotonic()
                    result=client(key).post(base,payload("REF-LOCK-TIMEOUT"),format="json")
                    return result.status_code,time.monotonic()-started
                finally:
                    connections.close_all()
            with patch(__name__+".locked_grants",observe_timeout),ThreadPoolExecutor(max_workers=1) as pool:
                with transaction.atomic():
                    set_grant(scope,True,token_id)
                    pending=pool.submit(timeout_submit)
                    expect(timeout_entered.wait(10),"timeout writer did not reach admission")
                    deadline=time.monotonic()+4
                    blocked=False
                    while time.monotonic()<deadline:
                        with connection.cursor() as cur:
                            cur.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))",[timeout_pid[0]])
                            blocked=cur.fetchone()[0]
                        if blocked: break
                        time.sleep(.05)
                    expect(blocked,"timeout writer did not wait for grant lock")
                    status,elapsed=pending.result(timeout=12)
                    expect(status==503 and 5<=elapsed<12,"bounded lock timeout response invalid")
                    print("bounded grant lock refusal",status,round(elapsed,2),"seconds",flush=True)
            expect(not Issue.objects.filter(workspace=w,external_source=SOURCE,
                external_id="REF-LOCK-TIMEOUT").exists(),"timed out write persisted")
            code(c.post(base,payload("REF-AFTER-TIMEOUT"),format="json"),{201},
                 "independent write after lock timeout")


            # Exercise actual PostgreSQL statement cancellation after insert,
            # before the candidate transaction can commit. Never retry the
            # cancelled request. Verify rollback via independent API and DB reads.
            original_create=IssueSerializer.create
            insert_observed=[]
            def delayed_create(serializer,validated_data):
                item=original_create(serializer,validated_data)
                if validated_data.get("external_id")=="REF-STATEMENT-TIMEOUT":
                    expect(connection.in_atomic_block,"insert outside admission transaction")
                    expect(Issue.objects.filter(pk=item.pk).exists(),"insert was not observed")
                    insert_observed.append(str(item.pk))
                    with connection.cursor() as cur:
                        cur.execute("SHOW statement_timeout")
                        expect(cur.fetchone()[0]=="15s","statement timeout not configured")
                        cur.execute("SELECT pg_sleep(16)")
                    raise AssertionError("statement was not cancelled")
                return item
            with patch.object(IssueSerializer,"create",delayed_create):
                started=time.monotonic()
                result=code(c.post(base,payload("REF-STATEMENT-TIMEOUT"),format="json"),{503},
                            "statement cancellation after insert")
                elapsed=time.monotonic()-started
            expect(len(insert_observed)==1 and 14<=elapsed<25,"statement cancellation bounds invalid")
            expect(not Issue.objects.filter(pk=insert_observed[0]).exists(),"cancelled row persisted")
            expect(not Issue.objects.filter(workspace=w,external_source=SOURCE,
                external_id="REF-STATEMENT-TIMEOUT").exists(),"cancelled reference persisted")
            code(client(key).get(base+insert_observed[0]+"/"),{404},"cancelled UUID absent on API readback")
            code(c.post(base,payload("REF-AFTER-STATEMENT-TIMEOUT"),format="json"),{201},
                 "independent write after statement cancellation")
            print("statement cancellation rollback passed",round(elapsed,2),"seconds",flush=True)

        print("NATIVE_PLANE_FIXTURE_PASSED",flush=True)
if __name__=="__main__":
    main()
