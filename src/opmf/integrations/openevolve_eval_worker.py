"""Container-side worker for executing trusted evaluation bundles and candidates."""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import math
import sys
import traceback
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def _native(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("metrics cannot contain NaN or infinity")
        return value
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise TypeError("metric object keys must be strings")
        return {key: _native(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_native(item) for item in value]
    item = getattr(value, "item", None)
    if callable(item):
        return _native(item())
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        return _native(tolist())
    raise TypeError(f"metric contains a non-JSON value: {type(value).__name__}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--program", required=True)
    parser.add_argument("--evaluator", required=True)
    parser.add_argument("--bundle-root", required=True)
    args = parser.parse_args()

    workspace = Path("/workspace").resolve(strict=True)
    program_path = Path(args.program).resolve(strict=True)
    evaluator_path = Path(args.evaluator).resolve(strict=True)
    bundle_root = Path(args.bundle_root).resolve(strict=True)

    for label, path in (
        ("program", program_path),
        ("evaluator", evaluator_path),
        ("bundle_root", bundle_root),
    ):
        if not path.is_relative_to(workspace):
            raise ValueError(f"{label} path escaped the read-only workspace")
    if program_path.suffix != ".py" or evaluator_path.suffix != ".py":
        raise ValueError("program and evaluator must be Python files")

    sys.path.insert(0, str(workspace))
    sys.path.insert(0, str(bundle_root))
    spec = importlib.util.spec_from_file_location("opmf_user_evaluator", evaluator_path)
    if spec is None or spec.loader is None:
        raise ImportError("unable to load configured evaluator module")
    module = importlib.util.module_from_spec(spec)

    with contextlib.redirect_stdout(sys.stderr):
        spec.loader.exec_module(module)
        evaluate = getattr(module, "evaluate", None)
        if not callable(evaluate):
            raise TypeError("evaluation module must define evaluate(program_path)")
        result = evaluate(str(program_path))

    metrics = result if isinstance(result, Mapping) else getattr(result, "metrics", None)
    if not isinstance(metrics, Mapping) or not metrics:
        raise TypeError("evaluate(program_path) must return a non-empty metrics mapping")
    payload = {"metrics": _native(metrics)}
    print(json.dumps(payload, allow_nan=False, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:  # noqa: BLE001 - report all worker failures to the container caller
        traceback.print_exc(file=sys.stderr)
        raise SystemExit(2)
