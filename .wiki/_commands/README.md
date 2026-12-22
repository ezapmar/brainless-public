# Commands: the intelligence layer

This folder is the **canonical contract** for every slash command an agent can run
against the vault. The Claude Code wrappers in `.claude/commands/` point back here, so
editing a file in `.wiki/_commands/` changes what the command does everywhere it is
called.

## What lives where

```
.wiki/_commands/        canonical prompts (source of truth)
  README.md             this file
  _shared-rules.md      guardrails every command must follow
  context.md
  trace.md
  decide.md
  weekly.md
  research.md
  ingest.md
  lint.md
  reply.md

.claude/commands/       Claude Code wrappers, one per command
```

**Golden rule:** edit `.wiki/_commands/<name>.md` to change what a command does. A
wrapper only tells the agent to load the canonical file and the shared rules, and to
file the result afterwards.

## How to use a command

From the vault root, launch Claude Code and type:

```
/context
/trace "Customer Portal"
/decide "Should I rent or buy a home?"
/weekly
/research
/ingest Library/Books/some-book.md
/lint
/reply Inbox/thread.md
```

## The 8 commands

| Command | What it does | Reads from |
|---|---|---|
| `/context` | Snapshot of the current state: projects, priorities, drift between `CONTEXT.md` and what the last week actually shows | `_Agent-Context/`, `.wiki/digests/` (last 7), today's briefing |
| `/trace <project>` | Audit of one active project end to end: sources, compiled pages, open promises, contradictions, drafts and the rules that govern it | the project's `notes.md`, `.wiki/`, `_Agent-Context/` |
| `/decide <question>` | Fills in the decision framework: reversibility gate, quoted beliefs for and against, a prediction that starts from a base rate, one dated action. It does not pick | `Thinking/Beliefs/`, `Thinking/Decisions/`, `_Templates/Decision.md` |
| `/weekly [days]` | Three themes, one blind spot, promotion candidates and a proposed diff for `CONTEXT.md` | `.wiki/digests/`, `Daily Briefings/`, git log |
| `/research [question]` | Research on the week's epic or a given question: one lens, three refutable hypotheses, at most five labelled sources, a falsification pass | epic-tagged notes, `.wiki/digests/`, `_Agent-Context/SOURCES.json` |
| `/ingest <path>` | Compiles one source into `.wiki/` now (at most 15 pages), links it, checks for conflicts and reports a three-sentence diff | the target file, `.wiki/INDEX.md`, `tools/compile_resources.py --file` |
| `/lint` | Wiki integrity checks: orphans, broken links, stale summaries, frontmatter. Summarises the three most actionable issues | `tools/lint_wiki.py`, `.wiki/_lint-report.md` |
| `/reply <thread>` | Turns a saved thread plus rough notes into a draft reply in the owner's voice, with every fact and commitment checked first | the thread, `_Agent-Context/LEARNINGS.md`, the vault pages the thread touches |

## What a command may write

- Every command that produces an analysis files it into `.wiki/digests/queries/` with
  `python3 tools/file_query.py <command> "<title>"`. That loopback is how tomorrow's
  query can build on today's.
- `/ingest` and `/lint --fix` write inside `.wiki/`, the compiled layer.
- No command writes to a human home (`Work/`, `Personal/`, `Library/`, `Thinking/`,
  `Inbox/`) without an explicit yes. A seed, a decision note or a `CONTEXT.md` change is
  printed as a paste-ready block and the owner moves it or discards it.

Grading a decision is not a slash command. `tools/calibrate.py` lists what is due, and
the Today queue (`tools/today_queue.py`) asks for one outcome at a time and writes it
only when the owner applies the answer.

## First-use order

1. **`/context`** confirms the agent sees the current state and flags drift between
   `CONTEXT.md` and the recent days. It writes nothing, so it is the safest smoke test.
2. **`/lint`** shows what the compiled layer is missing.
3. **`/weekly`** surfaces what the week was actually about and proposes the
   `CONTEXT.md` update.

The rest (`/trace`, `/decide`, `/research`, `/ingest`, `/reply`) are on demand: use
them when the specific question comes up.

## Customising a command

Most canonical files follow the same shape:

```markdown
---
name: <command-name>
description: <one line>
argument-hint: <what the arguments look like, or "(none)">
---

## Inputs
<what the user provides>

## Reads
<which files and folders the agent must load>

## Behavior
<step-by-step instruction to the agent>

## Output format
<exact shape of the reply>

## Guardrails
Follow `.wiki/_commands/_shared-rules.md`.
```

To change a command:

1. Edit the canonical file in `.wiki/_commands/`.
2. Nothing else needs to change; the wrapper re-reads it on each call.
3. The change goes into git with the rest of the vault, so you can see how your own
   agent contracts evolved.

To add one, write `.wiki/_commands/<name>.md`, then copy a wrapper in
`.claude/commands/` and change the name. Another agent CLI needs only its own wrapper
that loads the same canonical file.

## Troubleshooting

- **The command does not autocomplete.** Restart Claude Code and confirm the wrapper
  exists in `.claude/commands/`.
- **The agent ignores vault files.** Check that it runs from the vault root, the
  directory that holds `_Agent-Context/`.
- **The output cites notes that do not exist.** The canonical file needs stricter
  "cite only files you actually read" wording in its Behavior section.
- **The agent wants to write to a human home.** Make sure `_shared-rules.md` is being
  loaded, and restate the no-write rule at the bottom of the specific command.
