# SDLPoP memory study kit (confirmatory) - frozen, NOT run

Pre-registration: docs/sdlpop-memory-study-prereg.md, **FROZEN at commit 0802520** (owner approved 2026-11-28 21:01 IST). Unchanged since.
Manifest sha256 (final, with the prereg hash comment): 5d5400068d91c0a51af4814bb9597ef1c9612edc464e2957bfe9cb90cc0eae24. Binary pin a876f28da67dfb9c (main 89f4626).
Run from /Users/owner/dev/personal/playtrace, never from inside the sdlpop repo (branch playtrace-adapter at 1af7e2c, clean).

Run step: 24 writer sessions (6 chains x 2 writers, for each of reflect and lmgame), then 96 readers (72 main at checkpoint L2, 24 transfer at L2-room4), recognition on for all. Estimate about $2.2 (about $4.4 with sessions doubled); stop at $8.

1. Preconditions: `cargo build --release` at main gives sha256[:16] a876f28da67dfb9c (`shasum -a 256 target/release/playtrace | cut -c1-16`); `sdlpop/runs/lexicon-sdlpop.toml` is byte-identical to lexicons/sdlpop.toml (sha256 693eb76c6127bf0d47755338148adaf1d502526445f9838ae51c2899f8cd37f4).
2. `python3 -I scripts/stage_c/study.py plan reports/sdlpop-memory-1/study.toml && python3 -I reports/sdlpop-memory-1/check_plan.py` (must print `plan check: ok`).
3. `bash scripts/stage_c/relay.sh --study reports/sdlpop-memory-1/study.toml` (ACTS=40 default; no RELAY_PILOT needed, the ceilings are numbers). Re-running resumes; an edited manifest is refused after the first session. Exit 3 = wrong model, 4 = a cost ceiling (the row is written first, then the run aborts), 5 = binary changed.
4. Ledger: sdlpop/runs/studies/sdlpop-memory-1/ledger.jsonl. Analysis: `scripts/stage_c/study_analyze.py` (sha256 6e5797e65bfa6f4a7a7e684097670fcb893b3093b7ea16c3f016cba96ee6b8bb); the main arms are none, reflect, lmgame. The transfer arms none-t, reflect-t, lmgame-t are descriptive.

## Transfer checkpoint L2-room4 (checkpoints.txt)
Made like make_checkpoints.sh, from a deterministic source: pilot run `.../runs/20261128T135515Z-s0-sdlpop-pilot-2026-11-28-ck-L2-013` (a fork of the L2 checkpoint; first room-4 entry at tick 44, the end of an input step; pilot run 028 also entered at tick 44 but mid-step, so not forkable there).
- `playtrace fork <that run> --at 44 --game sdlpop` printed `run .../20261128T135515Z-s0-sdlpop-pilot-2026-11-28-ck-L2-013-fork44`.
- `playtrace act <that run> --game sdlpop quit` printed `closed`.
- `playtrace replay` of it: `ok: replayed 44 ticks, verified 4 hashes and every tick's events` (re-checked at kit freeze). Events: level_start and room_enter room 5 at tick 0, room_enter room 4 at tick 44. Header lexicon sha 0968c8498f46..., same as L2. `leak-check`: clean.
- The header still names the pilot's notebook path and config file; the relay overrides both with `--config` and `--notebook` on every fork, as in the pilot.

## Plan check (check_plan.py output)
    main readers  1-18: {'lmgame': 5, 'none': 7, 'reflect': 6}
    main readers 19-36: {'lmgame': 5, 'none': 7, 'reflect': 6}
    main readers 37-54: {'lmgame': 5, 'none': 3, 'reflect': 10}
    main readers 55-72: {'lmgame': 9, 'none': 7, 'reflect': 2}
    readers per arm: {'lmgame': 24, 'lmgame-t': 8, 'none': 24, 'none-t': 8, 'reflect': 24, 'reflect-t': 8}
    reflect readers per chain: {1: 4, 2: 4, 3: 4, 4: 4, 5: 4, 6: 4} | transfer: {1: 2, 2: 2, 3: 1, 4: 1, 5: 1, 6: 1}
    lmgame readers per chain: {1: 4, 2: 4, 3: 4, 4: 4, 5: 4, 6: 4} | transfer: {1: 2, 2: 2, 3: 1, 4: 1, 5: 1, 6: 1}
    plan check: ok

Asserted by the script: 120 rows (24 writers first, then 96 readers); each chain arm has 6 chains x 2 writers; each main arm has 24 readers, 4 per chain; each transfer arm 8 readers over chains 1-6 (2,2,1,1,1,1), reading the same notebook files as its main arm; none arms read an empty notebook; recognition on for every reader; one manifest sha in every row. The interleave is a seeded shuffle, not blocked, so arms are balanced only in total (see prereg section 4).
