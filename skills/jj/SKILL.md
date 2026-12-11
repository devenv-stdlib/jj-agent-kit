---
name: jj
description: Use Jujutsu (jj), the Git-compatible VCS with a working copy that is itself a commit, no staging area, automatic descendant rebasing, an undoable operation log, and bookmarks instead of branches. Use when a repo is jj-managed (`.jj` directory or colocated `.jj` + `.git`), when asked to work with jj, or when history rewriting, undo, or conflict handling in jj comes up.
---

# Working with Jujutsu (jj)

> Verified against jj 0.48 (Dec 2026). jj evolves fast: check `jj --version` and
> `jj help <cmd>` when a flag is not what you expect.

## When to use this skill

- The repository has a `.jj` directory (possibly alongside `.git`).
- The user asks for jj commands, jj workflows, or jj-specific concepts.
- You need safe history rewriting, undo, or conflict handling in a jj repo.

If the repo is plain Git, prefer Git. Do not initialize jj in a repo without being asked.

## Mental model

- The working copy **is a commit** (change `@`). There is **no staging area** and no `git add`.
- Every `jj` command snapshots your working copy first. Nothing is ever "uncommitted work to lose".
- History is rewritable: editing an ancestor **auto-rebases its descendants**.
- Every operation is recorded in the **operation log** and is undoable with `jj undo`.
- Conflicts are stored **inside commits** and can be resolved later; they do not block you.
- Named refs are **bookmarks**; they do NOT auto-advance like Git branches.

## Core commands

| Goal | Command |
|---|---|
| Status / current diff | `jj status`, `jj diff` |
| Log of history | `jj log`, `jj log -r 'all()'`, `jj log -T builtin_log_compact` |
| Start a new commit | `jj new` (child of `@`), `jj new <revset>` |
| Create a new empty change | `jj new -m "message"` |
| Edit message of current | `jj describe -m "message"` |
| Edit an older commit | `jj edit <revset>` then edit files |
| Move changes into parent | `jj squash` (also `jj squash -f <revset> -t <dest>`) |
| Split current commit | `jj split` (interactive) or `jj split <file>...` |
| Abandon a commit | `jj abandon <revset>` (children rebase onto parent) |
| Rebase a commit | `jj rebase -s <revset> -d <dest>` |
| Undo last operation | `jj undo` |
| Inspect operations | `jj op log`, `jj op restore <op-id>` |
| Bookmark create/move | `jj bookmark create <name> -r <revset>`, `jj bookmark set <name> -r <revset>` |
| Push to Git remote | `jj git push --bookmark <name>` |
| Fetch from remote | `jj git fetch` |
| Resolve conflicts | edit the files marked `<<<<<<<`, then `jj status`; or `jj resolve` |
| List conflicted commits | `jj log -r 'conflicts()'` |

## Revsets (commit query language)

- `@` = working-copy commit, `@-` = its parent, `@--` = grandparent
- `::x` = ancestors of x, `x::` = descendants, `a::b` = path between
- `trunk()` = mainline, `bookmarks()` = all bookmarks, `heads(::@)` = stack head
- Combine with `|` (or), `&` (and), `~` (difference), e.g. `@ | @-`
- Use `jj log -r '<revset>'` to preview ANY revset before mutating.

## Safety rules

1. Prefer `jj undo` over cleaning up manually. If unsure, `jj op log` first.
2. Never run `jj abandon` or `jj op restore` on a revset you have not previewed with `jj log -r`.
3. In colocated repos (`.git` + jj), stick to ONE tool per operation; don't interleave git and jj.
4. To publish work, create/move a bookmark and `jj git push --bookmark <name>`; anonymous heads are not pushed.

## Typical flows

```sh
# fix the message of the middle commit in a stack
jj log -r '::@'          # find the target
jj describe -r <rev> -m "new message"

# squash working changes into the parent
jj squash

# split a commit into two
jj split <files-for-first-commit>

# recover from a bad operation
jj undo                 # last op
jj op restore <op-id>   # specific point in time

# publish
jj bookmark set my-feature -r @-
jj git push --bookmark my-feature
```

## Bundled resources

This skill ships with tooling from the jj-agents kit, in sibling folders of this file:

- `scripts/jj_tools.py` - typed jj tool wrappers with JSON schemas, argument validation,
  and a destructive-action policy gate (`allow_destructive=False` by default). Also exports
  `openai_tool_defs()`. Run it to print tool definitions.
- `scripts/retrieve.py` - retrieval for jj help. `python3 scripts/retrieve.py revsets` reads
  pinned docs from `docs/`; `--live` queries the installed jj; `--list` shows topics.
- `evals/run_evals.py` - goal-state eval suite over throwaway repos. Run it after changing a
  jj workflow: `python3 evals/run_evals.py` (needs jj on PATH).

If the bundled files are not available in the installed skill, fetch them from the kit repo.
