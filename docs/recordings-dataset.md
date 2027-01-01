# Raw recordings dataset

Raw recordings do not go in git. They are in the Hugging Face dataset `gruesight/recordings` (issue #5).
It was uploaded as private on 2027-01-01. Making it public needs the owner's approval and a licence.

`scripts/build_recordings_dataset.py` builds the folder to upload from recordings on local disk:

```bash
python3 scripts/build_recordings_dataset.py --out OUT \
    --set slaytheweb=RUNS --set brogue-dungeons=RUNS --forbid "a private name"
```

- Only files on the script's allow list are copied. Whole Claude Code requests, databases,
  local player settings, daemon logs and pictures are left out.
- From Claude Code output only the conversation and the result are kept, without signatures.
- Local user folders in paths are replaced. Sources are never changed.
- Files that hold inputs and state hashes are copied byte for byte.
- People's own games are left out unless `--owner-games` is given.
- `--exclude REGEX` leaves out files by their path in the dataset.
- It writes `manifest.jsonl` with a SHA-256 for every file, and exits non-zero if a key,
  an email address, a home path or a forbidden word is left.

Unpack archives first; the script reads plain files.

## Runs left out

Runs on NVIDIA's free API (every Nemotron run) are left out. Section 4.2 of the
[NVIDIA API Trial Terms of Service](https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf)
says that, outside the trial use in section 1.2, you may not "distribute or make available to others
any portion of the API Service or Generated Content".

One 12-line decision test from Ant Digital's model (`decide-antdigital...jsonl`) is also left out,
because its provider's terms have not been read. For the current recordings:

```bash
--exclude nemotron --exclude 'decision-model/2026-12-30/(98-walks|decide-pilot|practice-walks)' \
--exclude decide-antdigital
```

## Replaying a run from the dataset

A run replays only with the adapter it was recorded with. These runs were recorded before
`playtrace` was renamed to [Gruesight](https://github.com/vshikhar95/gruesight), so check out the
commit below in that repository, build it (the command there is still `playtrace`) and fetch the
game with that build. A renamed build, or one at the `pre-rename` tag, fetches a different game
commit and refuses these runs. From a copy of the run folder:

| Runs | `gruesight` commit | Fetched game commit |
|---|---|---|
| Slay the Web | `c3459b9` | `cab4f993` |
| Brogue dungeons | `9b9c80f` | `a9adac61` |

On 2027-01-01 all 99 run folders built by the script replayed with matching hashes and events
on Linux (58 Brogue, 41 Slay the Web, the Nemotron runs among them).

Before it goes public: pick a licence and finish the dataset card.
