"""Shared inputs for the submission tests: a venue's requirements, its checklist and drafted fields."""
import json
from pathlib import Path

SRC = "https://venue.example/2027/submit"


def _write(folder, name, obj):
    Path(folder, name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def requirements():
    return [
        {"id": "title", "kind": "field", "label": "Title", "required": True, "limit": "", "source": SRC},
        {"id": "abstract", "kind": "field", "label": "Abstract", "required": True, "limit": "250 words",
         "source": SRC},
        {"id": "keywords", "kind": "field", "label": "Keywords", "required": True, "limit": "up to 5 keywords",
         "source": SRC},
        {"id": "pdf", "kind": "file", "label": "Paper PDF", "required": True, "limit": "50 MB", "source": SRC},
        {"id": "supp", "kind": "file", "label": "Supplementary material", "required": False, "limit": "100 MB",
         "source": SRC},
        {"id": "code", "kind": "checklist", "label": "Is the code released?", "required": True, "limit": "",
         "source": SRC},
        {"id": "llm", "kind": "declaration", "label": "LLM use statement", "required": True, "limit": "",
         "source": SRC},
        {"id": "conflicts", "kind": "declaration", "label": "Conflicts of interest", "required": True,
         "limit": "", "source": SRC},
    ]


def rules(hard_fail=False):
    out = [{"rule": "Main text at most 9 pages", "status": "pass", "hard": True, "source": SRC},
           {"rule": "Anonymised: no author names", "status": "unclear", "hard": True, "source": SRC,
            "note": "An acknowledgement names a grant."}]
    if hard_fail:
        out.append({"rule": "Uses the official template", "status": "fail", "hard": True, "source": SRC})
    return out


def fields(draft):
    return [
        {"id": "title", "value": "Graphs of Agents", "status": "filled"},
        {"id": "abstract", "value": " ".join(["word"] * 120), "status": "filled"},
        {"id": "keywords", "value": ["graphs", "agents", "contagion"], "status": "filled"},
        {"id": "pdf", "value": str(draft), "status": "filled"},
        {"id": "supp", "value": None, "status": "unfilled", "note": "No supplementary file in the draft folder."},
        {"id": "code", "value": {"answer": "Yes", "justification": "Code is linked in Section 5."},
         "status": "filled"},
        {"id": "llm", "value": "An LLM was used to polish the language only.", "status": "filled"},
        {"id": "conflicts", "value": None, "status": "unfilled", "note": "The draft does not list conflicts."},
    ]


def start(cli, draft, *extra):
    code, out = cli("submission", "start", str(draft), "--venue", "iclr", "--year", "2027", *extra)
    assert code == 0, out
    return Path(out["data"]["dir"]), out["data"]


def ready_folder(cli, draft, *, reqs=None, check=None, flds=None):
    folder, _ = start(cli, draft)
    _write(folder, "requirements.json", requirements() if reqs is None else reqs)
    _write(folder, "check.json", rules() if check is None else check)
    _write(folder, "fields.json", fields(draft) if flds is None else flds)
    return folder


def not_filled(text):
    return text.split("## Not filled: what is left for you", 1)[1]
