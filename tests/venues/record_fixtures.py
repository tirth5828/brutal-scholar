"""Record ccfddl's two venue files once, and trim them to the test fixtures.

RUN BY HAND ONLY. pytest never collects this file; the venue tests replay fixtures/.

    <python> -I tests/venues/record_fixtures.py <raw-dir>          # trim what is already in <raw-dir>
    <python> -I tests/venues/record_fixtures.py <raw-dir> --go     # record into <raw-dir> first (2 requests)

Recording sends two anonymous GETs to ccfddl.com (MIT-licensed data), one attempt
each, with a generic User-Agent and a throwaway data folder inside <raw-dir>.
Nothing is read from the environment. Trimming keeps the series in KEEP.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "plugins" / "brutal-scholar" / "python" / "src"))

from brutal_scholar.config import Config                                    # noqa: E402
from brutal_scholar.fsutil import read_json, write_json_atomic              # noqa: E402
from brutal_scholar.http import HttpTransport, RecordingTransport, _fixture_name  # noqa: E402
from brutal_scholar.paths import DataPaths                                  # noqa: E402
from brutal_scholar.venues import ACC_URL, CONF_URL                         # noqa: E402

KEEP = ("AI/iclr", "AI/nips", "AI/icml", "AI/acl", "AI/emnlp", "AI/cvpr", "AI/aaai", "DB/sigkdd", "MX/www",
        "DB/sigir", "DS/sec", "SC/sec")
RECORDER_UA = "metadata-fixture-recorder/0.1"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("raw", type=Path, help="where the full recordings are (or go)")
    ap.add_argument("--go", action="store_true", help="record first (2 requests)")
    args = ap.parse_args()
    if args.go:
        paths = DataPaths(args.raw / "data").ensure()
        rec = RecordingTransport(HttpTransport(paths, config=Config(), max_attempts=1, user_agent=RECORDER_UA),
                                 args.raw / "raw")
        for url in (CONF_URL, ACC_URL):
            r = rec.get(url, purpose="ccfddl: fixture recording")
            print(r.status, len(r.body), url)
    for url in (CONF_URL, ACC_URL):
        name = _fixture_name(url)
        rec = read_json(args.raw / "raw" / name)
        data = json.loads(rec["body"])
        kept = [x for x in data if x.get("conference_key") in KEEP]
        rec["body"] = json.dumps(kept, ensure_ascii=False, indent=1)
        rec["trimmed"] = f"{len(kept)} of {len(data)} series kept: {', '.join(KEEP)}"
        write_json_atomic(HERE / "fixtures" / name, rec)
        print(name, rec["trimmed"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
