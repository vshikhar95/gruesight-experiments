# Raw recordings dataset

Raw recordings do not go in git. They are planned as a Hugging Face dataset (issue #5).
Nothing is uploaded yet, and an upload needs the owner's approval.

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
- It writes `manifest.jsonl` with a SHA-256 for every file, and exits non-zero if a key,
  an email address, a home path or a forbidden word is left.

Unpack archives first; the script reads plain files.

Before an upload: read the terms listed in issue #5, check that one run per game still
replays from the built folder with the same hashes, and write the dataset card.
