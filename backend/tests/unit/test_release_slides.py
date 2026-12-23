"""Exercise the production directory layout without the frontend source tree."""

from shutil import copyfile

from docx import Document

from app.office import documents, presentation, rendering


def test_production_four_page_training_with_speech(tmp_path, monkeypatch):
    original_logo = presentation.brand_logo()
    release = tmp_path / "releases" / "candidate"
    public = release / "ui" / "brand"
    public.mkdir(parents=True)
    copyfile(original_logo, public / "himc.png")
    (release / "serve.py").touch()
    monkeypatch.setattr(presentation, "__file__", str(release / "app/office/presentation.py"))
    titles = ["新人培训", "入场登记", "设备操作", "离场复核"]
    plan = {
        "title": titles[0],
        "audience": "新员工",
        "style": "培训",
        "pages": [
            {"title": t, "kind": "point", "points": [v]}
            for t, v in zip(titles[1:], ["佩戴安全帽", "核实操作授权", "关闭电源"], strict=True)
        ],
    }
    deck = tmp_path / "out.pptx"
    presentation.compose(deck, {"deck": plan}, [])
    presentation.check(tmp_path, {"deck": plan}, False)
    speech = rendering.narration(deck)
    doc = tmp_path / "out.docx"
    documents.word(doc, speech)
    documents.verify_word(doc, speech)
    headings = [p.text for p in Document(doc).paragraphs if p.text.startswith("第")]
    assert headings == [f"第{i}页  {title}" for i, title in enumerate(titles, 1)]
