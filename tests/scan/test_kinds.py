"""The kind decision: whose paper is it, and is that settled or a question for the researcher?"""
import pytest

from brutal_scholar.config import AuthorIdentity
from brutal_scholar.kinds import (decide_kind, identity_is_empty, name_matches, norm_openalex_author, norm_orcid,
                                  parse_author_lines)
from brutal_scholar.model import Author

ME = AuthorIdentity(names=["Tirth Joshi"], orcid="0000-0002-1825-0097", openalex="A5023888391")
ME_NAMES_ONLY = AuthorIdentity(names=["Tirth Joshi", "Tirth R. Joshi"])
OTHER_ORCID = "0000-0001-5109-3700"


def A(name, orcid=None, openalex=None):
    return Author(name=name, orcid=orcid, openalex=openalex)


@pytest.mark.parametrize("authors,public,identity,latex,expected", [
    # a match by ID: own work, confirmed
    ([A("Ada Example"), A("T. Joshi", orcid="0000-0002-1825-0097")], True, ME, False, ("own-paper", True)),
    ([A("T. Joshi", orcid="https://orcid.org/0000-0002-1825-0097")], False, ME, False, ("draft", True)),
    ([A("Someone Else Entirely", openalex="https://openalex.org/A5023888391")], True, ME, False, ("own-paper", True)),
    ([A("Tirth Joshi", openalex="a5023888391")], False, ME, False, ("draft", True)),
    # a match by name only: own work, to be confirmed
    ([A("Ada Example"), A("Tirth Joshi")], True, ME, False, ("own-paper", False)),
    ([A("Tirth Joshi")], False, ME, False, ("draft", False)),
    ([A("T. Joshi")], True, ME_NAMES_ONLY, False, ("own-paper", False)),
    ([A("Joshi, Tirth")], False, ME_NAMES_ONLY, False, ("draft", False)),
    ([A("TIRTH JOSHI")], True, ME_NAMES_ONLY, False, ("own-paper", False)),
    ([A("Tirth Joshi", openalex="A999999")], True, ME, False, ("own-paper", False)),    # OpenAlex splits people
    # a namesake with their own ORCID is somebody else
    ([A("Tirth Joshi", orcid=OTHER_ORCID)], True, ME, False, ("reference", True)),
    ([A("Tirth Joshi", orcid=OTHER_ORCID)], True, ME_NAMES_ONLY, False, ("own-paper", False)),
    # no match
    ([A("Ada Example"), A("Bo Sample")], True, ME, False, ("reference", True)),
    ([A("Tanya Joshi"), A("Tirth Shah")], False, ME, False, ("reference", True)),
    ([A("Joshi")], True, ME, False, ("reference", True)),
    ([], True, ME, False, ("reference", True)),
    ([], False, ME, False, ("reference", True)),
    ([A("Ada Example")], False, ME, True, ("reference", True)),        # someone else's LaTeX source
    # an empty identity never claims anything
    ([A("Tirth Joshi", orcid="0000-0002-1825-0097")], True, AuthorIdentity(), False, ("reference", True)),
    ([A("Tirth Joshi")], False, AuthorIdentity(names=["", "  "]), True, ("reference", True)),
    ([], False, AuthorIdentity(dblp="j/TirthJoshi"), True, ("reference", True)),
    # no author known, in a LaTeX project, nothing public: probably the researcher's draft; ask
    ([], False, ME, True, ("draft", False)),
    ([A("Anonymous Author(s)")], False, ME, True, ("draft", False)),
    ([A("Anonymous ACL submission")], False, ME_NAMES_ONLY, True, ("draft", False)),
    ([], True, ME, True, ("reference", True)),
    ([A("Tirth Joshi")], False, ME, True, ("draft", False)),           # a name match stays a question
])
def test_decide_kind(authors, public, identity, latex, expected):
    assert decide_kind(authors, has_public_record=public, identity=identity, is_latex_project=latex) == expected


