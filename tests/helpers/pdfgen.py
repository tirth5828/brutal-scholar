"""Generate small PDFs for tests. CONTRACT FILE: owned by the lead.

`make_paper` writes a PDF that the scanner accepts as a paper: a large title, an
abstract, a numbered introduction, body pages and a references section. Text is
ASCII (the core PDF fonts are Latin-1).
"""
from __future__ import annotations

from pathlib import Path

from fpdf import FPDF

FILLER = ("We describe the setting, the method and the evaluation in detail. "
          "The experiments compare several baselines on standard benchmarks. ")


def _pdf() -> FPDF:
    pdf = FPDF(format="letter")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.set_margins(20, 20, 20)
    return pdf


def make_paper(path: Path, *, title: str, abstract: str, intro: str, authors: str = "Ada Example, Bo Sample",
               body_pages: int = 2, references: bool = True, arxiv_stamp: str | None = None,
               doi: str | None = None) -> Path:
    pdf = _pdf()
    pdf.add_page()
    if arxiv_stamp:
        pdf.set_font("Helvetica", size=8)
        pdf.cell(0, 5, f"arXiv:{arxiv_stamp} [cs.CL] 1 Jan 2025", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", style="B", size=18)
    pdf.multi_cell(0, 9, title, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=11)
    pdf.multi_cell(0, 6, authors, new_x="LMARGIN", new_y="NEXT")
    if doi:
        pdf.multi_cell(0, 6, f"https://doi.org/{doi}", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_font("Helvetica", style="B", size=11)
    pdf.cell(0, 6, "Abstract", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=10)
    pdf.multi_cell(0, 5, abstract, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_font("Helvetica", style="B", size=11)
    pdf.cell(0, 6, "1 Introduction", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=10)
    pdf.multi_cell(0, 5, intro, new_x="LMARGIN", new_y="NEXT")
    pdf.add_page()
    pdf.set_font("Helvetica", style="B", size=11)
    pdf.cell(0, 6, "2 Method", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=10)
    pdf.multi_cell(0, 5, FILLER * 12, new_x="LMARGIN", new_y="NEXT")
    for i in range(body_pages):
        pdf.add_page()
        pdf.set_font("Helvetica", style="B", size=11)
        pdf.cell(0, 6, f"{3 + i} Experiments part {i + 1}", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", size=10)
        pdf.multi_cell(0, 5, FILLER * 14, new_x="LMARGIN", new_y="NEXT")
    if references:
        pdf.add_page()
        pdf.set_font("Helvetica", style="B", size=11)
        pdf.cell(0, 6, "References", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", size=9)
        for i in range(8):
            pdf.multi_cell(0, 5, f"[{i + 1}] A. Author and B. Writer. A cited work number {i + 1}. In Proceedings, 2020.",
                           new_x="LMARGIN", new_y="NEXT")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    return path


def make_plain(path: Path, text: str, pages: int = 1) -> Path:
    """A PDF that is not a paper (a letter, slides, a one-pager)."""
    pdf = _pdf()
    for _ in range(pages):
        pdf.add_page()
        pdf.set_font("Helvetica", size=11)
        pdf.multi_cell(0, 6, text, new_x="LMARGIN", new_y="NEXT")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    return path


PAPERS = {
    "zebra": dict(
        title="Tracking Zebra Migration with Low-Cost Collars",
        abstract=("Zebra herds cross the savanna every season, yet their routes are poorly mapped. We build low-cost "
                  "collars that log position by satellite and recover routes for forty animals across two seasons. "
                  "The recovered routes show that herds follow rainfall with a delay of several days, and that "
                  "fences redirect them toward a small number of crossing points."),
        intro=("Large herbivores shape the grasslands they move through. Zebra migration in particular spreads "
               "grazing pressure over hundreds of kilometres, and conservation plans depend on knowing where the "
               "herds go. Collars have been too costly to deploy at scale. " * 4),
    ),
    "quantum": dict(
        title="Error Mitigation for Shallow Quantum Circuits",
        abstract=("Noise limits what near-term quantum processors can compute. We study zero-noise extrapolation on "
                  "shallow circuits and show that a simple calibration of gate folding reduces the bias of estimated "
                  "expectation values. On superconducting hardware the method halves the error for circuits of depth "
                  "up to twenty without extra qubits."),
        intro=("Quantum processors with tens of qubits are available, but every gate adds noise. Full error "
               "correction needs far more qubits than exist today, so error mitigation trades extra circuit runs "
               "for accuracy. " * 5),
    ),
    "sourdough": dict(
        title="Fermentation Dynamics in Sourdough Starters",
        abstract=("Sourdough starters host stable communities of yeast and lactic acid bacteria. We measure acidity, "
                  "gas production and microbial counts in thirty starters fed on different flours for sixty days. "
                  "Whole-grain flours give faster acidification and a more diverse bacterial community, while "
                  "feeding frequency controls yeast activity."),
        intro=("Bread made with sourdough depends on a living culture maintained by regular feeding. Bakers report "
               "that starters differ in vigour and flavour, but controlled measurements over time are rare. " * 5),
    ),
}
