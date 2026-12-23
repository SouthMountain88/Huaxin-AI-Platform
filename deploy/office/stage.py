"""Stage only the independent runtime. Never updates the application or database."""
import base64
import hashlib
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

here = Path(__file__).resolve().parent
sys.path.insert(0,str(here))
import probe

def main():
    if not __debug__:
        raise RuntimeError("verification requires assertions")
    package = here.parents[1] / "release/V1.1.0-RC2/office-root.tar.gz"
    expected = "9d0b860eabfb5051910e64db71e65bb8045761da915bf2efd2cc6ee5aa676cef"
    with package.open("rb") as src:
        assert hashlib.file_digest(src,"sha256").hexdigest() == expected
    with tempfile.TemporaryDirectory() as d:
        stage = Path(d)
        probe.prepare(stage)
        blob = stage/"converter.tar"
        with tarfile.open(blob,"w") as out:
            for item in [package,*(here/x for x in ("worker.py","probe.py","install.sh","hx-v11-office.socket","hx-v11-office@.service")),*(stage/x for x in "WPX")]:
                out.add(item,item.name)
        with blob.open("rb") as stream:
            sha = hashlib.file_digest(stream,"sha256").hexdigest()
            stream.seek(0)
            remote = """set -eu
umask 077
cd /data
dir=$(mktemp -d /data/hx-office-stage.XXXXXXXX)
trap 'rm -f "$dir/in.tar" "$dir/worker.py" "$dir/probe.py" "$dir/hx-v11-office.socket" "$dir/hx-v11-office@.service" "$dir/install.sh" "$dir/W" "$dir/P" "$dir/X" "$dir/office-root.tar.gz"; rmdir "$dir"' EXIT
cd "$dir"
cat >in.tar
echo '""" + sha + """  in.tar' | sha256sum -c -
tar xf in.tar
bash install.sh"""
            proc = subprocess.Popen(["ssh","-T","-o","StrictHostKeyChecking=yes","-o","ServerAliveInterval=15","root@192.168.10.100",remote],stdin=stream,stdout=subprocess.PIPE)
            for line in proc.stdout:
                if line.startswith(b"RESULT "):
                    _, key, data = line.rstrip().split()
                    assert key in (b"W",b"X",b"P")
                    (stage/(key.decode()+".out")).write_bytes(base64.b64decode(data,validate=True))
                else:
                    print(line.decode(errors="replace").strip(),flush=True)
            if proc.wait():
                raise SystemExit("STOP. Do not rerun install")
        probe.verify(stage)
        print("Validated Word, PPT and Excel")

if __name__=="__main__":
    main()
