"""GMM-45: settling a charge with no known price. No key, no network, no platform."""

from __future__ import annotations

import json
import shutil
from decimal import Decimal

import pytest
import run as cli
from fixtures.eval_runs import transcript, write_run
from harness import settle as settling
from harness.cost import Usage
from harness.record import Ended, RunError, load_run, write_json
from harness.report import report
from harness.results import score_sheet
from harness.spending import Spending

USAGE = Usage(
    input_tokens=1_000,
    output_tokens=100,
    cache_read_input_tokens=0,
    cache_creation_input_tokens=0,
)
# 60 conversations at 0.0162, from the token counts.
ANSWERS = Decimal("0.972")


@pytest.fixture
def charged(tmp_path):
    """A complete run with one more attempt, which cost 0.003 and then an unknown amount."""
    path = write_run(tmp_path / "runs/2026-12-27-full")
    with _spending(path) as spending:
        spending.settle(spending.reserve(Decimal("0.2")), Decimal("0.003"))
        unpriced = spending.mark_unpriced(spending.reserve(Decimal("0.4")), "mock-model")
        unpriced.usage = USAGE
    failed = transcript("q02", None, ended=Ended.ERROR)
    failed.booked_usd, failed.unpriced = Decimal("0.403"), unpriced
    write_json(path / "failed/q02.governed.1.json", failed)
    write_json(path / "scores.json", score_sheet(load_run(path)))
    return path


def _spending(path) -> Spending:
    return Spending(path.parent / "spending.jsonl", "full", path.name, Decimal(12))


def _settle(path, request="2", usd="0.6") -> int:
    return cli.main(["settle", str(path), "--request", request, "--usd", usd], path.parent.parent)


def _files(path) -> dict:
    return {file: file.read_bytes() for file in path.parent.rglob("*") if file.is_file()}


def _cost(path) -> Decimal:
    return Decimal(json.loads((path / "scores.json").read_text())["cost_usd"])


def test_an_unknown_charge_is_flagged_and_blocks(charged, tmp_path) -> None:
    """With and without the journal: the run itself says that its cost is not known."""
    alone = shutil.copytree(charged, tmp_path / "export" / charged.name)
    for path in (charged, alone):
        sheet = score_sheet(load_run(path))
        assert sheet["unpriced_charge"] is True
        assert Decimal(sheet["cost_usd"]) == ANSWERS + Decimal("0.403")
        assert "Its actual cost is unknown." in report(load_run(path), {})
    with _spending(charged) as spending, pytest.raises(RunError, match="request 2 of 2026-12-27"):
        spending.reserve(Decimal("0.1"))


def test_a_settled_charge_travels_with_the_run(charged, tmp_path) -> None:
    """The amount is above the reservation, which is no upper bound for another model's price."""
    assert _settle(charged) == 0
    saved = json.loads((charged / "scores.json").read_text())
    assert Decimal(saved["cost_usd"]) == ANSWERS + Decimal("0.603")
    assert "unpriced_charge" not in saved
    alone = shutil.copytree(charged, tmp_path / "export" / charged.name)
    assert not (alone.parent / "spending.jsonl").exists()
    assert score_sheet(load_run(alone)) == score_sheet(load_run(charged)) == saved
    text = report(load_run(alone), {})
    assert text == report(load_run(charged), {})
    # The hand-made attempt has the tokens of one request.
    assert "| Total | 61 | 6,100 | 61,000 | 610,000 | 122,000 | 1.58 |" in text
    assert "is unknown" not in text
    with _spending(charged) as spending:
        assert spending.spent == Decimal("0.603")
        spending.reserve(Decimal("0.1"))


def test_settling_again_changes_nothing(charged, capsys) -> None:
    assert _settle(charged) == 0
    before = _files(charged)
    assert _settle(charged) == 0
    assert _files(charged) == before
    capsys.readouterr()
    assert _settle(charged, usd="0.7") == 1
    assert "already settled at 0.6 USD" in capsys.readouterr().err
    assert _files(charged) == before


