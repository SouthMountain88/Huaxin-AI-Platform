"""Synthetic fixtures only. Run with the V1.1 workstation dependencies."""
import io
import struct
import socket
import sys
import time
from pathlib import Path


def prepare(base):
    from docx import Document
    from pptx import Presentation
    import openpyxl
    d = Document()
    d.add_heading("中文交接确认", 0)
    d.add_paragraph("核对办公文档")
    d.save(base / 'W')
    p = Presentation()
    for title in ["安全培训", "操作流程"]:
        slide = p.slides.add_slide(p.slide_layouts[0])
        slide.shapes.title.text = title
    p.save(base / 'P')
    x = openpyxl.Workbook()
    x.active.append([11, 22, "=SUM(A1:B1)"])
    x.save(base / 'X.xlsx')
    (base / 'X.xlsx').rename(base / 'X')


def verify(folder):
    import openpyxl
    import pypdfium2 as pdf
    for key, titles in [('W', ['中文交接确认']), ('P', ['安全培训', '操作流程'])]:
        with pdf.PdfDocument((folder / (key+'.out')).read_bytes()) as doc:
            assert len(doc) == len(titles)
            for page, title in zip(doc, titles):
                text = page.get_textpage().get_text_bounded().replace(' ', '')
                assert title in text, text
                image = page.render(scale=1).to_pil().convert('L')
                assert image.getextrema()[0] < 180
                print(key, title, image.size)
    raw = (folder / 'X.out').read_bytes()
    assert openpyxl.load_workbook(io.BytesIO(raw), data_only=True).active['C1'].value == 33
    assert openpyxl.load_workbook(io.BytesIO(raw)).active['C1'].data_type == 'f'
    print("recalculated SUM=33 and formula preserved")


def remote(folder):
    import base64
    import subprocess
    for key in ['W','P','X','cancel','idle']:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(38)
            s.connect('/run/hx-v11-office.sock')
            if key == 'idle':
                start = time.monotonic()
                assert not s.recv(1) and 4 < time.monotonic()-start < 10
            else:
                kind = 'P' if key == 'cancel' else key
                data = (folder/kind).read_bytes()
                s.sendall(struct.pack('!cI',kind.encode(),len(data))+data)
                if key == 'cancel':
                    time.sleep(.25)
                else:
                    with s.makefile('rb') as r:
                        length, = struct.unpack('!I', r.read(4))
                        assert 0 < length <= 8388608
                        result = r.read(length)
                        assert len(result)==length
                        print('RESULT', key, base64.b64encode(result).decode(), flush=True)
        for i in range(50):
            status = subprocess.check_output(['systemctl','show','hx-v11-office.socket','-p','NConnections','--value'])
            if status.strip()==b'0':
                break
            time.sleep(.1)
        else:
            raise RuntimeError('converter did not exit')
        print(key, 'released', flush=True)


if __name__ == '__main__':
    remote(Path(sys.argv[1]))
