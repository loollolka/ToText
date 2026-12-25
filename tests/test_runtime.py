"""Every process that recognizes something prepares the libraries first."""

import ast
import os
import subprocess
import sys
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "vtekst"


def test_reports_to_microsoft_are_off_before_onnxruntime_is_loaded():
    code = (
        "import os, sys; from vtekst.runtime import prepare_libraries; prepare_libraries();"
        "assert 'onnxruntime' not in sys.modules; print(os.environ['ORT_DISABLE_TELEMETRY'])"
    )
    env = {k: v for k, v in os.environ.items() if k != "ORT_DISABLE_TELEMETRY"}
    done = subprocess.run([sys.executable, "-c", code], cwd=PACKAGE.parent, env=env, capture_output=True, text=True)
    assert done.stdout.strip() == "1", done.stderr


def test_every_process_prepares_the_libraries():
    for name in ("worker.py", "diarize_proc.py", "app.py"):
        tree = ast.parse((PACKAGE / name).read_text(encoding="utf-8"))
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "prepare_libraries"]
        assert calls, name
