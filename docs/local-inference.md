# Local inference: keeping lanes on your own machine

> **In the loop:** [Keep it yours](../README.md#keep-it-yours). Keeping the private model calls on your own hardware.

The batch brain talks to a model through one door, `tools/llm.py`. Most lanes go through
it to the `claude` CLI. Eight go to a model running on the same Mac, so the most
personal text in the vault never leaves the machine.

Routing has one source of truth since 2026-11-21: `brainless.toml` at the vault root,
read by `tools/config.py`. `env.sh` exports no lane variable, because two lists drift
and the drift is silent until a prompt is already on its way to the cloud. An
environment variable still overrides the file for a one-off run.

## Why, and why only eight

**Privacy.** A voice note about a doctor's appointment, a photo of a letter, a meeting
report, the question you ask the vault at midnight. Content that is nobody else's
business, going through a model on hardware you own.

**Not everything.** A 12B model answers "is this note a task, a story or an epic" as
well as anything needs to, and reads a printed page off a photo. It does not write a
Turkish weekly synthesis anyone wants to read. The pages the compiler writes are what
search, the briefing and every answer read afterwards, so a weak writer there caps
everything downstream. Long prose stays on Claude.

---

## The server

The `llm` launchd job runs `llama-server` from llama.cpp. It serves an OpenAI-style
API, which is why the provider name is `openai-compatible`.

| Setting | Value |
|---|---|
| Model | Gemma 4 12B, `~/models/gemma-4-12b/gemma-4-12b-it-qat-q4_0.gguf` (`BRAINLESS_LOCAL_MODEL`) |
| Vision | `mmproj-gemma-4-12b-it-qat-q4_0.gguf` beside it (`BRAINLESS_LOCAL_MMPROJ`) |
| Address | `127.0.0.1:8080`, loopback only |
| Alias | `gemma-4-12b` |
| Context | 32768 tokens |
| Slots | one (`-np 1`): calls queue instead of sharing the machine |
| Reasoning | off |

It is a KeepAlive job, so launchd restarts it if it dies. The installer
(`.agents/launchd/install.sh`) skips the job when the model file is missing, and runs it
text-only when the vision projector is missing. The local lanes fail until the model
file exists.

```toml
# brainless.toml
[llm]
base_url = "http://127.0.0.1:8080/v1"
model = "gemma-4-12b"
```

Nothing in a caller names a provider, so swapping the backend is this one file.

---

## The lanes

One global provider was too blunt an instrument, so every call site names its lane and
each lane is routed separately. A lane goes local with its own block:

```toml
[llm.lanes.note-classify]
provider = "openai-compatible"
```

The section is the lane name, and the same three keys work for every lane: `provider`,
`model` and `fallback`. The eight that are local today:

| Lane | Why it is local |
|---|---|
| `note-classify` | One word out of three, after a deterministic first pass. |
| `dreaming-judge` | A short triage answer about two pages, one sentence of JSON. |
| `compile-aliases` | Three to five alternative names per page, JSON out. |
| `compile-local` | The compile work for a source under `cloud_exclude` in `PROFILE.md`. |
| `capture-note` | A voice or text capture filed into the vault; the most personal content there is. |
| `capture-photo` | A photograph of a document, read by the local vision model. |
| `meeting-actions` | Promises and delegated work out of a meeting report, a short JSON list. |
| `ask` | An owner question answered from the vault, read-only and cited. |

All but one are short, structured calls. `compile-local` is the exception: it is the
same long task as `compile`, kept local because its source is excluded from the cloud,
and a weaker page is the accepted price. The other long prose lanes (`compile`,
`nightly`, `closeout`, `reconcile`, `research-*`) stay on `claude-cli`. The local model
was measured on that kind of work and was not good enough, and this page exists to
record that, not to pretend otherwise.

```bash
python3 tools/llm.py --lanes                 # every lane, its provider, its source, LOCAL-ONLY
python3 tools/llm.py --probe note-classify   # one throwaway call, timed
```

`--lanes` prints where each setting came from (`env`, `brainless.toml` or `default`),
and its size class (`short`, `medium`, `long` or `web`), so a lane that is not where you
expected is visible without reading the code. Editing `brainless.toml` needs no restart.
A value in the environment wins over the file for that process, which is useful for a
probe and dangerous in a job.

### `local_only`: the fail-closed list

A provider key tells a lane where to go. It does not stop the lane being sent somewhere
else by a stray environment variable or a typo. `local_only` does:

```toml
[llm]
local_only = [
  "note-classify", "dreaming-judge", "compile-aliases", "compile-local",
  "capture-note", "capture-photo", "meeting-actions", "ask",
]
```

A lane named there may only run on a local provider. If its provider resolves to a
cloud one, `tools/llm.py` refuses the call, logs the reason to `.agents/state/llm_log`,
and returns nothing: no fallback can carry the text out either.
`tools/health_check.py` turns its routing row red when a listed lane stops resolving
locally, which is how the refusal gets noticed before a night of quiet failures. This is
the lane-level half of the privacy boundary. `cloud_exclude` in
`_Agent-Context/PROFILE.md` is the source-level half, and `tools/cloud_gate.py` owns
both rules.

What counts as local: `ollama`, `goose`, and `openai-compatible` when its address is
`localhost`, `127.0.0.1`, `::1` or a `.localhost` name. Point the base URL at a remote
address and the lane stops being local, and `local_only` then refuses it.

---

## Fallback, and why it only goes one way

A lane can name a second provider to try when the first fails:

```toml
[llm.lanes.meeting-brief]
fallback = "openai-compatible"    # this cloud lane would degrade to the local model
```

The rule is one way. A cloud lane may degrade to a local model. A local lane may not
escalate to the cloud: it was pinned there for privacy, and a local timeout is not
consent to send the same text somewhere else. `llm.py` drops such a fallback and logs
it, and a lane in `local_only` never gets one at all.
`BRAINLESS_LLM_ALLOW_CLOUD_FALLBACK=1` overrides this for lanes outside `local_only`,
per machine, and it is deliberately not set.

The live configuration sets **no fallback**, global or per lane. A nightly digest or a
weekly synthesis written by a small model is worse than a missing one, because it reads
fluent and lands in the wiki. Those lanes should fail visibly and turn the health check
red.

So when something is down, the work waits. If the local server is down, a capture keeps
its raw update in the poller's journal and is retried two minutes later, and a meeting
report waits for the next hour. If the cloud login has expired, the cloud lanes return
nothing, the health check goes red and names the reason. Nothing is lost and nothing
leaves.

Local calls are slower, so their timeout is multiplied by
`BRAINLESS_LOCAL_TIMEOUT_FACTOR` (default 3). Every caller tuned its timeout against a
cloud model; this saves changing twenty of them.

---

## Moving a lane

Do not move a lane on a vibe. The rule:

1. Run the lane's real prompt over real samples through both providers.
2. Count agreement, and look at which way the disagreements go. One direction is
   usually more expensive than the other.
3. Fix the prompt before blaming the model.
4. Test the opposite case too, so that the fixed prompt is a classifier and not a
   constant.
5. Add the lane's block to `brainless.toml`, add its name to `local_only`, then watch
   `.agents/state/llm_log` for a week.

How that went the first time, for `note-classify` on 2026-09-19. The real
`adjudicate()` prompt was run over eight real vault notes through both providers:

- **First run: 4 out of 8 agreement**, and every disagreement went the same way. The
  local model answered `epic` where the cloud model answered `story`. That is the
  expensive direction, since an epic triggers a research pass.
- The cause was the prompt, not the model. The rubric said "when you hesitate, answer
  story" but never said how rare an epic is, and a small model reads a list of
  large-looking signal counts as evidence of largeness.
- Adding one sentence, that an epic is about one note in twenty, **fixed all four**.
- That alone proves nothing: a prompt that always answers `story` would also score 4/4.
  So the opposite case was tested with a constructed note describing an unmistakable
  six month programme with four dependent work packages. Both models still called it an
  epic.
- Both models also called a one-line reminder a `story`, not a `task`. They are wrong
  in the same way, which does not matter for this gate: only the epic boundary feeds the
  research trigger.

The sentence now lives in `RUBRIC` in `tools/note_classify.py` for every provider, since
it improved calibration without costing the cloud path anything.

One lane went the other way. `contradiction-screen` ran locally for one night
(2026-11-19): of the five pages it cleared that the cloud judge then read, two held a
real conflict. It is off, and `tools/contradiction_check.py` keeps the audit that caught
it.

`tools/llm_bench.py` measures wall time per lane shape at real prompt sizes, with
synthetic filler so no private text goes into a benchmark. `.agents/state/llm_log` keeps
the last 300 calls with lane, provider, outcome and wall time.
`.agents/state/llm_status` holds the latest outcome, which `health_check.py` reads.

---

## The cheapest win is not a model at all

Before routing a lane anywhere, ask whether it needs a model. The language decision
used to be a prompt; it is now `tools/lang_detect.py`, which is stopwords and a
character class, costs nothing, and cannot leak. `note_classify.py` is the same idea at
a larger scale: deterministic features first, a model only for the genuinely ambiguous
middle.

The meeting action extractor is the third case. Its prompt asked the model not to
repeat a task already in the ledger, which is a string comparison wearing a prompt. It
is now also enforced after the model by `is_duplicate()` in `tools/task_dedup.py`:
diacritics folded, words cut to five characters because Turkish suffixes change every
week, a duplicate dropped at 60% stem overlap. A weaker model can repeat itself without
a duplicate reaching the task list.

Every call that stops existing is faster than any local model, private by construction
and immune to an outage. Look there first.

---

## Other local backends

The same door takes `ollama` (a preset for `http://localhost:11434/v1`), LM Studio or
any other OpenAI-style server through `openai-compatible`, and `goose`, which runs a
GGUF through the Goose CLI. None of them runs here now. The fence and the timeout
factor apply to all of them.

One note if you use Goose. It ships extensions, and the "developer" extension can run
shell commands. Untrusted text flows through these prompts all day, so every call from
`llm.py` passes `--no-profile`, which loads no extensions at all, and never passes a
`--with-*` flag. With no extension there is no tool, and the worst a poisoned note can
do is produce a wrong sentence. Do not add extensions to these calls. For the same
reason `web=True` is not supported on that provider: a web call is routed to
`claude-cli` instead, and the log line says so.

---

## History: what a small CPU-only box could do

Until 2026-11-15 the engine ran on a small always-on Linux laptop, and the first local
lane ran there on a 4B model. The numbers are kept because they are the honest
description of what a CPU-only machine can do, and they are why the long prose lanes
were never moved. Measured on 2026-09-19:

| | |
|---|---|
| CPU | Intel i7-1065G7, 4 cores / 8 threads |
| RAM | 15 GB |
| GPU | integrated, not usable for inference |
| Also running | whisper.cpp `large-v3-turbo` for every voice note |

With `tools/llm_bench.py`, same prompts both sides, `Qwen3-0.6B` Q4_K_M locally against
the cloud model through the Claude CLI:

| Case | Prompt | claude-cli | local 0.6B |
|---|---|---|---|
| `classify` (one word out of three) | 1.5k chars | 7.8s | 26.5s |
| `extract` (JSON action items) | 9k chars | 16.2s | 158s |
| `summarise` (five bullets) | 12k chars | 11.7s | 257s |

The 4B model, `Qwen3-4B-Instruct-2507` Q4_K_M, took 67s on the synthetic 1.5k classify
prompt. On **real** notes, where the prompt is about 7.5k characters, it took **227s on
average against 5s** for the cloud model. Measure with real prompt sizes: the synthetic
number was off by a factor of three.

Two more numbers worth knowing. A trivial "reply OK" cost 22s, so roughly twenty seconds
of every call was model load and fixed overhead. And the same probe run while a second
local call was in flight took 109s: four cores do not divide, they collapse. That is why
the server on the Mac still has one slot.

## History: the night window experiment

**Closed 2026-10-02 by its own kill rule.** Until 2026-11-15 the engine had a
six-persona dialectic: six critic prompts argued a topic in two rounds. The experiment
asked whether the 4B local model could write the persona replies in the idle hours of
the night, graded by the same cloud judge that graded the day rounds.

A reply was usable when it argued the thesis, stayed in its persona's method, was
coherent in the thesis's language, invented no vault file and ended with its vote. A
night was usable when at least two thirds of its twelve replies passed. The rule,
decided before the first night: after five nights, fewer than three usable nights closes
the experiment, and no larger model is seeded for it.

| Night | Replies passed | Wall time |
|---|---|---|
| 2026-09-22 | 0/12 | 91 min |
| 2026-09-23 | 5/12 | 83 min |
| 2026-09-24 | 0/12 | 111 min |
| 2026-09-25 | 0/12 | 93 min |
| 2026-09-26 | 6/12 | 91 min |
| 2026-09-27 | 0/12 | 104 min |
| 2026-09-28 | 2/12 | 110 min |
| 2026-09-29 | 2/12 | 99 min |
| 2026-09-30 | 3/12 | 106 min |
| 2026-10-01 | 3/12 | 87 min |
| 2026-10-02 | 1/12 | 115 min |

- **Usable nights: 0/11.** The bar was 8/12 replies; the best night reached 6/12.
  Overall 22 of 132 replies passed (17%). The rule had already failed on the fifth
  night; the six extra nights did not change the answer.
- **Reliability was never the problem.** Every night returned 12/12 replies in format.
  The model answers on time; it fails on content.
- **Wall time: 99 min on average (83 to 115),** against the one hour budgeted.
- **How the replies fail.** The six personas collapse into one voice. They pick the
  same objection, cite the same single vault file and vote the same way. A 4B model can
  produce a persona's format but not hold its method.

The night timer was removed then. The dialectic itself, its personas and
`tools/dialectic.py` were retired with the move to one Mac on 2026-11-15.
