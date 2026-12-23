"""Run after tests and build. Only explicitly selected project inputs are packaged."""
from pathlib import Path
import hashlib
import zipfile
import sys

v=Path(__file__).resolve().parents[1]
b=v/'backend'
f=v/'frontend'
out=v/'release/V1.1.0-RC2'

def put(name,inputs):
    with zipfile.ZipFile(out/name,'w',compression=zipfile.ZIP_DEFLATED) as dest:
        for path,rel in sorted(inputs):
            if path.resolve()!=path.absolute() or any(x in path.parts for x in ('.local','.venv','node_modules','evidence','__pycache__')) or path.name.startswith('.env'):
                raise ValueError(path)
            if path.suffix.lower() in ('.pem','.pfx','.cer','.key','.xml','.sqlite','.log','.pdf','.xlsx','.docx','.pptx','.dump','.dll','.exe'):
                raise ValueError(path)
            dest.write(path,rel)
    with zipfile.ZipFile(out/name) as z:
        assert z.testzip() is None
        print(name,len(z.namelist()))

def paths(folder,exts):
    return [p for p in folder.rglob('*') if p.is_file() and p.suffix.lower() in exts and '__pycache__' not in p.parts]

def application():
    base=paths(b/'app',{'.py','.json','.yaml','.txt'})+paths(b/'alembic',{'.py','.mako'})+paths(b/'configs',{'.json','.yaml'})
    base += [b/x for x in ('alembic.ini','phase5/__init__.py','phase5/plan.py','phase5/workbench.py','requirements.lock','requirements.txt')]
    launch=[v/'deploy/production'/x for x in ('serve.py','lan_http.py','backup.py')]
    put('linux-app.zip',[(p,p.relative_to(b)) for p in base]+[(p,p.name) for p in launch])
    put('web.zip',[(p,p.relative_to(f/'dist')) for p in (f/'dist').rglob('*') if p.is_file()])

def source():
    allowed={'.py','.ps1','.ts','.mjs','.js','.vue','.css','.png','.svg','.ico','.json','.lock','.html','.txt','.md','.mako','.yaml','.ini','.toml','.service','.socket','.timer','.sh','.csv','.conf','.Dockerfile'}
    selected=[v/'README.md',v/'.gitignore']
    for d in (b,f):
        selected += [p for p in d.iterdir() if p.is_file() and p.suffix in allowed]
    for d in [b/x for x in ('app','alembic','configs','scripts','phase5','tests')]+[f/x for x in ('src','tests','public')]+[v/x for x in ('docs','deploy','performance')]:
        selected+=paths(d,allowed)
    put('source.zip',[(p,p.relative_to(v)) for p in selected])

def seal():
    files={'web.zip','source.zip','linux-app.zip','runtime.tar.gz','office-root.tar.gz','OFL.txt','linux.lock'}
    assert {x.name for x in out.iterdir()}-{'SHA256SUMS'}==files
    lines=[]
    for name in sorted(files):
        with (out/name).open('rb') as stream:
            lines.append(hashlib.file_digest(stream,'sha256').hexdigest()+'  '+name)
    (out/'SHA256SUMS').write_text('\n'.join(lines)+'\n',newline='\n')
    print(hashlib.sha256((out/'SHA256SUMS').read_bytes()).hexdigest())

if __name__=='__main__':
    assert __debug__
    if (out/'SHA256SUMS').exists():
        raise SystemExit('Sealed release: use a new version directory')
    application()
    if sys.argv[1:]==['--seal']:
        source()
        seal()
