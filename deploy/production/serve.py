"""V1.1.0-RC1 service entrypoint. Uses the real transport contract, not the transient launcher."""
import os, sys, time, secrets, json, runpy, threading
from pathlib import Path
from types import SimpleNamespace
from sqlalchemy.engine import URL
from sqlalchemy import text
import psycopg

root = Path(__file__).resolve().parent
os.chdir(root)
sys.path.insert(0,str(root))
os.environ.update(HX_ENV="phase5_real",HX_M2_TRIAL="1")
from phase5 import workbench
from app.core.phase2r import ROUTES
from app.gateway.protocol import require

db="hxplatform"
socket="/run/hxpg"
from lan_http import lan_settings
site=lan_settings().frontend_origin
base=Path("/data/huaxin")
ledger=base/"log/commission.jsonl"
lock=threading.Lock()
def connect(name=db):
    return psycopg.connect(host=socket,port=15435,user="hxpg",dbname=name,autocommit=True)

class Pilot:
    paused=False
    ends=float("inf")
    submissions=2**31
    left={"llm":submissions}
    def submit(self):
        require(not (base/"pause").exists(),"maintenance",503)
    def note(self,kind,mid="llm",rid=None):
        if not (base/"commission").exists():return
        with lock:
            lines=[json.loads(line) for line in ledger.read_text().splitlines()]
            require(kind!="infer" or sum(x["kind"]=="infer" for x in lines)<20,"pilot_limit",429)
            with ledger.open("a") as f:
                print(json.dumps(dict(time=time.time(),kind=kind,model=mid,id=str(rid))),file=f,flush=True)
                os.fsync(f.fileno())
    async def check(self,rt,spec,plan):
        self.submit()
        require(not plan.meter.mock_counting,"meter_not_ready",503)
        if (base/"commission").exists():
            require(not rt.budget.summary()["global"],"concurrency_limit",429)
        self.note("infer",spec.model_id,plan.row.request_id)

def verify(engine):
    with engine.connect() as c:
        if tuple(c.execute(text("select current_database(),current_user")).one())!=(db,"hxapp"):
            raise RuntimeError("wrong DB role")
        if c.scalar(text("select version_num from alembic_version"))!="20261221_0006":
            raise RuntimeError("schema mismatch")

def setup(role):
    from app.control import auth
    auth.COOKIE = lan_settings().cookie_name
    guard=Pilot()
    cat=workbench.directory(True,True)
    for spec,(kind,mid,_,_,_,port,path,_) in zip(cat.models,ROUTES,strict=True):
        if (spec.model_id,spec.upstream_path)!=(mid,path):raise ValueError("route")
        spec.upstream_base_url=f"http://127.0.0.1:{port}"
        if kind=="llm":
            if spec.image_count!=5 or spec.max_context_tokens!=16384:raise ValueError("catalogue")
            spec.tokenizer.reserve=lambda:guard.note("tokenize")
        else:
            spec.max_input_bytes=2560
            spec.max_batch_size=20 if kind=="reranker" else 2
            spec.tokenizer=SimpleNamespace(implementation="rc2_lab_actual")
            if kind=="reranker":spec.max_top_n=spec.default_top_n=5
    workbench._active=SimpleNamespace(env="phase5_real",frontend_origin=site,
        api_base_url=site+"/v1",database_url=URL.create("postgresql+psycopg",username=role,
        host=socket,port=15435,database=db),monitor_mode="server",monitor_disk="/data",
        mock_estimates=False,cookie_secure=False,idle_minutes=30,session_hours=168,
        login_attempts=8,catalogue=cat,limit=guard,verify=verify,trial_lease_port=18584)

def migrate():
    from alembic.config import Config
    from alembic import command
    from app.db.session import get_engine
    with connect("postgres") as c:
        if not c.execute("select 1 from pg_roles where rolname='hxapp'").fetchone():
            c.execute("create role hxapp login")
        if not c.execute("select 1 from pg_database where datname='hxplatform'").fetchone():
            c.execute("create database hxplatform")
        c.execute("revoke all on database hxplatform from public")
        c.execute("grant connect on database hxplatform to hxapp")
    with get_engine().begin() as c:
        conf=Config("alembic.ini")
        conf.attributes["connection"]=c
        command.upgrade(conf,"head")
        command.check(conf)
        assert c.scalar(text("select count(*) from information_schema.tables where table_schema='public' and table_type='BASE TABLE' and table_name!='alembic_version'"))==19
        c.execute(text("grant usage on schema public to hxapp"))
        c.execute(text("grant select,insert,update,delete on all tables in schema public to hxapp"))
        c.execute(text("revoke insert,update,delete on alembic_version from hxapp"))
        c.execute(text("grant usage,select on all sequences in schema public to hxapp"))
        if c.scalar(text("select count(*) from users"))==0:
            s=c.execute(text("update system_settings set global_max_concurrency=10, person_max_concurrency=8,service_max_concurrency=2,default_max_concurrency=1,default_max_output_tokens=16384 where id=1 and default_max_output_tokens=4096"))
            assert s.rowcount==1
            from app.core.security import hasher
            from app.db.models import User,QuotaPolicy,AuditLog,UserModelPermission
            from sqlalchemy.orm import Session
            password=secrets.token_urlsafe(24)
            with (base/"pgsql/initial").open("x") as f:f.write(password+"\n")
            with Session(c) as session,session.begin():
                u=User(username="hxadmin",display_name="平台管理员",role="admin",must_change_password=True,password_hash=hasher.hash(password))
                session.add(u);session.flush()
                session.add_all([QuotaPolicy(user_id=u.id),UserModelPermission(user_id=u.id,model_id=ROUTES[0][1]),AuditLog(action="admin.bootstrap",target_type="user",target_id=str(u.id),result="success")])
        print(c.execute(text("select version_num,global_max_concurrency,person_max_concurrency,service_max_concurrency,default_max_concurrency,default_max_output_tokens from alembic_version,system_settings")).one())

def run(mode):
    setup("hxpg" if mode=="migrate" else "hxapp")
    if mode=="migrate":return migrate()
    from app.db.session import get_engine
    verify(get_engine())
    if mode=="monitor":
        return runpy.run_module("app.monitor.service",run_name="__main__")
    import uvicorn
    if mode=="api":
        from app.main import app
        from app.control import monitoring
        import httpx
        fetch=monitoring.fetch
        def snapshot(kind):
            if kind!="snapshot":return fetch(kind)
            try:
                with httpx.Client(transport=httpx.HTTPTransport(uds=monitoring.SOCKET),trust_env=False,timeout=1) as c:
                    return c.get("http://localhost/internal/snapshot").raise_for_status().json()
            except (httpx.HTTPError,ValueError):return None
        monitoring.fetch=snapshot
    elif mode=="gateway":
        from app.gateway.main import app
    else:raise ValueError(mode)
    uvicorn.run(app,host="127.0.0.1",port=18582 if mode=="api" else 18580,
        workers=1,access_log=False,proxy_headers=True,forwarded_allow_ips="127.0.0.1",server_header=False)
if __name__=="__main__":
    os.umask(0o077)
    run(sys.argv[1])
