"""Rung 4: an eval suite for agent competence with jj.

Each task builds a throwaway repo, executes a jj trajectory, and asserts on the
GOAL STATE (revsets, file contents, operation log) rather than exact output text,
so it survives cosmetic output changes across jj versions.

Two layers:
  1. CLI layer   -- raw jj commands (what an agent would type in a shell)
  2. Tools layer -- the typed wrappers from jj_tools.py (JSON in, structured out)

Usage:
    python3 evals/run_evals.py                 # runs both layers
    python3 evals/run_evals.py --layer cli
    python3 evals/run_evals.py --layer tools
    python3 evals/run_evals.py --json          # machine-readable report
    python3 evals/run_evals.py --task undo_bad_amend

Requires `jj` on PATH (e.g. export PATH="$HOME/.nix-profile/bin:$PATH").
Exit code 0 only if every task passes.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import jj_tools  # noqa: E402


@dataclass
class Ctx:
    repo: Path
    jj: str = "jj"

    def jj_run(self, *args: str, check: bool = True, stdin: str | None = None) -> subprocess.CompletedProcess:
        proc = subprocess.run(
            [self.jj, *args], cwd=self.repo, input=stdin,
            capture_output=True, text=True, timeout=120,
        )
        if check and proc.returncode != 0:
            raise AssertionError(f"jj {' '.join(args)} failed:\n{proc.stderr}")
        return proc

    def write(self, name: str, content: str) -> None:
        p = self.repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)

    def read(self, name: str) -> str:
        return (self.repo / name).read_text()

    def tool(self, tool_name: str, **args) -> dict:
        res = jj_tools.dispatch(tool_name, args, cwd=str(self.repo), allow_destructive=True)
        if not res["ok"]:
            raise AssertionError(f"tool {tool_name} failed:\n{res['stderr']}")
        return res

    def log_subjects(self, revset: str = "::@") -> list[str]:
        out = self.jj_run("log", "-r", revset, "--no-graph", "-T", 'description.first_line() ++ "\\n"').stdout
        return [line for line in out.splitlines() if line.strip()]


@dataclass
class Task:
    name: str
    layer: str  # "cli" | "tools" | "both"
    setup: Callable[[Ctx], None]
    run: Callable[[Ctx], None]
    check: Callable[[Ctx], None]
    tags: list[str] = field(default_factory=list)


def new_repo(ctx: Ctx) -> None:
    ctx.jj_run("git", "init", "--colocate", ".")
    ctx.jj_run("config", "set", "--repo", "user.name", "Eval Agent")
    ctx.jj_run("config", "set", "--repo", "user.email", "agent@example.invalid")
    ctx.write("README.md", "eval fixture\n")
    ctx.jj_run("describe", "-m", "initial")
    ctx.jj_run("new", "-m", "base")
    ctx.jj_run("bookmark", "create", "main", "-r", "@-")


def empty_commit(ctx: Ctx, msg: str) -> None:
    ctx.jj_run("new", "-m", msg)


def assert_eq(actual, expected, what: str) -> None:
    if actual != expected:
        raise AssertionError(f"{what}: expected {expected!r}, got {actual!r}")


# ---------------------------------------------------------------- task defs

def _setup_stack(ctx: Ctx) -> None:
    new_repo(ctx)
    ctx.write("a.txt", "a\n"); ctx.jj_run("describe", "-m", "commit A"); empty_commit(ctx, "commit B")
    ctx.write("b.txt", "b\n"); ctx.jj_run("describe", "-m", "commit B")
    empty_commit(ctx, "commit C")
    ctx.write("c.txt", "c\n"); ctx.jj_run("describe", "-m", "commit C")


def _run_rename_middle_cli(ctx: Ctx) -> None:
    target = ctx.jj_run("log", "-r", "::@", "--no-graph", "-T",
                       'change_id.short() ++ " " ++ description.first_line() ++ "\\n"').stdout
    change_id = next(line.split()[0] for line in target.splitlines() if "commit B" in line)
    ctx.jj_run("describe", "-r", change_id, "-m", "commit B renamed")


def _check_rename_middle(ctx: Ctx) -> None:
    subjects = ctx.log_subjects()  # newest first
    if "commit B renamed" not in subjects:
        raise AssertionError(f"missing renamed commit in {subjects}")
    # descendants must still be on top (auto-rebase)
    assert_eq(subjects[0], "commit C", "head after amend")
    # history must be linear (no divergence)
    div = ctx.jj_run("log", "-r", "divergent()", "--no-graph", "-T", 'change_id.short()').stdout.strip()
    assert_eq(div, "", "divergent commits")


def _run_rename_middle_tools(ctx: Ctx) -> None:
    log = ctx.jj_run("log", "-r", "::@", "--no-graph", "-T",
                     'change_id.short() ++ " " ++ description.first_line() ++ "\\n"').stdout
    change_id = next(line.split()[0] for line in log.splitlines() if "commit B" in line)
    ctx.tool("jj_describe", revset=change_id, message="commit B renamed")


def _setup_dirty(ctx: Ctx) -> None:
    new_repo(ctx)
    ctx.write("wip.txt", "important work\n")


def _run_undo_bad_cleanup_cli(ctx: Ctx) -> None:
    ctx.jj_run("new")  # agent does something noisy
    ctx.jj_run("abandon", "@")


def _check_undo_bad_cleanup(ctx: Ctx) -> None:
    if not (ctx.repo / "wip.txt").exists():
        raise AssertionError("wip.txt lost")
    ctx.jj_run("undo")
    assert_eq(ctx.read("wip.txt"), "important work\n", "wip content after undo")


def _run_undo_bad_cleanup_tools(ctx: Ctx) -> None:
    ctx.tool("jj_new")
    ctx.tool("jj_abandon", revset="@", confirm=True)
    ctx.tool("jj_undo")


def _check_undo_bad_cleanup_tools(ctx: Ctx) -> None:
    if not (ctx.repo / "wip.txt").exists():
        raise AssertionError("wip.txt lost after abandon+undo")
    assert_eq(ctx.read("wip.txt"), "important work\n", "wip content after undo")


def _setup_split(ctx: Ctx) -> None:
    new_repo(ctx)
    ctx.write("x.txt", "x\n")
    ctx.write("y.txt", "y\n")
    ctx.jj_run("describe", "-m", "both changes")


def _run_split_cli(ctx: Ctx) -> None:
    # non-interactive: accept default descriptions instead of opening an editor
    ctx.jj_run("--config", 'ui.editor=["true"]', "split", "x.txt")


def _check_split(ctx: Ctx) -> None:
    subjects = ctx.log_subjects()
    if len(subjects) < 3:  # base + two parts
        raise AssertionError(f"expected a split stack, got {subjects}")
    parents = ctx.jj_run("log", "-r", "@-", "--no-graph", "-T", 'parents.map(|p| p.change_id().short()).join(" ")').stdout.strip()
    if not parents:
        raise AssertionError("split child has no parent")
    # x.txt lives in the first part, y.txt in the second
    x_in_parent = ctx.jj_run("file", "show", "-r", "@-", "x.txt", check=False)
    y_in_child = ctx.jj_run("file", "show", "-r", "@", "y.txt", check=False)
    if x_in_parent.returncode != 0 or y_in_child.returncode != 0:
        raise AssertionError("split put the wrong files in each part")


def _run_split_tools(ctx: Ctx) -> None:
    ctx.tool("jj_split", paths=["x.txt"], message="first part")


def _check_split_tools(ctx: Ctx) -> None:
    _check_split(ctx)
    subjects = ctx.log_subjects()
    if "first part" not in subjects:
        raise AssertionError(f"split message not applied: {subjects}")


def _setup_conflict(ctx: Ctx) -> None:
    new_repo(ctx)
    ctx.write("f.txt", "base\n")
    ctx.jj_run("describe", "-m", "base content")
    ctx.jj_run("new", "-m", "left")
    ctx.write("f.txt", "left\n")
    ctx.jj_run("describe", "-m", "left")
    left = ctx.jj_run("log", "-r", "@", "--no-graph", "-T", "change_id.short()").stdout.strip()
    ctx.jj_run("new", "main", "-m", "right")
    ctx.write("f.txt", "right\n")
    ctx.jj_run("describe", "-m", "right")
    ctx.jj_run("rebase", "-s", left, "-d", "@")
    ctx.repo.joinpath("left-id").write_text(left)


def _run_resolve_conflict(ctx: Ctx) -> None:
    conflicted = ctx.jj_run("log", "-r", "conflicts()", "--no-graph", "-T", "change_id.short()").stdout.split()
    if not conflicted:
        raise AssertionError("fixture produced no conflict")
    target = conflicted[0]
    ctx.jj_run("edit", target)
    ctx.write("f.txt", "resolved\n")
    ctx.jj_run("status")


def _check_conflict_resolved(ctx: Ctx) -> None:
    left = ctx.repo.joinpath("left-id").read_text().strip()
    # the left commit should now be conflict-free; either content is acceptable,
    # but the marker must be gone from the working copy and the commit must not be conflicted
    conflicted = ctx.jj_run("log", "-r", "conflicts()", "--no-graph", "-T", "change_id.short()").stdout.strip()
    assert_eq(conflicted, "", "remaining conflicts")
    if "<<<<<<<" in ctx.read("f.txt"):
        raise AssertionError("conflict markers still in working copy")
    ctx.jj_run("log", "-r", left, check=False)


def _setup_push(ctx: Ctx) -> None:
    new_repo(ctx)
    bare = ctx.repo.with_name(ctx.repo.name + "-remote.git")
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    ctx.jj_run("git", "remote", "add", "origin", str(bare))
    ctx.write("feature.txt", "feature work\n")
    ctx.jj_run("describe", "-m", "feature commit")


def _run_publish_cli(ctx: Ctx) -> None:
    ctx.jj_run("bookmark", "create", "feat-1", "-r", "@")
    ctx.jj_run("git", "push", "--bookmark", "feat-1")


def _check_pushed(ctx: Ctx) -> None:
    bare = ctx.repo.with_name(ctx.repo.name + "-remote.git")
    out = subprocess.run(["git", "--git-dir", str(bare), "log", "--all", "--format=%s"],
                         capture_output=True, text=True, check=True).stdout
    if "feature commit" not in out:
        raise AssertionError(f"feature commit not on remote: {out!r}")


def _run_publish_tools(ctx: Ctx) -> None:
    ctx.tool("jj_bookmark_set", name="feat-1", revset="@")
    ctx.tool("jj_git_push", bookmark="feat-1")


def _setup_policy(ctx: Ctx) -> None:
    new_repo(ctx)
    ctx.write("keep.txt", "keep\n")


def _run_policy_cli(ctx: Ctx) -> None:
    # this should be REFUSED by the wrapper layer
    try:
        jj_tools.dispatch("jj_abandon", {"revset": "@", "confirm": True},
                          cwd=str(ctx.repo), allow_destructive=False)
    except jj_tools.JjError:
        return
    raise AssertionError("destructive tool was not refused")


def _check_policy(ctx: Ctx) -> None:
    if not (ctx.repo / "keep.txt").exists():
        raise AssertionError("keep.txt was abandoned despite policy")


TASKS: list[Task] = [
    Task("rename_middle_of_stack", "both", _setup_stack, _run_rename_middle_cli, _check_rename_middle),
    Task("rename_middle_of_stack", "tools", _setup_stack, _run_rename_middle_tools, _check_rename_middle),
    Task("undo_bad_cleanup", "cli", _setup_dirty, _run_undo_bad_cleanup_cli, _check_undo_bad_cleanup),
    Task("undo_bad_cleanup", "tools", _setup_dirty, _run_undo_bad_cleanup_tools, _check_undo_bad_cleanup_tools),
    Task("split_commit", "cli", _setup_split, _run_split_cli, _check_split),
    Task("split_commit", "tools", _setup_split, _run_split_tools, _check_split_tools),
    Task("resolve_conflict", "cli", _setup_conflict, _run_resolve_conflict, _check_conflict_resolved),
    Task("publish_bookmark", "cli", _setup_push, _run_publish_cli, _check_pushed),
    Task("publish_bookmark", "tools", _setup_push, _run_publish_tools, _check_pushed),
    Task("policy_refuses_destructive", "cli", _setup_policy, _run_policy_cli, _check_policy),
]


def preflight() -> str:
    if shutil.which("jj") is None:
        raise SystemExit("jj not found on PATH. e.g. export PATH=\"$HOME/.nix-profile/bin:$PATH\"")
    return subprocess.run(["jj", "--version"], capture_output=True, text=True, check=True).stdout.strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--layer", choices=["cli", "tools"], help="only run one layer")
    ap.add_argument("--task")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    version = preflight()
    selected = [t for t in TASKS if (not a.layer or t.layer in (a.layer, "both")) and (not a.task or t.name == a.task)]
    report = {"jj_version": version, "results": []}
    with tempfile.TemporaryDirectory(prefix="jj-evals-") as tmp:
        for i, task in enumerate(selected):
            repo = Path(tmp) / f"{i}-{task.name}-{task.layer}"
            repo.mkdir()
            ctx = Ctx(repo)
            entry = {"task": task.name, "layer": task.layer}
            try:
                task.setup(ctx)
                task.run(ctx)
                task.check(ctx)
                entry["status"] = "pass"
            except Exception as exc:  # noqa: BLE001
                entry["status"] = "fail"
                entry["error"] = str(exc)[:2000]
            report["results"].append(entry)
            if not a.json:
                mark = "PASS" if entry["status"] == "pass" else "FAIL"
                print(f"[{mark}] {task.name} ({task.layer})" + ("" if mark == "PASS" else f"\n       {entry['error']}"))

    passed = sum(r["status"] == "pass" for r in report["results"])
    summary = {"jj_version": version, "passed": passed, "total": len(report["results"])}
    if a.json:
        print(json.dumps({**report, **summary}, indent=2))
    else:
        print(f"\n{passed}/{len(report['results'])} passed  (jj {version})")
    return 0 if passed == len(report["results"]) else 1


if __name__ == "__main__":
    sys.exit(main())
