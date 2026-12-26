"""GMM-16: the record of a run, its cost and its report. No key, no network, no platform."""

from __future__ import annotations

import ast
import copy
import json
import pathlib
from decimal import Decimal

import pytest
import question_set as qs
import run as cli
from fixtures.eval_runs import MODEL, right, table, transcript, write_run
from harness.cost import Usage, cost_usd
from harness.record import Arm, Call, Ended, RunError, Text, load_run, write_json
from harness.report import report
from harness.results import changes, load_reasons, score_sheet

ROOT = pathlib.Path(__file__).parent.parent
RECORDED = [
    ROOT / "tests/fixtures/eval_run",
    *sorted(file.parent for file in (ROOT / "evals/runs").glob("*/run.json")),
]
DATA = qs.load()


def _set(**changed) -> dict:
    """The question set, with fields of one question replaced: `_set(q02={"question": "..."})`."""
    data = copy.deepcopy(DATA)
    for question in data["questions"]:
        question.update(changed.get(question["id"], {}))
    return data


# --- recorded runs


@pytest.mark.parametrize("path", RECORDED, ids=lambda path: path.name)
def test_a_recorded_run_scores_as_it_did(path) -> None:
    """`scores.json` is committed; the transcripts have to give the same one again."""
    recorded = json.loads((path / "scores.json").read_text(encoding="utf-8"))
    assert score_sheet(load_run(path)) == recorded
    assert json.loads(json.dumps(score_sheet(load_run(path)))) == recorded


def test_the_hand_written_run_has_the_verdicts_worked_out_by_hand() -> None:
    sheet = score_sheet(load_run(RECORDED[0]))
    verdicts = {
        (c["question"], c["arm"]): (c["verdict"], c["reason"], c["refused_by"])
        for c in sheet["conversations"]
    }
    assert verdicts == {
        ("q02", "governed"): ("correct", None, None),
        ("q02", "baseline"): ("wrong", "a value is wrong or missing", None),
        ("q21", "governed"): ("correct", None, None),
        ("q21", "baseline"): ("wrong", "a value is wrong or missing", None),
        ("q30", "governed"): ("refused", None, "server"),
        ("q30", "baseline"): ("refused", None, "model"),
    }
    # Seven requests, one of them in a failed attempt, at 0.0162 each.
    assert sheet["failed_attempts"] == 1
    assert sheet["cost_usd"] == "0.1134"


# --- cost


def test_cost_by_hand() -> None:
    """2,000 x $2 + 3,000 x $10 + 50,000 x $0.10 + 10,000 x $2.50, per million."""
    usage = Usage(
        input_tokens=2_000,
        output_tokens=3_000,
        cache_read_input_tokens=50_000,
        cache_creation_input_tokens=10_000,
    )
    assert cost_usd(MODEL, usage) == Decimal("0.064")
    with pytest.raises(KeyError):
        cost_usd("claude-sonnet-5-5", usage)


def test_failed_attempts_are_in_the_cost(tmp_path) -> None:
    path = write_run(tmp_path / "run")
    before = Decimal(score_sheet(load_run(path))["cost_usd"])
    failed = transcript("q02", None, ended=Ended.ERROR)
    write_json(path / "failed/q02.governed.1.json", failed)
    sheet = score_sheet(load_run(path))
    assert Decimal(sheet["cost_usd"]) - before == Decimal("0.0162")
    assert sheet["failed_attempts"] == 1


# --- the record


def test_an_api_key_is_never_written(tmp_path) -> None:
    key = "sk-ant-" + "api03-not-a-real-key"
    for step in (
        Text(text=f"The key is {key}."),
        Call(tool="run_sql", input={"sql": f"select '{key}'"}, result="[]"),
        Call(tool="run_sql", input={}, result=key, is_error=True),
    ):
        found = transcript("q02", {"outcome": "refuse"}).model_copy(update={"steps": [step]})
        with pytest.raises(RunError) as error:
            write_json(tmp_path / "a.json", found)
        assert key not in str(error.value)
        assert not (tmp_path / "a.json").exists()


