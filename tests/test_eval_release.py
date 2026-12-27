"""GMM-17: the release check. The newest full run may not be lower than an earlier one."""

from __future__ import annotations

import copy
import json
import pathlib

import pytest
import question_set as qs
import run as cli
from fixtures.eval_runs import right, transcript, write_run
from harness.record import Arm

DATA = qs.load()
QUESTIONS = {q["id"]: q for q in DATA["questions"]}
REFUSED = {"outcome": "refuse"}
# Wrong for every question: q02 and q03 have numbers, and q30 is one to refuse.
WRONG = {
    "outcome": "answer",
    "tables": [{"columns": [{"name": "n"}], "rows": [[1.5]]}],
}


def _reworded() -> dict:
    data = copy.deepcopy(DATA)
    data["questions"][1]["question"] = "Other words?"
    return data


def _write(evals: pathlib.Path, month: int, *replaced, data=None, **info) -> pathlib.Path:
    """The full run of the first day of a month in 2027."""
    name = info.pop("id", f"run-{month}")
    started = f"2027-{month:02}-01T12:00:00Z"
    return write_run(evals / "runs" / name, data, tuple(replaced), started_at=started, **info)


def _check(evals: pathlib.Path, capsys) -> tuple[int, str, str]:
    if not (evals / "questions.yaml").exists():
        (evals / "questions.yaml").write_bytes(qs.QUESTIONS_PATH.read_bytes())
    code = cli.main(["release-check"], evals)
    out, err = capsys.readouterr()
    return code, out, err


def test_the_first_run_has_nothing_to_be_lower_than(tmp_path, capsys) -> None:
    _write(tmp_path, 1)
    code, out, err = _check(tmp_path, capsys)
    assert (code, err) == (0, "")
    assert "Governed tools: 23 correct, 0 wrong, 0 refused; 7 of 7 refused as they should be" in out
    assert "no earlier full run on the same questions" in out


@pytest.mark.parametrize(
    ("first", "second", "problem"),
    [
        # One correct answer less: refused, or wrong.
        ([], [("q02", REFUSED)], "fewer correct answers than run-1: 22, not 23"),
        ([], [("q02", WRONG)], "fewer correct answers than run-1: 22, not 23"),
        # As many correct answers, and a wrong number where the tools used to decline.
        ([("q02", REFUSED)], [("q02", WRONG)], "more wrong answers than run-1: 1, not 0"),
        ([], [("q30", WRONG)], "fewer right refusals than run-1: 6, not 7"),
        # More correct answers do not make up for it.
        (
            [("q02", REFUSED), ("q03", REFUSED)],
            [("q30", WRONG)],
            "fewer right refusals than run-1: 6, not 7",
        ),
    ],
)
def test_a_lower_run_fails(tmp_path, capsys, first, second, problem) -> None:
    _write(tmp_path, 1, *(transcript(*answer) for answer in first))
    _write(tmp_path, 2, *(transcript(*answer) for answer in second))
    code, _, err = _check(tmp_path, capsys)
    assert code == 1
    assert f"run-2 has {problem}" in err


@pytest.mark.parametrize("first", [[("q02", REFUSED)], [("q02", WRONG)]])
def test_an_equal_and_a_higher_run_pass(tmp_path, capsys, first) -> None:
    for month in (1, 2):
        _write(tmp_path, month, *(transcript(*answer) for answer in first))
    assert _check(tmp_path, capsys)[0] == 0
    _write(tmp_path, 3)
    code, out, err = _check(tmp_path, capsys)
    assert (code, err) == (0, "")
    assert "run-3" in out.splitlines()[0]
    assert "run-1" in out and "run-2" in out


def test_a_run_is_compared_with_every_earlier_one(tmp_path, capsys) -> None:
    """Not only with the last: two small falls in a row would pass one by one."""
    _write(tmp_path, 1)
    _write(tmp_path, 2, transcript("q02", WRONG))
    _write(tmp_path, 3, transcript("q02", WRONG))
    code, _, err = _check(tmp_path, capsys)
    assert code == 1
    assert "than run-1" in err and "than run-2" not in err


def test_text_to_sql_is_shown_and_fails_nothing(tmp_path, capsys) -> None:
    _write(tmp_path, 1)
    _write(tmp_path, 2, transcript("q02", WRONG, Arm.BASELINE))
    code, out, err = _check(tmp_path, capsys)
    assert (code, err) == (0, "")
    # q24 is not scored for it.
    assert "Text-to-SQL: 22 correct, 1 wrong, 0 refused; 6 of 6 refused as they should be" in out


def test_only_full_runs_that_could_be_published_are_compared(tmp_path, capsys) -> None:
    """The others all have more right answers than the newest run."""
    _write(tmp_path, 1, kind="dry", id="dry")
    stopped = _write(tmp_path, 2, id="stopped")
    (stopped / "transcripts/q30.baseline.json").unlink()
    _write(tmp_path, 3, id="dirty", uncommitted_changes=True)
    _write(tmp_path, 4, transcript("q02", WRONG))
    code, out, err = _check(tmp_path, capsys)
    assert (code, err) == (0, "")
    assert "no earlier full run on the same questions" in out
    assert "Not compared: stopped, it is not complete" in out
    assert "Not compared: dirty, it ran with uncommitted changes" in out
    assert "dry" not in out


def test_a_changed_question_starts_again(tmp_path, capsys) -> None:
    """The run on the older questions is named, since nothing holds the new one to it."""
    _write(tmp_path, 1, data=_reworded(), id="older")
    _write(tmp_path, 2, transcript("q03", WRONG))
    code, out, err = _check(tmp_path, capsys)
    assert (code, err) == (0, "")
    assert "no earlier full run on the same questions" in out
    assert "Not compared: older, it asked other questions" in out


def test_a_comment_does_not_make_another_set(tmp_path, capsys) -> None:
    """`write_run` stores the set without the comments, so its hash is already another one."""
    text = "# A new comment.\n" + qs.QUESTIONS_PATH.read_text()
    (tmp_path / "questions.yaml").write_text(text)
    _write(tmp_path, 1)
    _write(tmp_path, 2, transcript("q02", WRONG))
    code, _, err = _check(tmp_path, capsys)
    assert code == 1 and "fewer correct answers than run-1" in err


def test_runs_are_scored_again(tmp_path, capsys) -> None:
    """A `scores.json` from an older scorer, or an edited one, is not read."""
    first = _write(tmp_path, 1, transcript("q02", WRONG))
    (first / "scores.json").write_text(json.dumps({"conversations": []}))
    second = _write(tmp_path, 2, transcript("q02", right(QUESTIONS["q02"])))
    (second / "scores.json").write_text("not even JSON")
    code, out, _ = _check(tmp_path, capsys)
    assert code == 0 and "23 correct" in out and "22 correct" in out


@pytest.mark.parametrize("runs", [[], ["other"], ["stopped"]])
def test_the_current_questions_need_a_run(tmp_path, capsys, runs) -> None:
    if "other" in runs:
        _write(tmp_path, 1, data=_reworded())
    if "stopped" in runs:
        (_write(tmp_path, 1) / "transcripts/q01.governed.json").unlink()
    code, _, err = _check(tmp_path, capsys)
    assert code == 1
    assert "no full run on the current questions" in err


def test_a_run_that_cannot_be_read_fails(tmp_path, capsys) -> None:
    _write(tmp_path, 1)
    (_write(tmp_path, 2) / "questions.yaml").write_text("questions: []\n")
    code, _, err = _check(tmp_path, capsys)
    assert code == 1 and "not the set that run.json names" in err
