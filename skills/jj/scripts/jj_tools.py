"""Rung 2: typed jj tool wrappers with a bounded action space.

Exposes jj as structured tools (JSON schema) instead of raw shell, so a model
cannot invent flags and cannot reach destructive subcommands by accident.

- `TOOL_SPECS`: OpenAI function-calling schemas.
- `dispatch(name, args, cwd)`: validate + execute one tool call, return structured result.
- Destructive tools (`abandon`, `op_restore`) require `confirm=True` AND are refused
  unless the caller's policy enables them.

Usage:
    from jj_tools import dispatch, TOOL_SPECS
    result = dispatch("jj_new", {"revset": "@-"}, cwd="/repo")
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from typing import Any


class JjError(RuntimeError):
    pass


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    argv: tuple[str, ...]  # jj subcommand prefix; extra args appended from validated params
    destructive: bool = False


def _schema(**props: Any) -> dict[str, Any]:
    required = [k for k, v in props.items() if v.pop("_required", False)]
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


def _p(type_: str, description: str, *, required: bool = False, **extra: Any) -> dict[str, Any]:
    d = {"type": type_, "description": description, **extra}
    if required:
        d["_required"] = True
    return d


TOOL_SPECS: dict[str, ToolSpec] = {
    s.name: s
    for s in [
        ToolSpec("jj_status", "Show working-copy status.", _schema(), ("status",)),
        ToolSpec("jj_diff", "Show working-copy diff (optionally a revset).",
                 _schema(revset=_p("string", "Revset to diff, e.g. '@-'")), ("diff",)),
        ToolSpec("jj_log", "Show commit log for a revset.",
                 _schema(revset=_p("string", "Revset, default '::@'"), limit=_p("integer", "Max commits", minimum=1, maximum=100)),
                 ("log",)),
        ToolSpec("jj_new", "Start a new commit as a child of a revset (default '@').",
                 _schema(revset=_p("string", "Parent revset, default '@'"), message=_p("string", "Commit message")),
                 ("new",)),
        ToolSpec("jj_describe", "Set the message of a commit (default '@').",
                 _schema(message=_p("string", "New message", required=True), revset=_p("string", "Target revset, default '@'")),
                 ("describe",)),
        ToolSpec("jj_squash", "Move changes from a commit into its parent (or into '@').",
                 _schema(from_revset=_p("string", "Source revset, default '@'"), into=_p("string", "Destination, default parent of source")),
                 ("squash",)),
        ToolSpec("jj_split", "Split a commit: filesets go to the first part, the rest to a new child commit.",
                 _schema(paths=_p("array", "Filesets for the first part", items={"type": "string"}, minItems=1, required=True),
                          revset=_p("string", "Commit to split, default '@'"),
                          message=_p("string", "Message for the remaining part")),
                 ("split",)),
        ToolSpec("jj_rebase", "Rebase a commit and its descendants onto a destination.",
                 _schema(source=_p("string", "Source revset ('-s')", required=True), destination=_p("string", "Destination revset ('-d')", required=True)),
                 ("rebase",)),
        ToolSpec("jj_bookmark_set", "Create or move a bookmark to a revset.",
                 _schema(name=_p("string", "Bookmark name", required=True, pattern=r"^[A-Za-z0-9._/-]+$"), revset=_p("string", "Target revset, default '@'")),
                 ("bookmark",)),
        ToolSpec("jj_git_push", "Push a bookmark to its Git remote.",
                 _schema(bookmark=_p("string", "Bookmark to push", required=True)),
                 ("git",)),
        ToolSpec("jj_git_fetch", "Fetch from the Git remote.", _schema(), ("git",)),
        ToolSpec("jj_undo", "Undo the last operation.", _schema(), ("undo",)),
        ToolSpec("jj_op_log", "Show the operation log (last N operations).",
                 _schema(limit=_p("integer", "Max operations", minimum=1, maximum=50)), ("op",)),
        ToolSpec("jj_abandon", "Abandon a commit; children rebase onto its parent. Requires confirm=true.",
                 _schema(revset=_p("string", "Revset to abandon", required=True), confirm=_p("boolean", "Must be true", required=True)),
                 ("abandon",), destructive=True),
        ToolSpec("jj_op_restore", "Restore the repo to a past operation. Requires confirm=true.",
                 _schema(op_id=_p("string", "Operation id from jj_op_log", required=True), confirm=_p("boolean", "Must be true", required=True)),
                 ("op",), destructive=True),
    ]
}

# Subcommands that take a positional action word after the group prefix.
_GROUP_ACTIONS = {
    "bookmark": "set",
    "git": None,   # action comes from the tool name: push / fetch
    "op": None,    # action comes from the tool name: log / restore
}


class JjExecutor:
    def __init__(self, cwd: str, jj: str = "jj", allow_destructive: bool = False, timeout: int = 60):
        self.cwd = cwd
        self.jj = jj
        self.allow_destructive = allow_destructive
        self.timeout = timeout

    def run(self, argv: list[str], stdin: str | None = None) -> dict[str, Any]:
        # A no-op editor keeps non-interactive tool calls from blocking on nano/vim.
        proc = subprocess.run(
            [self.jj, "--config", 'ui.editor=["true"]', *argv], cwd=self.cwd, input=stdin,
            capture_output=True, text=True, timeout=self.timeout,
        )
        return {
            "ok": proc.returncode == 0,
            "exit_code": proc.returncode,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
            "command": " ".join([self.jj, *argv]),
        }

    def dispatch(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        spec = TOOL_SPECS.get(name)
        if spec is None:
            raise JjError(f"unknown tool: {name}")
        self._validate(spec.parameters, args)
        if spec.destructive:
            if not self.allow_destructive:
                raise JjError(f"{name} refused: destructive tools are disabled by policy")
            if not args.get("confirm"):
                raise JjError(f"{name} refused: pass confirm=true")

        argv = list(spec.argv)
        if name == "jj_bookmark_set":
            argv += ["set", args["name"]]
        elif name == "jj_git_push":
            argv += ["push", "--bookmark", args["bookmark"]]
        elif name == "jj_git_fetch":
            argv += ["fetch"]
        elif name == "jj_op_log":
            argv += ["log"]
            if args.get("limit"):
                argv += ["--limit", str(args["limit"])]
        elif name == "jj_op_restore":
            argv += ["restore", args["op_id"]]
        elif name == "jj_log":
            # FILESETS is positional; put it after the options.
            argv += ["-r", args.get("revset", "::@")]
            if args.get("limit"):
                argv += ["-n", str(args["limit"])]
        elif name == "jj_diff" and args.get("revset"):
            argv += ["-r", args["revset"]]
        elif name == "jj_new":
            if args.get("revset"):
                argv.append(args["revset"])
            if args.get("message"):
                argv += ["-m", args["message"]]
        elif name == "jj_describe":
            argv += ["-m", args["message"]]
            if args.get("revset"):
                argv += ["-r", args["revset"]]
        elif name == "jj_squash":
            if args.get("from_revset"):
                argv += ["-f", args["from_revset"]]
            if args.get("into"):
                argv += ["-t", args["into"]]
        elif name == "jj_split":
            # jj split has no -m; message is applied afterwards via jj describe on the remaining commit.
            if args.get("revset"):
                argv += ["-r", args["revset"]]
            argv += args["paths"]
        elif name == "jj_rebase":
            argv += ["-s", args["source"], "-d", args["destination"]]
        elif name == "jj_abandon":
            argv.append(args["revset"])

        result = self.run(argv)
        if name == "jj_split" and result["ok"] and args.get("message"):
            # The remaining changes live in the new child commit, now '@'.
            desc = self.run(["describe", "-r", "@", "-m", args["message"]])
            result["followup"] = desc
            result["ok"] = desc["ok"]
        return result

    @staticmethod
    def _validate(schema: dict[str, Any], args: dict[str, Any]) -> None:
        props = schema.get("properties", {})
        unknown = set(args) - set(props)
        if unknown:
            raise JjError(f"unexpected arguments: {sorted(unknown)}")
        for r in schema.get("required", []):
            if r not in args:
                raise JjError(f"missing required argument: {r}")
        for key, value in args.items():
            p = props[key]
            t = p.get("type")
            ok = {
                "string": isinstance(value, str),
                "boolean": isinstance(value, bool),
                "integer": isinstance(value, int) and not isinstance(value, bool),
                "array": isinstance(value, list),
            }.get(t, True)
            if not ok:
                raise JjError(f"{key}: expected {t}, got {type(value).__name__}")
            if t == "integer":
                if "minimum" in p and value < p["minimum"]:
                    raise JjError(f"{key}: below minimum")
                if "maximum" in p and value > p["maximum"]:
                    raise JjError(f"{key}: above maximum")
            if t == "array":
                if "minItems" in p and len(value) < p["minItems"]:
                    raise JjError(f"{key}: needs at least {p['minItems']} item(s)")
                item_t = p.get("items", {}).get("type")
                if item_t and not all(_matches(i, item_t) for i in value):
                    raise JjError(f"{key}: items must be {item_t}")


def _matches(value: Any, t: str) -> bool:
    return {
        "string": isinstance(value, str),
        "boolean": isinstance(value, bool),
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "number": isinstance(value, (int, float)) and not isinstance(value, bool),
    }.get(t, True)


def openai_tool_defs() -> list[dict[str, Any]]:
    """Tool definitions in OpenAI function-calling format."""
    return [
        {"type": "function",
         "function": {"name": s.name, "description": s.description,
                      "parameters": {k: v for k, v in s.parameters.items() if k != "additionalProperties"}
                      | {"additionalProperties": False}}}
        for s in TOOL_SPECS.values()
    ]


def dispatch(name: str, args: dict[str, Any], cwd: str, **kwargs: Any) -> dict[str, Any]:
    return JjExecutor(cwd, **kwargs).dispatch(name, args)


if __name__ == "__main__":
    print(json.dumps(openai_tool_defs(), indent=2))
