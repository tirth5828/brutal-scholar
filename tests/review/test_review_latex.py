"""A LaTeX draft: flattened with file:line anchors, inputs kept inside the project folder."""
import json
from pathlib import Path

from rvkit import draft_pdf, latex_project


def test_a_latex_project_is_flattened_with_anchors_that_map_back(paths, tmp_path):
    from brutal_scholar import review
    main = latex_project(tmp_path / "Over leaf Ü")
    out = review.start(paths, draft=str(main), venue="iclr", year=2026)
    rdir = Path(out["dir"])
    src = (rdir / "draft-src.tex").read_text(encoding="utf-8")
    assert "Intro line 14." in src and "Detail line two." in src and "The method is simple." in src
    assert "Not read." not in src                         # after \endinput
    assert "SECRET SHOULD NOT APPEAR" not in src           # a commented-out \input is not followed
    assert "% \\input{sections/secret}" in src             # but the comment itself is kept
    assert "% @ sections/intro.tex:1" in src and "% @ main.tex:1" in src
    # every source line maps back to its file and line
    mapped = review.source_lines(src)
    by_text = {text: origin for text, origin in mapped}
    assert by_text["Intro line 12."] == ("sections/intro.tex", 13)
    assert by_text["Detail line two."] == ("sections/detail.tex", 2)
    assert by_text["Intro after detail."] == ("sections/intro.tex", 17)
    assert by_text["The method is simple."] == ("method.tex", 2)
    assert by_text["\\bibliography{refs}"] == ("main.tex", 9)
    assert by_text["\\begin{document}"] == ("main.tex", 2)
    meta = json.loads((rdir / "review.json").read_text(encoding="utf-8"))
    assert meta["format"] == "latex" and meta["latex_main"].endswith("main.tex")
    assert [Path(b).name for b in meta["bib"]] == ["refs.bib"] and meta["latex_skipped"] == []
    assert out["draft_src"]
    assert Path(out["dir"]).parent.name == "main-tex"      # records.slug of the file name, as submission does


def test_latex_with_its_pdf_uses_the_pdf_for_draft_md(paths, tmp_path):
    from brutal_scholar import review
    main = latex_project(tmp_path / "proj")
    pdf = draft_pdf(tmp_path / "proj" / "main.pdf")
    warnings = []
    out = review.start(paths, draft=str(main), pdf=str(pdf), venue="iclr", year=2026, warn=warnings.append)
    rdir = Path(out["dir"])
    assert "<!-- page 1 -->" in (rdir / "draft.md").read_text(encoding="utf-8")
    assert (rdir / "draft-src.tex").is_file()
    assert json.loads((rdir / "review.json").read_text(encoding="utf-8"))["format"] == "latex+pdf"
    assert not any("No --pdf" in w for w in warnings)


def test_a_project_folder_or_a_pdf_with_latex_finds_the_main_file(paths, tmp_path):
    from brutal_scholar import review
    latex_project(tmp_path / "proj")
    warnings = []
    out = review.start(paths, draft=str(tmp_path / "proj"), venue="iclr", year=2026, warn=warnings.append)
    assert json.loads((Path(out["dir"]) / "review.json").read_text(encoding="utf-8"))["latex_main"].endswith("main.tex")
    assert any("No --pdf" in w for w in warnings)
    pdf = draft_pdf(tmp_path / "build" / "camera.pdf")
    out = review.start(paths, draft=str(pdf), latex=str(tmp_path / "proj"), venue="iclr", year=2026)
    meta = json.loads((Path(out["dir"]) / "review.json").read_text(encoding="utf-8"))
    assert meta["format"] == "latex+pdf" and Path(out["dir"]).parent.name == "camera-pdf"


def test_inputs_outside_the_project_or_on_a_network_share_are_never_opened(paths, tmp_path, monkeypatch):
    from brutal_scholar import integrity, review
    from brutal_scholar.config import Config
    outside = tmp_path / "outside.tex"
    outside.write_text("OUTSIDE TEXT MUST NOT APPEAR\n", encoding="utf-8")
    extra = ("\\input{\\\\evil-host\\share\\x}\n"
             "\\input{//evil-host/share/y}\n"
             "\\include{../outside}\n"
             "\\input{../../outside}\n"
             f"\\input{{{outside.as_posix()}}}\n"
             "\\bibliography{\\\\evil-host\\share\\refs}\n")
    main = latex_project(tmp_path / "proj", extra_main=extra)
    touched = []
    real_is_file = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda self: touched.append(str(self)) or real_is_file(self))
    warnings = []
    out = review.start(paths, draft=str(main), venue="iclr", year=2026, warn=warnings.append)
    assert not any("evil-host" in t for t in touched)      # not even a stat of the share
    rdir = Path(out["dir"])
    src = (rdir / "draft-src.tex").read_text(encoding="utf-8")
    assert "OUTSIDE TEXT MUST NOT APPEAR" not in src
    assert src.count("was not followed") >= 5
    meta = json.loads((rdir / "review.json").read_text(encoding="utf-8"))
    reasons = {(s["target"], s["reason"]) for s in meta["latex_skipped"]}
    assert ("\\\\evil-host\\share\\x", "a network (UNC) or device path") in reasons
    assert ("../outside", "outside the LaTeX project folder") in reasons
    assert ("../../outside", "outside the LaTeX project folder") in reasons
    assert any(r == "an absolute path" for _, r in reasons)
    assert any(s["command"] == "\\bibliography" for s in meta["latex_skipped"])
    assert any("not read" in w for w in warnings)
    result = integrity.scan(paths, rdir, config=Config(), transport=None, max_refs=0)
    assert result["summary"]["refused_paths"] == len(meta["latex_skipped"])
    assert "outside its project folder" in result["alerts"][0]
