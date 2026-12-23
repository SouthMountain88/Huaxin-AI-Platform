"""Reconstruct from the pinned local distribution, never on the target server."""
from pathlib import Path
import subprocess as s
p=Path(__file__).resolve().parents[1]/'release/V1.1.0-RC2'
p.mkdir(parents=True,exist_ok=True)
cmd=['docker','run','--rm','--network=none','--read-only','--pull=never','--user=0','-w','/','sha256:f6a14d2a63af93e5b4755b8b0c810ae1b52ae4b194391c49924a045078b1d95f']
with (p/'office-root.tar.gz').open('xb') as out:
 s.run(cmd+['tar','czf','-','--exclude=site-packages','--exclude=__pycache__','bin','lib','lib64','usr/bin','usr/lib','usr/lib64','usr/libexec','usr/share','usr/local/bin/python3.12','usr/local/lib','etc/fonts','etc/libreoffice','etc/alternatives','etc/ld.so.cache','etc/nsswitch.conf','etc/passwd','etc/group','var/lib/dpkg/status'],stdout=out,check=True)
print(out.name,Path(out.name).stat().st_size)
