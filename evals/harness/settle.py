"""Settles the charge of a model without a price, once a person knows what it cost.

The amount goes into the run's own record first and into `spending.jsonl` second, so that paid calls
stay blocked until both have it. After a crash in between, the same command finishes the work.
"""

from __future__ import annotations

import pathlib
from decimal import Decimal

from harness.record import RunError, load_run, write_json
from harness.results import cost, score_sheet
from harness.spending import SPENDING_FILE, Spending


def settle(path: pathlib.Path, number: int, usd: Decimal) -> str:
    """What was done, in a sentence. No key, platform or network is needed."""
    if usd < 0:
        raise RunError("the amount is not below 0")
    run = load_run(path)
    journal = run.path.parent / SPENDING_FILE
    if not journal.is_file():
        raise RunError(f"there is no {SPENDING_FILE} beside the run")
    # The limit is for requests, and none is made here.
    with Spending(journal, run.info.kind, run.info.id, Decimal(0)) as spending:
        known = [spending.settled_at(number)]
        # `load_run` reads the failed attempts in this order.
        files = zip(sorted((run.path / "failed").glob("*.json")), run.failed, strict=True)
        found = [(f, t) for f, t in files if t.unpriced and t.unpriced.request == number]
        known += [t.unpriced.actual_usd for _, t in found]
        if earlier := [amount for amount in known if amount is not None and amount != usd]:
            raise RunError(f"request {number} is already settled at {earlier[0]} USD")
        for file, transcript in found:
            transcript.unpriced.actual_usd = usd
            write_json(file, transcript)
        if known[0] is None:
            spending.settle(number, usd)
        run = load_run(path)
        write_json(run.path / "scores.json", score_sheet(run))
    if not found:
        return (
            f"request {number} is settled at {usd} USD, but no record of the run holds it: the"
            " run's cost does not include it"
        )
    total = cost(run, [*run.transcripts.values(), *run.failed])
    return f"request {number} is settled at {usd} USD, and {run.info.id} cost {total:.4f} USD"
