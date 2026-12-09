"""Selection helpers used by the evolution engine."""

from __future__ import annotations

from opmf.core.models import EvaluationRecord


def rank_records(
    records: list[EvaluationRecord],
    *,
    maximize: bool,
) -> list[EvaluationRecord]:
    """Return successful records ordered from best to worst.

    Candidate ID is a stable tie-breaker, making repeated seeded runs reproducible.
    """
    successful = [
        record
        for record in records
        if record.evaluation.passed and record.evaluation.score is not None
    ]
    if maximize:
        return sorted(
            successful,
            key=lambda record: (-record.evaluation.score, record.candidate.candidate_id),
        )
    return sorted(
        successful,
        key=lambda record: (record.evaluation.score, record.candidate.candidate_id),
    )
