# jj-agents

A four-rung kit for making an LLM agent competent with [Jujutsu (jj)](https://jj-vcs.dev),
built cheapest-first and packaged as an installable agent skill.

```
skills/jj/SKILL.md          rung 1  context: mental model, commands, safety rules
skills/jj/scripts/jj_tools.py   rung 2  typed tool wrappers, bounded action space
skills/jj/scripts/retrieve.py   rung 3  retrieval (pinned docs or live `jj help`)
skills/jj/docs/                pinned jj 0.48 help output
skills/jj/evals/run_evals.py    rung 4  goal-state evals over real throwaway repos
```

If rungs 1-4 get you to "the agent uses jj correctly given context and tools",
you don't need rung 5 (fine-tuning). Measure with rung 4 before spending on 5.

## Install the skill

Uses [Vercel's skills CLI](https://github.com/vercel-labs/skills) (Node.js 22.20+):

```sh
npx skills add /path/to/jj-agents --skill jj -a opencode   # or -a claude-code, -g, ...
```

The CLI discovers `skills/jj/` (the standard `skills/<name>/SKILL.md` layout), copies the
whole skill folder including `scripts/`, `docs/` and `evals/`, and records it in
`skills-lock.json`. For a Git-hosted copy, replace the path with `owner/repo`.

## Use the kit directly

```sh
export PATH="$HOME/.nix-profile/bin:$PATH"   # jj 0.48 installed via Home Manager
cd skills/jj

python3 evals/run_evals.py                   # 10/10 on jj 0.48 expected
python3 scripts/retrieve.py --list          # pinned doc topics
python3 scripts/retrieve.py revsets         # read a pinned doc
python3 scripts/retrieve.py squash --live    # or query the installed jj
python3 scripts/jj_tools.py | head           # OpenAI tool definitions as JSON
```

## Rung 1 - context (SKILL.md)

The skill body covers the mental model (working copy = commit, no index,
auto-rebase, operation log, bookmarks), core commands, revsets, safety rules,
and typical flows. Agents load it when a jj repo or jj question shows up.

## Rung 2 - typed tools (scripts/jj_tools.py)

15 tools with JSON schemas instead of raw shell. Each call is validated
(types, ranges, required args, unknown args rejected) before execution.
Destructive tools (`jj_abandon`, `jj_op_restore`) are refused unless the
executor is constructed with `allow_destructive=True` **and** the call passes
`confirm=true`. A no-op editor is injected so nothing blocks on nano/vim.

```python
from jj_tools import JjExecutor
ex = JjExecutor("/path/to/repo")          # destructive tools disabled
ex.dispatch("jj_log", {"revset": "::@", "limit": 5})
ex.dispatch("jj_describe", {"message": "fix typo", "revset": "@-"})
```

`openai_tool_defs()` returns the same specs in OpenAI function-calling format.

## Rung 3 - retrieval (scripts/retrieve.py + docs/)

Two sources:
- **pinned**: `docs/jj-0.48-*.md` - real help output for revsets, tutorial, config
  and the commands the tools wrap. Works with no jj installed.
- **live**: `--live` runs `jj help <topic>` so answers always match the installed
  version.

Regenerate pinned docs when jj is upgraded:

```sh
cd docs && V=0.48
jj help -k revsets > jj-$V-revsets.md
jj help squash > jj-$V-squash.md   # ...repeat per topic
```

## Rung 4 - evals (evals/run_evals.py)

Each task builds a throwaway repo, runs a trajectory, and asserts on the
**goal state** (revsets, file contents, operation log, remote refs) rather than
exact output text, so assertions survive cosmetic output changes.

| task | layer | what it proves |
|---|---|---|
| rename_middle_of_stack | cli, tools | amend mid-stack, descendants auto-rebase, no divergence |
| undo_bad_cleanup | cli, tools | work survives a bad `abandon`, `jj undo` recovers |
| split_commit | cli, tools | files split into the right commits |
| resolve_conflict | cli | conflicted commit becomes conflict-free |
| publish_bookmark | cli, tools | bookmark + `git push` lands on the remote |
| policy_refuses_destructive | tools | wrapper layer refuses a destructive call |

```sh
python3 evals/run_evals.py --layer tools
python3 evals/run_evals.py --task undo_bad_cleanup
python3 evals/run_evals.py --json          # machine-readable report
```

Exit code is 0 only if every selected task passes - usable in CI.

## License

MIT - see [LICENSE](LICENSE).

## Versioning
The kit is pinned to **jj 0.48**. jj's CLI changes between releases (for example,
`ui.editor` is a list in 0.48; `jj split` takes filesets, not `-m`). When
upgrading jj: regenerate `docs/`, update `PINNED_VERSION` in `scripts/retrieve.py`,
update `SKILL.md`'s version note, and re-run the evals.
