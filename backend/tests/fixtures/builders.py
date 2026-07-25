"""Deterministic document builders.

Fixtures are generated rather than committed: no real personal document, no
absolute user path, and no binary blob enters the repository, and the same call
always produces the same logical content.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pymupdf
from pptx import Presentation
from pptx.util import Inches, Pt


def write_text_file(path: Path, content: str, encoding: str = "utf-8") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode(encoding))
    return path


def write_markdown(path: Path, content: str) -> Path:
    return write_text_file(path, content)


def build_pdf(path: Path, pages: list[list[str]]) -> Path:
    """Create a text PDF where `pages[i]` holds the paragraphs of page i+1."""
    path.parent.mkdir(parents=True, exist_ok=True)
    document = pymupdf.open()
    try:
        for paragraphs in pages:
            page = document.new_page(width=595, height=842)
            top = 72.0
            for paragraph in paragraphs:
                page.insert_textbox(
                    pymupdf.Rect(72, top, 523, top + 120),
                    paragraph,
                    fontname="helv",
                    fontsize=11,
                )
                top += 130.0
        document.save(str(path))
    finally:
        document.close()
    return path


def build_image_only_pdf(path: Path) -> Path:
    """A PDF whose only content is an image, i.e. the OCR-deferred case."""
    path.parent.mkdir(parents=True, exist_ok=True)
    document = pymupdf.open()
    try:
        page = document.new_page(width=200, height=200)
        pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40))
        pixmap.set_rect(pixmap.irect, (200, 40, 40))
        page.insert_image(pymupdf.Rect(10, 10, 190, 190), pixmap=pixmap)
        document.save(str(path))
    finally:
        document.close()
    return path


def build_pptx(path: Path, slides: list[tuple[str, list[str]]]) -> Path:
    """Create a presentation from `(title, body_paragraphs)` pairs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    presentation = Presentation()
    blank = presentation.slide_layouts[6]
    for title, paragraphs in slides:
        slide = presentation.slides.add_slide(blank)
        title_box = slide.shapes.add_textbox(
            Inches(1), Inches(0.5), Inches(8), Inches(1)
        )
        title_frame = title_box.text_frame
        title_frame.text = title
        title_frame.paragraphs[0].runs[0].font.size = Pt(32)

        body_box = slide.shapes.add_textbox(Inches(1), Inches(2), Inches(8), Inches(4))
        body_frame = body_box.text_frame
        for index, paragraph in enumerate(paragraphs):
            target = (
                body_frame.paragraphs[0] if index == 0 else body_frame.add_paragraph()
            )
            target.text = paragraph
    presentation.save(str(path))
    return path


def build_pptx_with_title_placeholder(path: Path, title: str, body: str) -> Path:
    """Use the real title placeholder so heading detection is exercised."""
    path.parent.mkdir(parents=True, exist_ok=True)
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = title
    slide.placeholders[1].text_frame.text = body
    presentation.save(str(path))
    return path


def build_corrupt_pptx(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"PK\x03\x04 this is not a real presentation package")
    return path


def build_zip_bomb_pptx(path: Path, expanded_bytes: int) -> Path:
    """A small package that expands enormously.

    Highly compressible content gives a real expansion ratio, so the guard is
    exercised the way a hostile file would exercise it rather than by a forged
    header value.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", b"\x00" * expanded_bytes)
    assert path.stat().st_size < expanded_bytes // 10
    return path


UNICODE_SAMPLE = (
    "Le café était fermé.\n"
    "\n"
    "日本語のテキストもインデックスされます。\n"
    "\n"
    "Emoji survive round-tripping: 🌍🔍\n"
)

MARKDOWN_SAMPLE = """# Deployment guide

Intro paragraph explaining the deployment process in prose.

## Prerequisites

You need the following before you begin.

- A provisioned cluster
- Credentials in the keychain
- The migration bundle

## Running the migration

Execute the command below.

```sh
lks migrate --dry-run
echo "done"
```

Setext heading
==============

Content under a setext heading.
"""
