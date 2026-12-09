from __future__ import annotations

import json
import os
from pathlib import Path
import uuid

import pytest

from opmf.integrations.arsi_bridge import ArsiClient


@pytest.mark.skipif(
    not all(
        os.environ.get(key)
        for key in (
            "OPMF_ARSI_COMMAND",
            "OPMF_ARSI_WORKSPACE",
            "OPMF_ARSI_RECIPE",
        )
    ),
    reason="ARSI integration environment is not configured",
)
def test_real_arsi_minimal_experiment_through_opmf_bridge() -> None:
    command = json.loads(os.environ["OPMF_ARSI_COMMAND"])
    assert isinstance(command, list) and all(isinstance(item, str) for item in command)

    plugin_dirs = [os.environ["OPMF_ARSI_PLUGIN_DIR"]] if os.environ.get(
        "OPMF_ARSI_PLUGIN_DIR"
    ) else []
    client = ArsiClient(
        command=command,
        workspace=Path(os.environ["OPMF_ARSI_WORKSPACE"]),
        recipe_path=os.environ["OPMF_ARSI_RECIPE"],
        plugin_dirs=plugin_dirs,
        timeout_seconds=300,
        max_output_bytes=2_000_000,
    )

    doctor = client.doctor(timeout_seconds=120)
    assert doctor.payload.get("recipeId"), doctor.payload
    assert not any(
        item.get("status") == "failed"
        for item in doctor.payload.get("checks", [])
        if isinstance(item, dict)
    ), doctor.payload

    experiment_id = "opmf-bridge-" + uuid.uuid4().hex[:12]
    run = client.run(experiment_id, timeout_seconds=240)
    assert run.status == "succeeded", run.payload

    record = client.show(experiment_id, timeout_seconds=60)
    assert record.status == "succeeded", record.payload
    assert record.payload.get("id") == experiment_id
