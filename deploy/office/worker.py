"""One socket, one conversion. No input-controlled command lines."""
import os
import select
import signal
import socket
import struct
import subprocess
import time
import sys
from pathlib import Path


def convert(channel):
    channel.settimeout(5)
    with channel.makefile('rb') as reader:
        kind, size = struct.unpack('!cI', reader.read(5))
        ext = {b'W': 'docx', b'P': 'pptx', b'X': 'xlsx'}[kind]
        if not 0 < size <= (50 << 20):
            return
        data = reader.read(size)
        if len(data) != size or not data.startswith(b'PK\x03\x04'):
            return
    output = 'xlsx' if kind == b'X' else 'pdf'
    os.umask(0o077)
    os.chdir('/tmp')
    Path('home').mkdir()
    Path('out').mkdir()
    source = Path('source.' + ext)
    source.write_bytes(data)
    env = dict(PATH='/usr/local/bin:/usr/bin:/bin', HOME='/tmp/home', LC_ALL='C.UTF-8',
               SAL_USE_VCLPLUGIN='svp', OMP_NUM_THREADS='2')
    cmd = ['/usr/bin/soffice', '-env:UserInstallation=file:///tmp/profile',
           '--headless', '--nodefault', '--nologo', '--norestore',
           '--convert-to', output, '--outdir', 'out', source.name]
    cpus = sorted(os.sched_getaffinity(0))
    os.sched_setaffinity(0, cpus[:2])
    env['SAL_MAX_CONCURRENCY'] = '2'
    end = time.monotonic() + 26
    with subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, start_new_session=True) as proc:
        try:
            while proc.poll() is None:
                if select.select([channel], [], [], .08)[0] or time.monotonic() >= end:
                    print("timeout" if time.monotonic() >= end else "disconnected", file=sys.stderr)
                    return
            if proc.returncode:
                print('converter exit',proc.returncode,file=sys.stderr)
                return
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    result = Path('out/source.' + output)
    if not result.is_symlink() and 0 < result.stat().st_size <= 8 << 20:
        body = result.read_bytes()
        channel.sendall(struct.pack('!I', len(body)) + body)


if __name__ == '__main__':
    with socket.socket(fileno=0) as conn:
        try:
            convert(conn)
        except (OSError, KeyError, struct.error) as exc:
            print(type(exc).__name__,getattr(exc,'errno',None),file=sys.stderr)
