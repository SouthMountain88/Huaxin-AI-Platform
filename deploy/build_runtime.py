"""Build on the controlled Windows build host, with the original offline inputs."""
from pathlib import Path
import hashlib
import zipfile
import tarfile
import tempfile
import subprocess
import shutil

v=Path(__file__).resolve().parents[1]
base=v.parent/'release/P5-FINAL-RC5'
out=v/'release/V1.1.0-RC2'
image='sha256:f6a14d2a63af93e5b4755b8b0c810ae1b52ae4b194391c49924a045078b1d95f'
prefix='rt/lib/python3.12/site-packages/'
def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def build():
    if (out/'SHA256SUMS').exists():
        raise SystemExit('Sealed release')
    assert digest(base/'SHA256SUMS')=='bfa3b381df2fd284e5e9121c20ef26c70b6c7d667955a5daff2241b79528b25a'
    src=base/'linux-x86_64.zip'
    sha=digest(src)
    assert any(line.startswith(sha) and line.endswith(src.name) for line in (base/'SHA256SUMS').read_text().splitlines())
    with tempfile.TemporaryDirectory() as tmp:
        tmp=Path(tmp)
        with zipfile.ZipFile(src) as z:
            z.extract('runtime.tar.gz',tmp)
        packages=['docx','python_docx-1.2.0.dist-info','pptx','python_pptx-1.0.2.dist-info','openpyxl','openpyxl-3.1.5.dist-info','et_xmlfile','et_xmlfile-2.0.0.dist-info','lxml','lxml-6.2.1.dist-info']
        with (tmp/'packages.tar').open('wb') as f:
            subprocess.run(['docker','run','--rm','--network=none','--read-only','--pull=never',image,'tar','cf','-','-C','/usr/local/lib/python3.12/site-packages',*packages],stdout=f,check=True)
        with tarfile.open(out/'runtime.tar.gz','w:gz',compresslevel=4) as dst:
            for source,folder in [('runtime.tar.gz',''),('packages.tar',prefix)]:
                with tarfile.open(tmp/source,'r|*') as t:
                    for entry in t:
                        if '/__pycache__/' in entry.name or entry.name.endswith('.pyc') or '/tests/' in entry.name:
                            continue
                        stream=t.extractfile(entry) if entry.isfile() else None
                        entry.name=folder+entry.name
                        entry.uid=entry.gid=0
                        entry.uname=entry.gname='root'
                        dst.addfile(entry,stream)
            site=v/'backend/.venv/Lib/site-packages'
            for folder in ['xlsxwriter','xlsxwriter-3.2.9.dist-info']:
                assert (site/folder).is_dir()
                for p in (site/folder).rglob('*'):
                    if p.is_file() and '__pycache__' not in p.parts and p.name not in ('direct_url.json','RECORD'):
                        dst.add(p,prefix+p.relative_to(site).as_posix())
            dst.add('C:/Windows/Fonts/NotoSansSC-VF.ttf','fonts/NotoSansSC-VF.ttf')
            dst.add(out/'OFL.txt','fonts/OFL.txt')
        locks=(base/'linux.lock').read_text().splitlines()+['python-docx==1.2.0','python-pptx==1.0.2','lxml==6.2.1','openpyxl==3.1.5','et-xmlfile==2.0.0','xlsxwriter==3.2.9']
        (out/'linux.lock').write_text('\n'.join(sorted(set(locks)))+'\n',newline='\n')
        print('runtime', digest(out/'runtime.tar.gz'))

if __name__=='__main__':
    build()
