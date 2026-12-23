"""Recheck the independently staged converter. No writes to the application."""
from pathlib import Path
import base64
import hashlib
import subprocess
import sys
import tempfile

here=Path(__file__).resolve().parent
sys.path.insert(0,str(here))
import probe

def main():
    assert __debug__
    worker=(here/'worker.py').read_bytes()
    sha=hashlib.sha256(worker).hexdigest()
    script="""set -eu
trap \'journalctl -u "hx-v11-office@*" -n 16 --no-pager -o cat\' EXIT
cd /data/hx-v11-office
test "$(systemctl show hx-v11-office.socket -p NConnections --value)" = 0
before=$(systemctl show hx-platform-api hx-platform-gateway hx-platform-web hx-platform-postgres huaxin-ai@llm huaxin-ai@embedding huaxin-ai@reranker nginx -p MainPID --value)
echo 'WORKER' | base64 -d > worker.next
echo 'SHA  worker.next' | sha256sum -c -
test -e worker.initial || cp -p root/worker.py worker.initial
install -m644 worker.next root/worker.py
rm -f worker.next
runuser -u hxapp -- python3 -I -B "$PWD/probe/probe.py" "$PWD/probe"
systemctl show hx-v11-office.socket -p NConnections -p NAccepted -p NRefused -p ActiveState
test "$before" = "$(systemctl show hx-platform-api hx-platform-gateway hx-platform-web hx-platform-postgres huaxin-ai@llm huaxin-ai@embedding huaxin-ai@reranker nginx -p MainPID --value)"
echo "RC5 and model PIDs unchanged"
""".replace('WORKER',base64.b64encode(worker).decode()).replace('SHA  worker',sha+'  worker')
    with tempfile.TemporaryDirectory() as tmp:
        stage=Path(tmp)
        proc=subprocess.run(['ssh','-T','-o','StrictHostKeyChecking=yes','root@192.168.10.100','bash -s'],input=script.encode(),stdout=subprocess.PIPE)
        for line in proc.stdout.splitlines():
            if line.startswith(b'RESULT '):
                _, key, data = line.split()
                assert key in (b"W",b"X",b"P")
                (stage/(key.decode()+".out")).write_bytes(base64.b64decode(data,validate=True))
            else:
                print(line.decode(errors="replace"))
        if proc.returncode:
            raise SystemExit("STOP. Inspect only the new converter journal")
        probe.verify(stage)
        print('Validated Word, PPT and Excel')

if __name__=='__main__':
    main()
