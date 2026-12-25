"""Score a recorded run, or write its report. Neither needs a key, the platform or a network.

uv run python evals/run.py score evals/runs/<id>    # writes scores.json into the run
uv run python evals/run.py report evals/runs/<id>   # writes evals/reports/<id>.md
"""

from __future__ import annotations

import argparse
import pathlib
import sys

from harness.record import RunError, load_run, write_json
from harness.report import report
from harness.results import load_reasons, score_sheet

EVALS = pathlib.Path(__file__).parent


def main(arguments: list[str] | None = None, evals: pathlib.Path = EVALS) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("score", "report"))
    parser.add_argument("run", type=pathlib.Path, help="the run's folder")
    options = parser.parse_args(arguments)
    try:
        run = load_run(options.run)
        if options.command == "score":
            written = options.run / "scores.json"
            write_json(written, score_sheet(run))
        else:
            text = report(run, load_reasons(evals / "changes.yaml"))
            written = evals / "reports" / f"{run.info.id}.md"
            written.parent.mkdir(exist_ok=True)
            written.write_text(text, encoding="utf-8")
    except RunError as exc:
        print(f"run.py: {exc}", file=sys.stderr)
        return 1
    print(written)
    return 0


if __name__ == "__main__":
    sys.exit(main())