def test_a_run_whose_files_do_not_fit_is_not_loaded(tmp_path) -> None:
    def broken(name: str) -> pathlib.Path:
        return write_run(tmp_path / name)

    path = broken("hash")
    with (path / "questions.yaml").open("a") as file:
        file.write("# changed after the run\n")
    with pytest.raises(RunError, match="not the set that run.json names"):
        load_run(path)

    path = broken("model")
    other = transcript("q02", right(DATA["questions"][1]), model="claude-haiku-5-5")
    write_json(path / "transcripts/q02.governed.json", other)
    with pytest.raises(RunError, match="q02 was answered by claude-haiku-5-5"):
        load_run(path)

    path = broken("copied").rename(tmp_path / "elsewhere")
    with pytest.raises(RunError, match="holds the run copied"):
        load_run(path)

    path = broken("name")
    (path / "transcripts/q02.governed.json").rename(path / "transcripts/q99.governed.json")
    with pytest.raises(RunError, match="holds q02"):
        load_run(path)

    path = broken("error")
    error = transcript("q02", None, ended=Ended.ERROR)
    write_json(path / "transcripts/q02.governed.json", error)
    with pytest.raises(RunError, match="does not belong"):
        load_run(path)

    path = broken("answered")
    write_json(path / "failed/q02.governed.1.json", transcript("q02", {"outcome": "refuse"}))
    with pytest.raises(RunError, match="did not fail"):
        load_run(path)


def test_a_file_with_a_wrong_form_is_named_without_its_content(tmp_path) -> None:
    path = write_run(tmp_path / "run")
    file = path / "transcripts/q02.governed.json"
    document = json.loads(file.read_text()) | {"headers": "do-not-show-this"}
    file.write_text(json.dumps(document))
    with pytest.raises(RunError, match=r"q02.governed.json is not valid: headers") as error:
        load_run(path)
    assert "do-not-show-this" not in str(error.value)


# --- the report


def test_the_report_of_a_run(tmp_path) -> None:
    refusal = Call(tool="query_metric", input={}, result="...", is_error=True, rule="row-limit")
    wrong = {
        "outcome": "answer",
        "tables": [table("total|sum", ["<b>9000</b>"], [9000])],
    }
    path = write_run(
        tmp_path / "2026-12-27-full",
        replaced=(
            transcript("q02", wrong, Arm.BASELINE),
            transcript("q22", {"outcome": "refuse"}, steps=(refusal,)),
            transcript("q30", {"outcome": "refuse"}, steps=(refusal,)),
        ),
    )
    text = report(load_run(path), {})
    # The accuracy: 22 of 23 each, for different reasons.
    assert "| Governed tools | 22 | 0 | 1 | 23 |" in text
    assert "| Text-to-SQL | 22 | 1 | 0 | 23 |" in text
    assert "does not serve the metric of q22." in text
    # The refusals: one by the server; q24 is not scored for the baseline.
    assert "| Governed tools | 7 | 1 | 6 | 0 | 7 |" in text
    assert "| Text-to-SQL | 6 | 0 | 6 | 0 | 6 |" in text
    assert "q24 asks to run SQL, which is what text-to-SQL does. It refused; not scored." in text
    # The one wrong answer, with what a model wrote made harmless.
    assert text.count("\n### ") == 1
    assert "### q02, Text-to-SQL: a value is wrong or missing" in text
    assert "| total\\|sum |" in text
    assert "&lt;b>9000&lt;/b>" in text
    # What the numbers rest on.
    info = load_run(path).info
    for fact in (MODEL, "medium effort", "2026-12-27", info.question_set_sha256, info.build):
        assert fact in text
    # 60 conversations at 0.0162.
    assert "| Total | 60 | 6,000 | 60,000 | 600,000 | 120,000 | 0.97 |" in text
    assert "this is the first full run that can be published" in text
    assert report(load_run(path), {}) == text


@pytest.mark.parametrize(
    ("info", "problem"),
    [
        ({"kind": "dry"}, "it is a dry run"),
        ({"uncommitted_changes": True}, "uncommitted changes"),
    ],
)
def test_a_run_that_may_not_be_published(tmp_path, info, problem) -> None:
    with pytest.raises(RunError, match=problem):
        report(load_run(write_run(tmp_path / "run", **info)), {})


def test_an_incomplete_partial_or_unreviewed_run_is_not_reported(tmp_path) -> None:
    path = write_run(tmp_path / "incomplete")
    (path / "transcripts/q07.baseline.json").unlink()
    with pytest.raises(RunError, match="not complete: q07 baseline"):
        report(load_run(path), {})

    data = _set()
    data["review"]["reviewed_by"] = None
    with pytest.raises(RunError, match="nobody has reviewed"):
        report(load_run(write_run(tmp_path / "unreviewed", data)), {})

    path = write_run(tmp_path / "partial")
    info = json.loads((path / "run.json").read_text())
    info["questions"].remove("q30")
    write_json(path / "run.json", info)
    for arm in Arm:
        (path / f"transcripts/q30.{arm}.json").unlink()
    with pytest.raises(RunError, match="does not cover the whole question set"):
        report(load_run(path), {})


