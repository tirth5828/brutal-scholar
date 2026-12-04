"""Identifiers have one normal form each, so two spellings of one identifier always meet."""
import pytest

from brutal_scholar.identity import (normalise_acl, normalise_arxiv, normalise_doi, normalise_ids,
                                     normalise_openalex)
from brutal_scholar.model import Ids


@pytest.mark.parametrize("raw, doi", [
    ("10.1000/ABC.Def", "10.1000/abc.def"),
    ("https://doi.org/10.1000/abc", "10.1000/abc"),
    ("http://dx.doi.org/10.1000/abc", "10.1000/abc"),
    ("HTTPS://WWW.DOI.ORG/10.1000/abc", "10.1000/abc"),
    ("doi.org/10.1000/abc", "10.1000/abc"),
    ("doi:10.1000/abc", "10.1000/abc"),
    ("DOI: 10.1000/abc", "10.1000/abc"),
    ("doi: https://doi.org/10.1000/abc", "10.1000/abc"),
    ("  10.1000/abc.  ", "10.1000/abc"),
    ("10.1000/abc,", "10.1000/abc"),
    ("10.1000/abc;", "10.1000/abc"),
    ("(10.1000/abc)", "10.1000/abc"),
    ("10.1000/abc).", "10.1000/abc"),
    ("10.1016/0021-9991(92)90240-y", "10.1016/0021-9991(92)90240-y"),
    ("10.1016/s0021-9991(92)", "10.1016/s0021-9991(92)"),      # a bracket that belongs to the DOI stays
    ("https://doi.org/10.1000%2Fabc", "10.1000/abc"),
    ("<10.1000/abc>", "10.1000/abc"),
    ("10.1000/abc (published version)", "10.1000/abc"),
    ("10.1000/abc​\x07def", "10.1000/abcdef"),             # invisible and control characters never survive
    ("10.1000/‮abc ", "10.1000/abc"),
    ("not a doi", None), ("n/a", None), ("", None), (None, None),
])
def test_doi_table(raw, doi):
    assert normalise_doi(raw) == doi


@pytest.mark.parametrize("raw, arxiv", [
    ("1706.03762", "1706.03762"),
    ("1706.03762v5", "1706.03762"),
    ("arXiv:1706.03762", "1706.03762"),
    ("arxiv:1706.03762v12", "1706.03762"),
    ("ARXIV: 2401.12345V3", "2401.12345"),
    ("https://arxiv.org/abs/1706.03762v5", "1706.03762"),
    ("https://arxiv.org/pdf/1706.03762v5.pdf", "1706.03762"),
    ("0704.0001", "0704.0001"),
    ("hep-th/9901001", "hep-th/9901001"),
    ("hep-th/9901001v2", "hep-th/9901001"),
    ("arXiv:hep-th/9901001", "hep-th/9901001"),
    ("math.GT/0309136", "math.GT/0309136"),
    ("https://arxiv.org/abs/cond-mat/0001001v1", "cond-mat/0001001"),
    ("not an id", None), ("", None), (None, None),
])
def test_arxiv_table(raw, arxiv):
    assert normalise_arxiv(raw) == arxiv


@pytest.mark.parametrize("raw, openalex", [
    ("W2963403868", "W2963403868"),
    ("w2963403868", "W2963403868"),
    ("https://openalex.org/W2963403868", "W2963403868"),
    ("https://openalex.org/works/W2963403868", "W2963403868"),
    ("https://api.openalex.org/works/w2963403868/", "W2963403868"),
    ("https://openalex.org/A123", None),                       # an author, not a work
    ("", None), (None, None),
])
def test_openalex_table(raw, openalex):
    assert normalise_openalex(raw) == openalex


@pytest.mark.parametrize("raw, acl", [
    ("2024.acl-long.12", "2024.acl-long.12"),
    ("P19-1001", "p19-1001"),
    ("https://aclanthology.org/2024.acl-long.12/", "2024.acl-long.12"),
    ("https://aclanthology.org/2024.acl-long.12.pdf", "2024.acl-long.12"),
    ("", None), (None, None),
])
def test_acl_table(raw, acl):
    assert normalise_acl(raw) == acl


@pytest.mark.parametrize("given, expected", [
    (Ids(doi="https://doi.org/10.48550/arXiv.1706.03762"), Ids(arxiv="1706.03762")),
    (Ids(doi="10.48550/ARXIV.1706.03762v5"), Ids(arxiv="1706.03762")),
    (Ids(doi="10.48550/arXiv.hep-th/9901001"), Ids(arxiv="hep-th/9901001")),
    (Ids(doi="10.1000/real", alt_dois=["10.48550/arXiv.1706.03762"]), Ids(doi="10.1000/real", arxiv="1706.03762")),
    (Ids(doi="10.48550/arXiv.1706.03762", alt_dois=["10.1000/real", "10.1000/other"]),
     Ids(doi="10.1000/real", alt_dois=["10.1000/other"], arxiv="1706.03762")),                  # a real DOI takes the free slot
    (Ids(doi="10.48550/arXiv.1706.03762", arxiv="2401.00001"), Ids(arxiv="2401.00001")),      # the arXiv key wins
    (Ids(doi="10.18653/v1/2024.ACL-long.12"), Ids(doi="10.18653/v1/2024.acl-long.12", acl="2024.acl-long.12")),
    (Ids(doi="https://doi.org/10.18653/v1/P19-1001."), Ids(doi="10.18653/v1/p19-1001", acl="p19-1001")),
    (Ids(openalex="https://openalex.org/W123", arxiv="arXiv:1706.03762v2"), Ids(openalex="W123", arxiv="1706.03762")),
    (Ids(doi="10.1000/A", alt_dois=["10.1000/a", "doi:10.1000/B", "10.1000/b", "junk"]),
     Ids(doi="10.1000/a", alt_dois=["10.1000/b"])),
    (Ids(), Ids()),
])
def test_ids_table(given, expected):
    assert normalise_ids(given) == expected


def test_normalising_twice_changes_nothing():
    once = normalise_ids(Ids(doi="DOI:10.18653/v1/P19-1001", alt_dois=["10.48550/arXiv.1906.00001v2"], openalex="w9"))
    assert normalise_ids(once) == once
