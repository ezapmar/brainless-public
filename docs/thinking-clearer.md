# How it makes you think clearer

> **In the loop:** think deeper and clearer, the second line of [the loop](../README.md#the-loop). What the forms and the order of operations do to your thinking.

Most of what brainless does to your thinking is done by forms and by order of
operations, not by the model. The model reads and argues. The forms decide what you have
to write down before you are allowed to move on, and the order decides what you see
first. This page lists those mechanisms, the failure each one is aimed at, and the file
or command where it lives, so you can check the claim against the code.

## Before deciding

**Criteria before options.** `_Templates/Decision.md` has a "Decision Criteria" section
with the instruction to fill it before looking at options. Once you have a favourite,
criteria get written to fit it. Setting them first makes the favourite pass or fail a
test it did not write.

**The reversibility gate.** `/decide` opens by asking what undoing the decision would
cost. A two-way door (a pricing test, a hire on probation, a tool trial) gets a
three-line note and the advice to decide today. Only a one-way door (a lease, an exit
structure, a school) gets the full framework. Deliberating reversible calls as if they
were irreversible is the most common way to waste a week.

**Kill the binary.** The template has an Option C slot labelled "force a third path".
Two options is usually one option and its absence.

**Beliefs quoted, never paraphrased.** `/decide` pulls the beliefs that bear on the
question and quotes them exactly, for and against each option. A belief that only
exists as a paraphrase in your head bends to fit the case at hand. A quote does not.

## While deciding

**Name the bias in advance.** The frontmatter field `default_risk` takes one of `ego`,
`emotion`, `social`, `inertia` or `none`. You state which one most threatens this
call before you make it, when you can still see it.

**A base rate before a confidence.** `/decide` refuses a confidence
figure that did not start from a reference class ("new companies with no trading history
applying for a lease") and its rough base rate, then adjust for the specifics and say
why. The command's own words: a confidence that did not start from a base rate is a mood.

**One dated action.** A decision note must end with one sentence in the form "On
<date>, I will <action>". If that sentence cannot be written, the decision is not made
and the note says what is missing. Deleting the sentence later is itself information.

## Testing it

**A hypothesis that can lose.** `/research` and the Sunday job
`tools/weekly_research.py` fix one lens, then write three hypotheses in a table, each
with the observation that would refute it. A hypothesis nobody could refute does not go
in the table, and the report ends by marking each one supported, refuted or undecided.

**Every finding labelled.** A research line carries its source, a date and one of
`verified`, `claim` or `unknown`. Unlabelled lines are deleted before the synthesis and
`unknown` lines never count as support. An interested party saying something and a
dataset showing it are not the same weight, and the label keeps them apart.

**A repeat is a signal.** A topic researched within the last eight weeks is not
researched again. The tool reports the recurrence, links the earlier report, and says
that a topic which keeps returning without closing is waiting for a decision, not for
more evidence.

**A nightly contradiction check.** After each compile,
`tools/contradiction_check.py` reads every new or changed summary against its nearest
pages and asks one question: does this contradict any of them, or show one of their
claims out of date? Findings go to `_Agent-Context/CONTRADICTIONS.md`. An empty list is
the normal answer, and different emphasis is not a contradiction.

**A quit rule with a date.** A project's `notes.md` can carry a "Kill Criteria" section:
a date, a condition and a consequence, written while the project is still going well.
`tools/kill_criteria.py` turns a passed date with an open box into a red line every
hour. On Sunday `tools/kill_review.py` sends the overdue ones as one numbered message,
and one reply settles them: close, archive, hold, or move the date. The decision to
stop is made in advance because in the moment it never is.

## Living with it

**What would change my mind, written first.** `_Templates/Belief.md` has that section,
with the instruction to steel-man the opposite. Written before the evidence arrives,
it stops the goalposts moving when the evidence does. Each belief carries a
`last_challenged` date, and the morning note (`tools/think_surface.py`) puts the one
left longest, past 90 days, in front of you as the provocation of the day.

**Grade the decision, not the result.** `tools/calibrate.py` lists the decisions whose
review date has passed, the ones decided without a prediction and the ones with no
review date. It only reads. The Today queue then asks for one outcome at a time, and
your answer, once you apply it, is written next to the prediction and the confidence in
the decision note and in `Thinking/Calibration.md`. Over time that file shows whether
your 70 per cent is a 70 per cent. A good outcome from a bad process is luck, and the
scoreboard is how you tell.

**An ask small enough to happen.** The Today queue offers at most three items a day: one
decision, one commitment, one piece of evidence, each linked to its source. After two
deferrals it stops asking "did you do it" and asks for the blocker or a smaller next
step. Calibration systems fail by asking for too much; this one asks for one line.

**Weight by maturity.** Every note carries `seed`, `growing` or `evergreen`. Commands
are told to treat seeds as unreliable, growing as good for suggestions, evergreen as
ground truth. A fresh thought and a tested one do not get the same vote.

**Argue from the record.** Every command that produces an analysis files it into
`.wiki/digests/queries/`, and `/trace` audits one project end to end: its sources, the
pages compiled from them, the open promises, the contradictions and the drafts. Memory
rewrites the past to agree with the present; the record does not. Tomorrow's argument
starts from what was actually said.

**Propose, never pick.** `/decide` ends with the instruction not to choose for the
owner, `/research` proposes a seed and never files it, and no outcome is recorded that
the owner did not state. The tools load the frame. The decision stays yours, which is
the only way the grade can mean anything.

The commands themselves are listed in
[the command contracts](../.wiki/_commands/README.md).
