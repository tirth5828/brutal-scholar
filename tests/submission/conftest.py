"""Fixtures for the submission tests."""
import pytest


@pytest.fixture
def draft(tmp_path):
    d = tmp_path / "drafts"
    d.mkdir()
    pdf = d / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.4 not really a pdf\n")
    return pdf