def test_decide_kind_default_and_none_tolerance():
    assert decide_kind([A("Tirth Joshi")], has_public_record=True, identity=ME_NAMES_ONLY) == ("own-paper", False)
    assert decide_kind(None, has_public_record=True, identity=ME) == ("reference", True)
    assert decide_kind([A("")], has_public_record=True, identity=ME) == ("reference", True)


@pytest.mark.parametrize("name,spellings,expected", [
    ("Tirth Joshi", ["Tirth Joshi"], True),
    ("tirth joshi", ["Tirth Joshi"], True),
    ("TIRTH JOSHI", ["Tirth Joshi"], True),
    ("T. Joshi", ["Tirth Joshi"], True),
    ("T Joshi", ["Tirth Joshi"], True),
    ("Joshi, Tirth", ["Tirth Joshi"], True),
    ("Joshi, T.", ["Tirth Joshi"], True),
    ("Joshi T", ["Tirth Joshi"], True),
    ("Joshi TR", ["Tirth R. Joshi"], True),
    ("Tirth R. Joshi", ["Tirth Joshi"], True),
    ("Tirth Rajesh Joshi", ["Tirth R. Joshi"], True),
    ("T. R. Joshi", ["Tirth Joshi"], True),
    ("T.R. Joshi", ["Tirth Joshi"], True),
    ("Tirth Joshi", ["T. Joshi"], True),
    ("Tirth Joshi*", ["Tirth Joshi"], True),
    ("Tirth Joshi1,2", ["Tirth Joshi"], True),
    ("Tirth Joshi, PhD", ["Tirth Joshi"], True),
    ("Dr. Tirth Joshi Jr.", ["Tirth Joshi"], True),
    ("Joshi Tirth", ["Tirth Joshi"], True),
    ("José García", ["Jose Garcia"], True),
    ("Jürgen Müller", ["Jurgen Muller"], True),
    ("Søren Ørsted", ["Soren Orsted"], True),
    ("J.-P. Sartre", ["Jean-Pierre Sartre"], True),
    ("Jean Pierre Sartre", ["Jean-Pierre Sartre"], True),
    ("Guido van Rossum", ["van Rossum, Guido"], True),
    ("G. van Rossum", ["Guido van Rossum"], True),
    ("Gabriel Garcia Marquez", ["Garcia Marquez, Gabriel"], True),
    ("Anna Smith-Jones", ["Smith-Jones, Anna"], True),
    ("Bo LI", ["Bo Li"], True),
    ("LI Bo", ["Bo Li"], True),
    ("Tirth Joshi", ["Someone Else", "Tirth Joshi"], True),
    # not a match
    ("Tanya Joshi", ["Tirth Joshi"], False),
    ("Tirth Shah", ["Tirth Joshi"], False),
    ("Tirthankar Joshi", ["Tirth Joshi"], False),
    ("Tirth K. Joshi", ["Tirth R. Joshi"], False),
    ("R. Joshi", ["Tirth Joshi"], False),
    ("Joshi", ["Tirth Joshi"], False),
    ("Tirth", ["Tirth Joshi"], False),
    ("Bo Li", ["Bo Lin"], False),
    ("", ["Tirth Joshi"], False),
    ("   ", ["Tirth Joshi"], False),
    ("Tirth Joshi", [], False),
    ("Tirth Joshi", ["", "  "], False),
])
def test_name_matches(name, spellings, expected):
    assert name_matches(name, AuthorIdentity(names=spellings)) is expected


def test_id_normalisation():
    assert norm_orcid("https://orcid.org/0000-0002-1825-0097") == "0000-0002-1825-0097"
    assert norm_orcid("000000021825009x") == "0000-0002-1825-009X"
    assert norm_orcid("not an orcid") is None and norm_orcid(None) is None
    assert norm_openalex_author("https://openalex.org/A5023888391") == "A5023888391"
    assert norm_openalex_author("a5023888391") == "A5023888391"
    assert norm_openalex_author("W2963403868") is None and norm_openalex_author("") is None
    assert identity_is_empty(AuthorIdentity()) and identity_is_empty(None)
    assert not identity_is_empty(AuthorIdentity(orcid="0000-0002-1825-0097"))