# --- changed questions


def _two_runs(tmp_path, data) -> pathlib.Path:
    write_run(tmp_path / "first", started_at="2026-12-27T12:00:00Z")
    return write_run(tmp_path / "second", data, started_at="2027-01-10T12:00:00Z")


def test_a_changed_answer_needs_a_reason(tmp_path) -> None:
    tables = copy.deepcopy(DATA["questions"][1]["tables"])
    tables[0]["rows"] = [[9000.5]]
    data = _set(q02={"tables": tables})
    run = load_run(_two_runs(tmp_path, data))
    [change] = changes(DATA, data)
    with pytest.raises(RunError, match=rf"since first .* q02 \(version {change.version}\)"):
        report(run, {})
    # A reason for another version of the question does not cover this one.
    with pytest.raises(RunError, match="no reason"):
        report(run, {("q02", "0" * 12): "An older change."})

    text = report(run, {("q02", change.version): "ODP counted one patrol twice."})
    changed = text.split("## Changed questions and answers")[1]
    assert "### q02\n\nReason: ODP counted one patrol twice." in changed
    before, now = changed.split("**Now**")
    old = DATA["questions"][1]["tables"][0]["rows"][0][0]
    assert f"| {old} |" in before and "| 9000.5 |" not in before
    assert "| 9000.5 |" in now


def test_what_counts_as_a_change() -> None:
    assert changes(DATA, _set()) == []
    # The reading explains the question to people, and changes no score.
    assert changes(DATA, _set(q02={"reading": "Other words."})) == []
    assert [c.question for c in changes(DATA, _set(q02={"question": "Other words?"}))] == ["q02"]
    fewer = _set()
    gone = fewer["questions"].pop()
    [removed], [added] = changes(DATA, fewer), changes(fewer, DATA)
    assert (removed.question, removed.after) == (gone["id"], None)
    assert (added.question, added.before) == (gone["id"], None)
    # Two header fields that bear on every question.
    other = _set()
    other["reference_date"] = "2027-01-01"
    other["data_range"]["missing"]["bioguardia_ops"].pop()
    assert [c.question for c in changes(DATA, other)] == ["reference_date", "data_range"]


def test_a_change_that_the_answer_does_not_show_is_spelled_out(tmp_path) -> None:
    data = _set(q02={"metrics": ["bioguardia_carbon"], "period": None})
    [change] = changes(DATA, data)
    assert change.fields == ["metrics", "period"]
    text = report(load_run(_two_runs(tmp_path, data)), {("q02", change.version): "A mistake."})
    before, now = text.split("## Changed questions and answers")[1].split("**Now**")
    assert f"Metrics: {', '.join(DATA['questions'][1]['metrics'])}." in before
    assert "Metrics: bioguardia_carbon." in now
    assert "Period: 2026-" in before and "Period: none." in now


def test_only_a_run_that_could_be_published_is_the_one_before(tmp_path) -> None:
    write_run(tmp_path / "dirty", _set(q02={"question": "Dirty?"}), uncommitted_changes=True)
    stopped = write_run(tmp_path / "stopped", _set(q02={"question": "Stopped?"}))
    (stopped / "transcripts/q30.baseline.json").unlink()
    last = write_run(tmp_path / "last", started_at="2027-01-10T12:00:00Z")
    assert "this is the first full run that can be published" in report(load_run(last), {})


def _dry_run(path: pathlib.Path, data: dict, started_at: str) -> pathlib.Path:
    """A dry run that asked q02 and q03 only."""
    write_run(path, data, kind="dry", started_at=started_at)
    info = json.loads((path / "run.json").read_text())
    write_json(path / "run.json", info | {"questions": ["q02", "q03"]})
    for file in (path / "transcripts").iterdir():
        if file.name[:3] not in ("q02", "q03"):
            file.unlink()
    return path


