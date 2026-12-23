"""Validate candidate packages in a disposable offline Linux build fixture."""
from pathlib import Path
import subprocess
import tempfile
import tarfile

release=Path(__file__).resolve().parents[1]/'release/V1.1.0-RC2'
command="""set -eu
cd /opt/check
tar xf -
tar xzf runtime.tar.gz
/usr/local/bin/python3.12 -m zipfile -e linux-app.zip .
/usr/local/bin/python3.12 -m zipfile -e web.zip ui
export LD_LIBRARY_PATH="$PWD/rt/lib"
export PATH="$PWD/rt/bin:$PATH"
export TESSDATA_PREFIX="$PWD/rt/share/tessdata"
rt/lib/postgresql/17/bin/postgres --version
tesseract --list-langs | grep chi_sim
rt/bin/python3.12 -I -B - <<'PY'
from pathlib import Path
from types import SimpleNamespace
import sys,os,importlib.metadata as md
sys.path.insert(0,os.getcwd())
assert Path('ui/index.html').exists()
for line in Path('linux.lock').read_text().splitlines():
    name,version=line.split('==')
    assert md.version(name)==version, name
import serve
serve.setup('hxapp')
from app.core.config import get_settings
from app.control import auth
from app.main import app
from app.gateway.main import build
from app.office import rendering as render, slides, sheet_reports, sheets, reduction, pipeline
from app.db.models import Base
import openpyxl,docx,pptx,xlsxwriter,pypdfium2
from alembic.script import ScriptDirectory
from alembic.config import Config
assert ScriptDirectory.from_config(Config('alembic.ini')).get_current_head()=='20261221_0006'
assert len(Base.metadata.tables)==19
cfg=get_settings()
assert cfg.session_hours==168 and not cfg.cookie_secure and auth.COOKIE=='hx_v11_http'
print(len(app.routes),cfg.frontend_origin,auth.COOKIE,sys.prefix)
print([(s.model_id,s.upstream_base_url) for s in cfg.catalogue.models])
render.write(Path('draft.json'),{'title':'中文交接确认','paragraphs':['一、交接记录','双方确认日期。']})
for fmt in ('docx','pdf'):
    ctx=SimpleNamespace(stage=Path('stage'),params={'step':fmt})
    render.execute(ctx)
    render.verify(ctx)
    print(fmt,Path('out.'+fmt).stat().st_size)
with pypdfium2.PdfDocument('out.pdf') as pdf:
    assert '中文交接确认' in pdf[0].get_textpage().get_text_bounded()
with xlsxwriter.Workbook('test.xlsx') as book:
    book.add_worksheet().write(0,0,23)
assert openpyxl.load_workbook('test.xlsx').active['A1'].value==23
from app.office import presentation, documents
from docx import Document
draft={'deck':{'title':'办公交接','audience':'新员工','style':'培训','pages':[
    {'kind':'point','title':title,'points':[body]} for title,body in [
        ('入场登记','入场应佩戴安全帽。'),('疏散集合','沿疏散标识撤离。'),('离场复核','离场时核对工具。')]]}}
presentation.compose(Path('out.pptx'),draft,[])
presentation.check(Path('.'),draft,False)
speech=render.narration('out.pptx')
documents.word(Path('speech.docx'),speech)
documents.verify_word(Path('speech.docx'),speech)
titles=['办公交接','入场登记','疏散集合','离场复核']
paragraphs=[p.text for p in Document('speech.docx').paragraphs]
assert [p for p in paragraphs if p.startswith('第')]==[f'第{i}页  {t}' for i,t in enumerate(titles,1)]
from app.office import conversion
import threading,socket,subprocess
from pathlib import Path
with socket.socket(socket.AF_UNIX) as listener:
    listener.bind('/run/hx-v11-office.sock')
    listener.listen(1)
    def accept():
        with listener.accept()[0] as channel:
            subprocess.run(['/usr/local/bin/python3.12','-I','-B','/opt/check/worker.py'],stdin=channel,check=True,env={'PATH':'/usr/bin:/bin'})
    thread=threading.Thread(target=accept,daemon=True)
    thread.start()
    conversion.isolated(Path('out.pptx'),Path('bridge.pdf'),conversion.time.monotonic()+32,threading.Event(),False)
    thread.join(3)
    assert not thread.is_alive()
    with pypdfium2.PdfDocument('bridge.pdf') as pdf:
        assert len(pdf)==len(titles)
        for page,title in zip(pdf,titles,strict=True):
            assert title in page.get_textpage().get_text_bounded()
            assert page.render().to_pil().convert('L').getextrema()[0]<128
    print('Linux socket adapter and PDF readback OK')
print('Linux application offline OK')
PY
pdffonts out.pdf
mkdir -p /run/hxpg /data/huaxin/pgsql
PG="$PWD/rt/lib/postgresql/17/bin"
"$PG/initdb" -U hxpg -D /data/huaxin/pgsql/17 -L "$PWD/rt/share/postgresql/17" --auth-host=reject --auth-local=trust --locale=C --encoding=UTF8 >/dev/null
"$PG/pg_ctl" -D /data/huaxin/pgsql/17 -l /tmp/pg.log -o "-h '' -k /run/hxpg -p 15435" -w start
rt/bin/python3.12 -I -B - <<'PY'
import os,sys
sys.path.insert(0,os.getcwd())
import serve
serve.setup('hxpg')
from app.db.session import get_engine
from alembic import command
from alembic.config import Config
with serve.connect("postgres") as c:
    c.execute("create database hxplatform")
with get_engine().begin() as c:
    cfg=Config("alembic.ini")
    cfg.attributes['connection']=c
    command.upgrade(cfg,'20261220_0003')
    print('old',c.exec_driver_sql("select version_num from alembic_version").scalar())
PY
rt/bin/python3.12 -I -B serve.py migrate
rt/bin/python3.12 -I -B - <<'PY'
import os,sys
sys.path.insert(0,os.getcwd())
import serve
serve.setup('hxapp')
from app.db.session import get_engine
serve.verify(get_engine())
with get_engine().connect() as c:
    assert c.exec_driver_sql("select count(*) from office_files").scalar()==0
    assert c.exec_driver_sql("select count(*) from users").scalar()==1
    print('application role and tables verified')
PY
"$PG/pg_ctl" -D /data/huaxin/pgsql/17 -m fast -w stop

"""
with tempfile.TemporaryFile() as stream:
    with tarfile.open(fileobj=stream,mode='w') as t:
        for f in ('linux-app.zip','web.zip','runtime.tar.gz','linux.lock'):
            t.add(release/f,f)
        t.add(release.parents[1]/'deploy/office/worker.py','worker.py')
    stream.seek(0)
    subprocess.run(['docker','run','-i','--rm','--network=none','--user=65534:65534','--read-only','--cap-drop=ALL','--security-opt=no-new-privileges','--pids-limit=100','--cpus=2','--memory=2g','--tmpfs','/run:rw,mode=1777,size=32m','--tmpfs','/data:rw,mode=1777,size=300m','--tmpfs','/tmp:rw,noexec,mode=1777,size=256m','--tmpfs','/opt/check:rw,exec,mode=1777,size=1500m','--pull=never','huaxin-p70:locked','sh','-c',command],stdin=stream,timeout=160,check=True)