def names(lines, identity=None):
    return [a.name for a in parse_author_lines(lines, identity)]


@pytest.mark.parametrize("lines,expected", [
    (["Ada Example, Bo Sample"], ["Ada Example", "Bo Sample"]),
    (["Ada Example and Bo Sample"], ["Ada Example", "Bo Sample"]),
    (["Ada Example, Bo Sample, and Cy Third"], ["Ada Example", "Bo Sample", "Cy Third"]),
    (["Ada Example & Bo Sample; Cy Third"], ["Ada Example", "Bo Sample", "Cy Third"]),
    (["Ada Example1,2*, Bo Sample2† and Cy Third3"], ["Ada Example", "Bo Sample", "Cy Third"]),
    (["Ada Example¹ Bo Sample²"], ["Ada Example", "Bo Sample"]),
    (["Ada Example∗ Bo Sample∗ Cy Third†"], ["Ada Example", "Bo Sample", "Cy Third"]),
    (["Ada Example (ada@savanna.example), Bo Sample <bo@herds.example>"], ["Ada Example", "Bo Sample"]),
    (["Ada Example", "Savanna University", "ada@savanna.example"], ["Ada Example"]),
    (["Ada Example", "{ada,bo}@savanna.example", "Bo Sample"], ["Ada Example", "Bo Sample"]),
    (["1 Department of Zoology, Savanna University, Nairobi", "2 Herd Research Lab"], []),
    (["https://doi.org/10.1234/x", "arXiv:2501.01234v2 [cs.CL]"], []),
    (["Ada Example Bo Sample Cy Third"], ["Ada Example", "Bo Sample", "Cy Third"]),
    (["John A. Smith Mary Jones"], ["John A. Smith", "Mary Jones"]),
    (["Guido van Rossum, J.-P. Sartre and José García"], ["Guido van Rossum", "J.-P. Sartre", "José García"]),
    (["Maria de la Cruz"], ["Maria de la Cruz"]),
    (["ADA EXAMPLE, BO SAMPLE"], ["ADA EXAMPLE", "BO SAMPLE"]),
    (["Ada Example, Ada Example", "ada example"], ["Ada Example"]),
    (["Anonymous Author(s)"], []),
    (["Anonymous ACL submission"], []),
    (["Published as a conference paper at ICLR 2024"], []),
    (["equal contribution"], []),
    (["Example"], []),
    ([], []),
    (["", "   "], []),
])
def test_parse_author_lines(lines, expected):
    assert names(lines) == expected


def test_parse_author_lines_keeps_the_researchers_name_whole():
    me = AuthorIdentity(names=["Tirth Joshi"])
    assert names(["Ada Example Tirth Joshi Bo Sample"], me) == ["Ada Example", "Tirth Joshi", "Bo Sample"]
    assert names(["Ada B. Example Tirth R. Joshi"], me) == ["Ada B. Example", "Tirth R. Joshi"]
    assert names(["Tirth Joshi Savanna University"], me) == ["Tirth Joshi"]
    assert names(["T. Joshi1, Ada Example2"], me) == ["T. Joshi", "Ada Example"]
    assert names(["Ada Example, Bo Sample"], me) == ["Ada Example", "Bo Sample"]


def test_author_lines_feed_the_kind_decision():
    me = AuthorIdentity(names=["Tirth Joshi"])
    lines = ["Ada Example1 Tirth Joshi2 Bo Sample1", "1 Savanna University 2 Herd Lab", "{ada,tirth}@savanna.example"]
    authors = parse_author_lines(lines, me)
    assert decide_kind(authors, has_public_record=False, identity=me) == ("draft", False)
    assert decide_kind(parse_author_lines(["Ada Example, Bo Sample"], me), has_public_record=False,
                       identity=me) == ("reference", True)