def test_the_first_full_run_lists_what_changed_since_the_first_dry_run(tmp_path) -> None:
    """Whoever changed it had seen the dry run's answers, so the reader has to know."""
    old = _set(q02={"question": "Old q02?"}, q07={"question": "Old q07?"})
    _dry_run(tmp_path / "dry-1", old, "2026-12-26T10:00:00Z")
    _dry_run(tmp_path / "dry-2", DATA, "2026-12-26T11:00:00Z")
    full = load_run(write_run(tmp_path / "full"))
    # A later dry run says nothing about this one.
    _dry_run(tmp_path / "dry-3", _set(q05={"question": "Later?"}), "2027-02-01T12:00:00Z")

    versions = {c.question: c.version for c in changes(old, DATA)}
    assert versions.keys() == {"q02", "q07"}
    with pytest.raises(RunError, match=rf"since dry-1 .* q07 \(version {versions['q07']}\)"):
        report(full, {("q02", versions["q02"]): "Unclear."})

    reasons = {("q02", versions["q02"]): "Unclear.", ("q07", versions["q07"]): "Vague."}
    text = report(full, reasons).split("## Changed questions and answers")[1]
    assert "the first full run that can be published" in text
    assert "came after the dry run dry-1" in text
    q02, q07 = text.split("### q02")[1].split("### q07")
    assert "Reason: Unclear." in q02 and "Old q02?" in q02
    assert "The dry run had asked this question" in q02
    assert "Reason: Vague." in q07 and "Old q07?" in q07
    assert "The dry run had not asked this question" in q07


def test_the_first_full_run_with_the_questions_of_the_dry_run(tmp_path) -> None:
    _dry_run(tmp_path / "dry", DATA, "2026-12-26T10:00:00Z")
    text = report(load_run(write_run(tmp_path / "full")), {})
    assert "None since the dry run dry. This is the first full run" in text


def test_a_run_after_a_published_one_is_not_compared_with_a_dry_run(tmp_path) -> None:
    _dry_run(tmp_path / "dry", _set(q02={"question": "Dry?"}), "2026-12-26T10:00:00Z")
    last = _two_runs(tmp_path, DATA)
    assert "None since first." in report(load_run(last), {})


def test_every_change_since_the_committed_dry_run_has_a_reason() -> None:
    """Also what keeps any of the 30 questions from being reworded unnoticed."""
    dry = load_run(ROOT / "evals/runs/2026-12-26-dry")
    found = {(c.question, c.version) for c in changes(dry.data, DATA)}
    assert found <= load_reasons(ROOT / "evals/changes.yaml").keys()
    # A question reworded without a reason is caught.
    [other] = changes(DATA, _set(q02={"question": "Other words?"}))
    assert (other.question, other.version) not in load_reasons(ROOT / "evals/changes.yaml")


def test_a_relative_path_finds_the_run_before_too(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(_two_runs(tmp_path, _set(q02={"question": "Other words?"})))
    with pytest.raises(RunError, match="changed since first with no reason"):
        report(load_run(pathlib.Path(".")), {})


# --- the command


def test_the_command(tmp_path, capsys) -> None:
    path = write_run(tmp_path / "runs/one")
    (tmp_path / "changes.yaml").write_text("# none\n")
    assert cli.main(["score", str(path)], tmp_path) == 0
    assert json.loads((path / "scores.json").read_text()) == score_sheet(load_run(path))
    assert cli.main(["report", str(path)], tmp_path) == 0
    assert (tmp_path / "reports/one.md").read_text() == report(load_run(path), {})
    capsys.readouterr()

    dry = write_run(tmp_path / "runs/dry", kind="dry")
    assert cli.main(["report", str(dry)], tmp_path) == 1
    assert "it is a dry run" in capsys.readouterr().err
    assert not (tmp_path / "reports/dry.md").exists()


def test_a_report_never_holds_an_api_key(tmp_path, capsys) -> None:
    key = "sk-ant-" + "api03-not-a-real-key"
    path = write_run(tmp_path / "runs/one")
    (tmp_path / "changes.yaml").write_text("")
    # Past `write_json`, which refuses it.
    found = transcript("q02", {"outcome": "answer", "tables": [table("a", [key])]})
    (path / "transcripts/q02.governed.json").write_text(found.model_dump_json())
    assert cli.main(["report", str(path)], tmp_path) == 1
    assert not (tmp_path / "reports/one.md").exists()
    assert key not in capsys.readouterr().err


def test_reasons_are_read_by_question_and_version(tmp_path) -> None:
    file = tmp_path / "changes.yaml"
    file.write_text(
        "- {question: q02, version: abc, reason: Why.}\n- {question: q03, version: d}\n"
    )
    assert load_reasons(file) == {("q02", "abc"): "Why."}
    load_reasons(ROOT / "evals/changes.yaml")


# --- the server


def test_the_server_never_imports_the_harness() -> None:
    """Rule 1: the baseline's SQL tool must have no way into the server."""
    for file in (ROOT / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom):
                names = [node.module or "", *(a.name for a in node.names)]
            assert not {n.split(".")[0] for n in names} & {"evals", "harness"}, file
