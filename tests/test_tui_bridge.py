import json
import os
import subprocess
import sys


def test_job_reader_accepts_multiple_requests_and_rejects_writes(tmp_path):
    job_id = "0" * 32
    read = {"operation": "live-get", "request": {"job_id": job_id}}
    inputs = [read | {"id": 1}, {"id": 2, "operation": "live-start"}, read | {"id": 3}]
    process = subprocess.run(
        [sys.executable, "-m", "blisolver.tui_bridge", "--serve"],
        input="\n".join(map(json.dumps, inputs)) + "\n",
        capture_output=True, text=True, check=True, timeout=10,
        env={**os.environ, "BLISOLVER_DATA_DIR": str(tmp_path)},
    )
    first, rejected, last = map(json.loads, process.stdout.splitlines())
    assert [first["id"], rejected["id"], last["id"]] == [1, 2, 3]
    assert first["data"]["status"] == "unknown"
    assert first["data"]["job_id"] == job_id
    assert rejected["data"]["bridge_error"] is True
    assert "only accepts read operations" in rejected["data"]["error"]
    assert first["data"] == last["data"]
