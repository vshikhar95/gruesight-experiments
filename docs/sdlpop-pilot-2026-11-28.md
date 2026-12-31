# SDLPoP pilot (pre-registration, 2026-11-28)

Written and committed **before the first pilot session**. Nothing below changes after that commit; any departure is listed in the pilot report.

**Spec:** docs/run-settings-and-memory-0.md §6.2.
**Kit:** reports/sdlpop-pilot-2026-11-28/ (not published) (`pilot.toml`, arm configs, `make_checkpoints.sh`).

**Pilot data never enter a confirmatory test.** The owner gate stays: after the pilot, report and STOP before any confirmatory session.

## Setup

**Game and binary:**
- SDLPoP `playtrace-adapter` at c729ab3, a clean tree, with no `--allow-dirty`.
- The playtrace binary is built from a clean main HEAD after the connectors merge and the G19/note fixes. `binary_pin` is set from that build.

**Disguise:**
- `lexicons/sdlpop.toml`, copied to the runs dir. It maps Prince → runner, princess → lady, Jaffar → warden, vizier → overseer.
- `forbid` is sdlpop, prince of persia and jaffar.
- Every pilot session is disguised.

**Players:** Haiku (`players/claude`, agent `player`), relay/Bash transport, 40 acts.

**Checkpoints:** the starts of original levels 2, 3, 4 and 5 (seed 0, tick 0), made by `make_checkpoints.sh`. Level 1 is excluded because it is famous, and the start-7 fall because it is too short.

## Arms (`pilot.toml`, 32 sessions, cap $2, stop at 90%)

| arm | sessions | purpose |
|---|---|---|
| ck-L2, ck-L3, ck-L4, ck-L5 | 6 each, preset `play`, recognition on | pick the checkpoint; recognition probe trial |
| mech | 1 chain × 3 `learn` writers at L2 | mechanism: resume, closed-run `--at` notes, reflect cost, note counts |
| lmg | 1 chain × 2 lmgame-reflect writers at L2 | mechanism: recap, one-note writer, `--replaces`, writer cost |
| free | 3 `learn-free` sessions at L2 | does free mid-play writing produce ≥ 2 notes? |

**Plus one tool-set check (not a session):** one scratch reflect turn with `--output-format stream-json --verbose`, resumed on a scratch session rather than a pilot run. Its `system/init` tool list must be exactly Bash with `playtrace:*`, with no Read, Write or Edit and no MCP tools. It costs well under $0.01.

## Rules, frozen now

**1. Checkpoint.**
- Choose **the lowest-numbered level** whose 6 ck sessions include **at least 3 that die within 40 acts** (≥ 1 `death` event after the fork).
- If none qualifies, choose the level with the most dying sessions; ties go to the lower level.
- If no session dies at any level, report that, and propose a mid-level checkpoint as a separate decision.

**2. Route.**
- The progress waypoints for the chosen level are the rooms in the order first entered, taken from the 3 ck sessions at that level that got furthest by rooms entered.
- A waypoint is a room that at least 2 of those 3 entered. Ordering is by median first-entry tick.
- Columns aren't used, because SDLPoP events carry no column.

**3. Session length.** 40 acts, unless the chosen level's median acts per ck session is below 20. In that case, report it, and propose a length as a decision.

**4. Ceilings for the study:**
- `reflect_ceiling_usd` = 3 × the median reflect cost of the mech writers.
- The writer ceiling = 3 × the median writer cost of the lmg writers.
- `session_ceiling_usd` = 3 × the median play cost of the ck sessions, but at least $0.10.

**5. Free arm.** It is funded in the study only if the 3 free sessions write ≥ 2 notes in total.

**6. Mechanism pass criteria.** A failure here is a build bug to fix before the study, not a result.
- Every mech writer has `reflect_ok`. Its reflect cost is the difference between the two cumulative totals, and is greater than 0.
- Notes carry evidence `--at` ticks within range.
- No note was written mid-play.
- `acts` are unchanged by reflect.
- Every lmg writer has `writer_ok`, and the second writer's note replaces the first.
- `leak_hits` = 0 in every session.
- The tool-set check passes.
- A recognition answer is recorded in every ck session.

**7. Leaks.** Any `leak_hits` > 0 is listed. The lexicon is fixed and re-checked before the study; pilot rows with leaks are reported, not dropped.

## What the pilot report contains

- the per-level death table (sessions dying within 40 acts, deaths per act, median acts);
- the chosen checkpoint, by rule 1;
- the route, by rule 2;
- the session length, by rule 3;
- costs per part, and the derived ceilings, by rule 4;
- free-arm note counts;
- the mechanism checklist, by rule 6;
- leaks;
- the recognition answers verbatim, with counts by coding (`recognition_code.py`);
- every note written, verbatim;
- INVALID rows.

The draft **confirmatory pre-registration** (§6.3 with these values filled in) is frozen in a separate doc and committed before any confirmatory session. Then STOP for the owner.
