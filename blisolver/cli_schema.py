"""Describe the live argparse surface using the frozen CLI Spec v0.2 schema."""

from __future__ import annotations

import argparse

from . import __version__

# Effects are conservative because the exact effect can depend on arguments and settings.
DEFAULT_STDOUT = {
    "doctor": "text", "ingest": "none", "live": "none", "mcp": "json-rpc",
    "probe": "json", "schema": "json", "songcut": "json",
}


def _argument(action: argparse.Action) -> dict:
    positional = not action.option_strings
    name = action.dest if positional else action.option_strings[0]
    kind = {int: "integer", float: "number"}.get(action.type, "string")
    if action.nargs == 0:
        kind = "boolean"
    if isinstance(action, argparse._AppendAction):
        kind += "[]"
    result = {
        "name": name,
        "type": kind,
        "required": action.nargs not in ("?", "*") if positional else action.required,
    }
    if action.default is not None and action.default != argparse.SUPPRESS:
        result["default"] = action.default
    if action.choices is not None:
        result["enum"] = list(action.choices)
    if action.help:
        result["description"] = action.help
    if len(action.option_strings) > 1:
        result["aliases"] = action.option_strings[1:]
    return result


def command_schema(parser: argparse.ArgumentParser, name: str | None = None) -> dict:
    routes = next(action for action in parser._actions if isinstance(action, argparse._SubParsersAction))
    descriptions = {choice.dest: choice.help for choice in routes._choices_actions}
    commands = []
    for verb, command in routes.choices.items():
        if name is not None and verb != name:
            continue
        entry = {
            "name": verb,
            "description": descriptions[verb],
            "args": [_argument(action) for action in command._actions if action.dest != "help"],
            "x-blisolver-stdout": DEFAULT_STDOUT.get(verb, "unknown"),
            "x-blisolver-format-json": verb != "mcp",
        }
        if verb != "probe":
            entry["mutating"] = verb != "schema"
        commands.append(entry)
    return {
        "$schema": "https://clispec.dev/schema/v0.2.json",
        "clispec": "0.2",
        "name": parser.prog,
        "version": __version__,
        "command_layout": "flat",
        "global_args": [_argument(action) for action in parser._actions
                        if action.option_strings and action.dest != "help"],
        "commands": commands,
    }
