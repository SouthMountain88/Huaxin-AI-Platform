"""Create the local synthetic handbook fixture after extracting clean source."""
from pathlib import Path

from pptx import Presentation


def main():
    file = Path(__file__).resolve().parents[1] / 'tests/gateway/shift.pptx'
    if file.exists():
        return
    deck = Presentation()
    deck.slide_width = 12188952
    for title, body in [
        ('接班前的准备', '核对设备编号和交接记录。\n检查防护罩与急停标识。'),
        ('发现异常', '停止操作并通知班组长。\n记录发现时间、设备编号和异常现象。'),
        ('交接确认', '接班人复述未完成事项。\n双方签名并填写交接日期。'),
    ]:
        page = deck.slides.add_slide(deck.slide_layouts[1])
        page.shapes.title.text = title
        page.placeholders[1].text = body
    with file.open('xb') as stream:
        deck.save(stream)


if __name__ == '__main__':
    main()
