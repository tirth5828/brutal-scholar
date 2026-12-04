"""PDFs the shared generator (tests/helpers/pdfgen.py) cannot make: exact page counts,
tiny text, margin line numbers, metadata, passwords. Workstream B's own helper.

A page is a list of blocks; a block is (text, font size in points, style).
"""
from __future__ import annotations

from pathlib import Path

from fpdf import FPDF

TITLE = "Telemetry Collars for Tracking Migrating Herds"
ABSTRACT = ("Herds cross the plains every season, yet their routes are poorly mapped. We build low-cost collars "
            "that log position and recover routes for forty animals across two seasons. The recovered routes "
            "show that herds follow rainfall with a delay of several days.")
INTRO = ("Large herbivores shape the grasslands they move through. Their movement spreads grazing pressure over "
         "hundreds of kilometres, and conservation plans depend on knowing where the herds go. ") * 3
FILLER = ("We describe the setting, the method and the evaluation in detail. "
          "The experiments compare several baselines on standard benchmarks. ") * 6
REFERENCE_LIST = "\n".join(f"[{i}] A. Author and B. Writer. A cited work number {i}. In Proceedings, 2020."
                           for i in range(1, 7))

Block = tuple[str, float, str]


def write_pdf(path: Path, pages: list[list[Block]], *, meta_title: str | None = None, producer: str | None = None,
              creator: str | None = None, user_password: str | None = None,
              owner_password: str | None = None) -> Path:
    pdf = FPDF(format="letter")
    pdf.set_auto_page_break(False)
    pdf.set_margins(20, 20, 20)
    if meta_title is not None:
        pdf.set_title(meta_title)
    if producer is not None:
        pdf.set_producer(producer)
    if creator is not None:
        pdf.set_creator(creator)
    if owner_password is not None or user_password is not None:
        pdf.set_encryption(owner_password=owner_password or "owner", user_password=user_password)
    for blocks in pages:
        pdf.add_page()
        for text, size, style in blocks:
            pdf.set_font("Helvetica", style=style, size=size)
            pdf.multi_cell(0, max(size * 0.45, 0.5), text, new_x="LMARGIN", new_y="NEXT")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    return path


def paper_pages(*, title: str = TITLE, title_size: float = 18, authors: str | list[str] = "Ada Example, Bo Sample",
                abstract_heading: str | None = "Abstract", abstract_page: int = 1,
                refs_heading: str | None = "References", refs_page: int | None = None, n_pages: int = 5,
                stamp: str | None = None, doi_line: str | None = None, page1_extra: list[Block] | None = None,
                page2_extra: list[Block] | None = None, intro: str = INTRO) -> list[list[Block]]:
    """Page specs for a paper-shaped PDF of exactly `n_pages` pages. Every part can be left out."""
    first: list[Block] = []
    if stamp:
        first.append((f"arXiv:{stamp} [cs.CL] 1 Jan 2025", 8, ""))
    first.append((title, title_size, "B"))
    for line in ([authors] if isinstance(authors, str) else authors):
        first.append((line, 11, ""))
    if doi_line:
        first.append((doi_line, 9, ""))
    abstract: list[Block] = [(abstract_heading, 11, "B"), (ABSTRACT, 10, "")] if abstract_heading else []
    if abstract_page == 1:
        first += abstract
    first += [("1 Introduction", 11, "B"), (intro, 10, "")]
    first += page1_extra or []
    pages = [first]
    for i in range(2, n_pages + 1):
        blocks: list[Block] = [(f"{i} Section number {i}", 11, "B"), (FILLER, 10, "")]
        if i == 2:
            if abstract_page == 2:
                blocks = abstract + blocks
            blocks += page2_extra or []
        pages.append(blocks)
    if refs_heading:
        where = (refs_page or n_pages) - 1
        pages[where] = pages[where] + [(refs_heading, 11, "B"), (REFERENCE_LIST, 9, "")]
    return pages


def make(path: Path, *, meta_title: str | None = None, producer: str | None = None, creator: str | None = None,
         user_password: str | None = None, owner_password: str | None = None, **spec) -> Path:
    """Write a paper-shaped PDF; `spec` goes to paper_pages."""
    return write_pdf(path, paper_pages(**spec), meta_title=meta_title, producer=producer, creator=creator,
                     user_password=user_password, owner_password=owner_password)


# -- PDFs written by hand, for text set the way LaTeX and other tools set it ---------------------------------
def text_ops(lines: list[str], *, size: float = 10, x: float = 72, top: float = 740, leading: float = 14) -> bytes:
    """Content-stream operators that set each line with a plain `Tf` size (no parentheses in the text)."""
    out = []
    for i, line in enumerate(lines):
        out.append(f"BT /F1 {size} Tf {x} {top - i * leading} Td ({line}) Tj ET")
    return "\n".join(out).encode("latin-1")


def raw_pdf(path: Path, streams: list[bytes]) -> Path:
    """A minimal PDF with one page per content stream and Helvetica as /F1."""
    n = len(streams)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode(),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    for i, stream in enumerate(streams):
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                    f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>".encode())
        objs.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for k, obj in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{k} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    out += b"".join(f"{off:010d} 00000 n \n".encode() for off in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(out))
    return path
