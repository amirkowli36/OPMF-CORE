"""Append-only JSON Lines persistence for evolution run results."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from opmf.core.models import Candidate, EvaluationResult, RunResult


def _candidate_to_dict(candidate: Candidate | None) -> dict[str, Any] | None:
    if candidate is None:
        return None
    return {
        "candidate_id": candidate.candidate_id,
        "parameters": dict(candidate.parameters),
        "generation": candidate.generation,
        "parent_id": candidate.parent_id,
    }


def _evaluation_to_dict(
    evaluation: EvaluationResult | None,
) -> dict[str, Any] | None:
    if evaluation is None:
        return None
    return {
        "score": evaluation.score,
        "metrics": dict(evaluation.metrics),
        "passed": evaluation.passed,
        "reason": evaluation.reason,
    }


def run_result_to_dict(result: RunResult) -> dict[str, Any]:
    """Convert a run result to a versioned, JSON-compatible document."""
    if not isinstance(result, RunResult):
        raise TypeError("result must be a RunResult")

    history = [
        {
            "candidate": _candidate_to_dict(record.candidate),
            "evaluation": _evaluation_to_dict(record.evaluation),
        }
        for record in result.history
    ]

    return {
        "schema_version": 1,
        "run_id": result.run_id,
        "generations_completed": result.generations_completed,
        "evaluation_count": result.evaluation_count,
        "stop_reason": result.stop_reason,
        "evaluator_name": result.evaluator_name,
        "configuration": dict(result.configuration),
        "best_candidate": _candidate_to_dict(result.best_candidate),
        "best_evaluation": _evaluation_to_dict(result.best_evaluation),
        "history": history,
    }


class JsonlHistoryStore:
    """Persist complete run documents as one JSON object per line."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def save(self, result: RunResult) -> Path:
        """Append one run; parent directories are created when necessary."""
        document = run_result_to_dict(result)
        line = json.dumps(
            document,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )

        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8", newline="\n") as history_file:
            history_file.write(line)
            history_file.write("\n")
            history_file.flush()

        return self.path

    def load_all(self) -> list[dict[str, Any]]:
        """Read all stored runs and report malformed lines with their line number."""
        if not self.path.exists():
            return []

        documents: list[dict[str, Any]] = []
        with self.path.open("r", encoding="utf-8") as history_file:
            for line_number, raw_line in enumerate(history_file, start=1):
                if not raw_line.strip():
                    continue
                try:
                    document = json.loads(raw_line)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"Invalid JSON in {self.path} at line {line_number}"
                    ) from exc
                if not isinstance(document, dict):
                    raise TypeError(
                        f"Expected a JSON object in {self.path} at line {line_number}"
                    )
                if document.get("schema_version") != 1:
                    raise ValueError(
                        f"Unsupported history schema in {self.path} "
                        f"at line {line_number}"
                    )
                if (
                    not isinstance(document.get("run_id"), str)
                    or not isinstance(document.get("history"), list)
                    or document.get("evaluation_count") != len(document["history"])
                ):
                    raise ValueError(
                        f"Invalid run document in {self.path} at line {line_number}"
                    )
                documents.append(document)

        return documents