@pytest.mark.parametrize("step", ["journal", "scores"])
def test_the_same_command_finishes_after_a_crash(charged, monkeypatch, step) -> None:
    def crash(*_):
        raise OSError("the disk is gone")

    with monkeypatch.context() as patch:
        if step == "journal":
            patch.setattr(Spending, "settle", crash)
        else:
            patch.setattr(settling, "score_sheet", crash)
        assert _settle(charged) == 1
    # The record was written first, so paid calls stay blocked until the journal has the line.
    assert load_run(charged).failed[0].unpriced.actual_usd == Decimal("0.6")
    with _spending(charged) as spending:
        assert (spending.unknown_charge is not None) == (step == "journal")
    assert _cost(charged) == ANSWERS + Decimal("0.403")
    # Not with another amount, which would leave the run and the journal apart.
    assert _settle(charged, usd="0.7") == 1
    assert _settle(charged) == 0
    assert _cost(charged) == ANSWERS + Decimal("0.603")
    lines = [json.loads(line) for line in (charged.parent / "spending.jsonl").open()]
    assert [entry["event"] for entry in lines if entry["request"] == 2] == [
        "reserved",
        "unknown_charge",
        "settled",
    ]


@pytest.mark.parametrize(
    ("request_", "usd", "problem"),
    [
        ("1", "0.6", "not an unknown charge of"),
        ("9", "0.6", "not an unknown charge of"),
        ("2", "-0.1", "not below 0"),
    ],
)
def test_what_cannot_be_settled(charged, capsys, request_, usd, problem) -> None:
    before = _files(charged)
    assert _settle(charged, request_, usd) == 1
    assert problem in capsys.readouterr().err
    assert _files(charged) == before


@pytest.mark.parametrize("usd", ["NaN", "Infinity", "six"])
def test_an_amount_that_is_no_number_is_refused(charged, usd) -> None:
    before = _files(charged)
    with pytest.raises(SystemExit):
        _settle(charged, usd=usd)
    assert _files(charged) == before


def test_another_runs_charge_or_no_journal_is_refused(charged, capsys) -> None:
    other = write_run(charged.parent / "other")
    before = _files(charged)
    assert _settle(other) == 1
    assert "not an unknown charge of other" in capsys.readouterr().err
    assert _files(charged) == before
    (charged.parent / "spending.jsonl").unlink()
    assert _settle(charged) == 1
    assert "no spending.jsonl" in capsys.readouterr().err
    assert not (charged.parent / "spending.jsonl").exists()


def test_a_charge_without_a_record_is_settled_in_the_journal(charged, capsys) -> None:
    """A process that was killed wrote the journal and no record."""
    (charged / "failed/q02.governed.1.json").unlink()
    assert _settle(charged) == 0
    assert "the run's cost does not include it" in capsys.readouterr().out
    assert _cost(charged) == ANSWERS
    with _spending(charged) as spending:
        assert spending.spent == Decimal("0.603")


def test_a_charge_of_nothing_can_be_settled(charged) -> None:
    assert _settle(charged, usd="0") == 0
    assert _cost(charged) == ANSWERS + Decimal("0.003")


def test_an_unknown_charge_needs_its_booked_cost(charged) -> None:
    """Without it, the reservation would drop out of the run's cost unseen."""
    file = charged / "failed/q02.governed.1.json"
    file.write_text(json.dumps(json.loads(file.read_text()) | {"booked_usd": None}))
    with pytest.raises(RunError, match="is not valid"):
        load_run(charged)


def test_the_report_names_reservations_that_were_kept(tmp_path) -> None:
    path = write_run(tmp_path / "2026-12-27-full")
    assert "reserved for requests" not in report(load_run(path), {})
    failed = transcript("q02", None, ended=Ended.ERROR)
    failed.booked_usd, failed.retained_usd = Decimal("0.4162"), Decimal("0.4")
    write_json(path / "failed/q02.governed.1.json", failed)
    text = report(load_run(path), {})
    assert "The total includes 0.40 USD reserved for requests" in text
    # Another model's answer costs more than its tokens show, and nothing was kept for it.
    failed.retained_usd = Decimal(0)
    write_json(path / "failed/q02.governed.1.json", failed)
    assert "reserved for requests" not in report(load_run(path), {})


def test_the_record_of_an_unknown_charge_holds_no_key(tmp_path) -> None:
    """The model's name is the API's text, and a refused record would lose the cost."""
    with _spending(tmp_path / "run") as spending:
        number = spending.reserve(Decimal(1))
        assert spending.mark_unpriced(number, "sk-ant-" + "api03-no-key").model == "[removed]"
