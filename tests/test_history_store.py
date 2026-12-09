from __future__ import annotations

from collections.abc import Mapping

import pytest

from opmf.core import EvaluationResult
from opmf.evolution import EvolutionConfig, EvolutionEngine
from opmf.memory import JsonlHistoryStore


class SimpleObjective:
    def evaluate(self, parameters: Mapping[str, float]) -> EvaluationResult:
        return EvaluationResult(
            score=parameters["x"] ** 2,
            metrics={"absolute_x": abs(parameters["x"])},
        )


def test_jsonl_store_appends_and_reads_complete_run_documents(tmp_path) -> None:
    result = EvolutionEngine(
        EvolutionConfig(
            bounds={"x": (-2.0, 2.0)},
            population_size=2,
            generations=2,
            seed=4,
        )
    ).run({"x": 1.5}, SimpleObjective())

    path = tmp_path / "nested" / "history.jsonl"
    store = JsonlHistoryStore(path)

    saved_path = store.save(result)
    documents = store.load_all()

    assert saved_path == path
    assert len(documents) == 1
    assert documents[0]["schema_version"] == 1
    assert documents[0]["evaluation_count"] == result.evaluation_count
    assert documents[0]["configuration"]["seed"] == 4
    assert documents[0]["evaluator_name"].endswith("SimpleObjective")
    assert documents[0]["best_candidate"]["parameters"]["x"] == (
        result.best_candidate.parameters["x"]
    )
    assert len(documents[0]["history"]) == result.evaluation_count


def test_jsonl_store_appends_multiple_runs(tmp_path) -> None:
    result = EvolutionEngine(
        EvolutionConfig(bounds={"x": (-1.0, 1.0)}, generations=0)
    ).run({"x": 0.5}, SimpleObjective())

    store = JsonlHistoryStore(tmp_path / "history.jsonl")
    store.save(result)
    store.save(result)

    assert len(store.load_all()) == 2


def test_jsonl_store_reports_corrupt_history_line(tmp_path) -> None:
    path = tmp_path / "history.jsonl"
    path.write_text(
        '{"schema_version": 1, "run_id": "valid", "history": [], '
        '"evaluation_count": 0}\\nnot-json\\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="line 2"):
        JsonlHistoryStore(path).load_all()


def test_jsonl_store_rejects_malformed_run_documents(tmp_path) -> None:
    path = tmp_path / "history.jsonl"
    path.write_text(
        '{"schema_version": 1, "run_id": "bad", "history": [], '
        '"evaluation_count": 1}\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Invalid run document"):
        JsonlHistoryStore(path).load_all()


def test_missing_history_file_returns_empty_list(tmp_path) -> None:
    assert JsonlHistoryStore(tmp_path / "missing.jsonl").load_all() == []
