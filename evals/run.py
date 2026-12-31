"""Ask the questions, score a recorded run, write its report, settle a charge or check a release.

uv run python evals/run.py dry --max-usd 5          # 5 questions on the sample; needs a key
uv run python evals/run.py full --max-usd 12        # every question on Trino; needs a key
uv run python evals/run.py score evals/runs/<id>    # writes scores.json into the run
uv run python evals/run.py report evals/runs/<id>   # writes evals/reports/<id>.md
uv run python evals/run.py settle evals/runs/<id> --request 7 --usd 0.012   # an unknown charge
uv run python evals/run.py release-check            # fails if the newest full run is lower

The key comes from GOVERNED_METRICS_EVAL_API_KEY and from nowhere else.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import pathlib
import sys
import traceback
from decimal import Decimal, InvalidOperation

import question_set as qs
from harness.record import RunError, load_run, redacted, write_json, write_text
from harness.release import release_check
from harness.report import report
from harness.results import load_reasons, score_sheet
from harness.settle import settle

EVALS = pathlib.Path(__file__).parent


def _usd(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        value = Decimal("NaN")
    if not value.is_finite():
        raise argparse.ArgumentTypeError("not an amount")
    return value


def _count(text: str) -> int:
    if not text.isdecimal() or int(text) == 0:
        raise argparse.ArgumentTypeError("not a whole number above 0")
    return int(text)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("dry", "full"):
        command = commands.add_parser(name)
        command.add_argument(
            "--max-usd",
            type=_usd,
            required=True,
            help=f"the most that all {name} runs together may cost, earlier ones included",
        )
        command.add_argument("--resume", metavar="ID", help="go on with a run that stopped")
        command.add_argument(
            "--pause-after",
            type=_count,
            metavar="N",
            help="stop after the first N questions, to look at the run before the rest is paid for",
        )
    for name in ("score", "report"):
        commands.add_parser(name).add_argument("run", type=pathlib.Path, help="the run's folder")
    command = commands.add_parser("settle")
    command.add_argument("run", type=pathlib.Path, help="the run's folder")
    command.add_argument("--request", type=_count, required=True, help="its number")
    command.add_argument("--usd", type=_usd, required=True, help="what the request did cost")
    commands.add_parser("release-check")
    return parser


def _ask(options: argparse.Namespace, evals: pathlib.Path) -> int:
    """`dry` and `full`. The key is out of the environment before anything else is imported."""
    from harness.credentials import take_key

    key = take_key(os.environ)
    from harness.api import Api
    from harness.runner import Stopped, make_run, summary

    try:
        run = asyncio.run(
            make_run(
                options.command,
                options.max_usd,
                evals / "runs",
                lambda spending: Api(key, spending),
                options.resume,
                lambda line: print(redacted(line), flush=True),
                options.pause_after,
            )
        )
    except Stopped as exc:
        print(f"run.py: {redacted(str(exc))}", file=sys.stderr)
        return 1
    print(summary(run))
    return 0


def _read(options: argparse.Namespace, evals: pathlib.Path) -> int:
    """`score` and `report`. Neither needs a key, the platform or a network."""
    run = load_run(options.run)
    if options.command == "score":
        written = options.run / "scores.json"
        write_json(written, score_sheet(run))
    else:
        text = report(run, load_reasons(evals / "changes.yaml"))
        written = evals / "reports" / f"{run.info.id}.md"
        write_text(written, text)
    print(written)
    return 0


def _settle(options: argparse.Namespace, evals: pathlib.Path) -> int:
    print(settle(options.run, options.request, options.usd))
    return 0


def _release_check(options: argparse.Namespace, evals: pathlib.Path) -> int:
    """Needs no key, platform or network either."""
    lines, problems = release_check(evals / "runs", qs.load(evals / "questions.yaml"))
    for line in lines:
        print(line)
    for problem in problems:
        print(f"run.py: {problem}", file=sys.stderr)
    return 1 if problems else 0


_COMMANDS = {
    "dry": _ask,
    "full": _ask,
    "score": _read,
    "report": _read,
    "settle": _settle,
    "release-check": _release_check,
}


def main(arguments: list[str] | None = None, evals: pathlib.Path = EVALS) -> int:
    options = _parser().parse_args(arguments)
    command = _COMMANDS[options.command]
    try:
        return command(options, evals)
    except RunError as exc:
        print(f"run.py: {redacted(str(exc))}", file=sys.stderr)
    except KeyboardInterrupt:
        print("run.py: stopped by hand; --resume goes on with the run", file=sys.stderr)
    except Exception:
        # An error from a library can quote a header or a query.
        print(redacted(traceback.format_exc()), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
