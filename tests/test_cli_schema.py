import json
import os
import subprocess
import sys

from blisolver import doctor
from blisolver.cli import build_parser, main


def test_schema_is_discoverable_without_settings_or_data_directories(tmp_path):
    data = tmp_path / "unused"
    completed = subprocess.run(
        [sys.executable, "-m", "blisolver.cli", "schema"],
        env={**os.environ, "BLISOLVER_DATA_DIR": str(data), "BLISOLVER_DANMAKU_MAX_TOKENS": "invalid"},
        capture_output=True, text=True, check=True, timeout=10,
    )
    document = json.loads(completed.stdout)
    assert not completed.stderr
    assert not data.exists()
    assert document["clispec"] == "0.2"
    assert document["command_layout"] == "flat"
    commands = {entry["name"]: entry for entry in document["commands"]}
    routes = next(action for action in build_parser()._actions if isinstance(action.choices, dict))
    assert commands.keys() == routes.choices.keys()
    assert commands["schema"]["mutating"] is False
    assert commands["mcp"]["x-blisolver-format-json"] is False


def test_filtered_schema_and_format_flag_match_the_running_cli(capsys, monkeypatch):
    monkeypatch.setenv("BLISOLVER_DANMAKU_MAX_TOKENS", "invalid")
    assert main(["schema", "songcut"]) == 0
    document = json.loads(capsys.readouterr().out)
    [command] = document["commands"]
    assert command["name"] == "songcut"
    args = {arg["name"]: arg for arg in command["args"]}
    assert args["source"]["required"] is False
    assert args["--reference-audio"]["type"] == "string[]"
    assert args["--backend"]["enum"] == ["none", "whisper", "dashscope"]

    assert main(["--format", "json", "songcut", "--plan", "sample.wav"]) == 0
    explicit = json.loads(capsys.readouterr().out)
    assert main(["songcut", "--plan", "--json", "sample.wav"]) == 0
    assert explicit == json.loads(capsys.readouterr().out)

    monkeypatch.setattr(doctor, "main", lambda as_json: 0 if as_json else 1)
    assert main(["--format", "json", "doctor"]) == 0
    assert main(["doctor", "--json"]) == 0
    assert main(["doctor"]) == 1
