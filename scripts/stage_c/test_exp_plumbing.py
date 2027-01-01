"""The twin of a real manifest (exp_plumbing.twin_manifest): derived by code, same plan shape, the mock game's paths. The run itself is test_relay.sh cases 8 and 11."""
import json, tomllib
from pathlib import Path

import pytest

import exp_plumbing, exp_rehearsal, experiment
from conftest import CK_ID

REAL = '''name = "real1"
game = "../game"
binary_pin = "0123456789abcdef"
cap_usd = 9
stop_at = 0.5
seed_order = 5
step_budget = 30
order = "balanced"
exclude = ["leak", "ended_early"]
turn_cap = 70
step_deadline_secs = 90
exploratory = false
prereg = "prereg.md"
[guards]
session_ceiling_usd = 1.5
model = "haiku"
reflect_ceiling_usd = "3x pilot median"
[[checkpoint]]
id = "A"
run = "../game/runs/ck"
tick = 900
[[checkpoint]]
id = "B"
run = "../game/runs/ck"
tick = 1200
[[arm]]
id = "rd"
config = "arms/read.toml"
readers = 4
checkpoint = "B"
budget_shown = "start"
[[arm]]
id = "ref"
config = "arms/learn.toml"
readers = 3
chains = 2
writers_per_chain = 2
writer_config = "arms/learn.toml"
note_method = "reflection"
note_limit = 300
rebuild_secs = 1200
[[arm]]
id = "xfer"
config = "arms/read.toml"
readers = 2
notebooks_from = "ref"
step_budget = 12
'''


@pytest.fixture
def real(tmp_path):
    (tmp_path / "game" / "runs" / "ck").mkdir(parents=True)
    (tmp_path / "game" / "runs" / "ck" / "run.id").write_text(CK_ID + "\n")
    (tmp_path / "game" / "gruesight.toml").write_text('adapter = ["x"]\n')
    arms = tmp_path / "st" / "arms"
    arms.mkdir(parents=True)
    arms.joinpath("read.toml").write_text('preset = "read"\n')
    arms.joinpath("learn.toml").write_text('preset = "learn"\nstrict = true\nfacts = ["experience", "told"]\n[memory]\nwrite = "reflect-self"\n[lexicon]\nfile = "x.toml"\n[limits]\nturns = 3\n')
    (tmp_path / "st" / "prereg.md").write_text("x")
    m = tmp_path / "st" / "real.toml"
    m.write_text(REAL)
    return experiment.load(m)


def twin_of(real, tmp_path):
    """Write the twin where the run puts it (<repo>/stp, its game two directories up) and load it."""
    (tmp_path / "repo" / "stp" / "arms").mkdir(parents=True)
    t = tmp_path / "repo" / "stp" / "plumbing.toml"
    t.write_text(exp_plumbing.twin_manifest(real, {"A": tmp_path / "game" / "runs" / "ck", "B": tmp_path / "game" / "runs" / "ck"}))
    for rel, text in exp_plumbing.twin_arm_configs(real).items():
        (t.parent / rel).write_text(text)
    (t.parent / "prereg.md").write_text(exp_plumbing.TWIN_PREREG)
    (tmp_path / "repo" / "game").symlink_to(tmp_path / "game")   # the twin's `../../game`
    return experiment.load(t)


def test_the_twin_has_the_real_manifests_plan_shape_and_plan(real, tmp_path):
    twin = twin_of(real, tmp_path)
    assert exp_rehearsal.plan_shape(twin) == exp_rehearsal.plan_shape(real)
    key = lambda r: (r["idx"], r["arm"], r["role"], r["chain"], r["seq"], r["checkpoint"], r["nb"], r["nb_src"], r["step_budget"], r.get("turn_cap"), r.get("budget_shown"), r.get("note_limit"), r.get("rebuild_secs"))
    assert [key(r) for r in twin.plan_rows()] == [key(r) for r in real.plan_rows()], "same arms, chains, writers, readers, order, settings and notebooks"
    assert len(twin.plan_rows()) == 4 + 4 + 3 + 2 and twin.m["plumbing"] is True and "exploratory" not in twin.m and "rehearsal" not in twin.m


def test_what_the_twin_keeps_and_what_it_replaces(real, tmp_path):
    t = tomllib.loads(exp_plumbing.twin_manifest(real, {"A": "/g/a", "B": "/g/b"}))
    assert (t["name"], t["game"], t["binary_pin"], t["seed_order"], t["order"], t["exclude"], t["step_budget"], t["turn_cap"], t["step_deadline_secs"]) == (
        "real1-plumbing", "../../game", "0123456789abcdef", 5, "balanced", ["leak", "ended_early"], 30, 70, 90)
    assert "stop_at" not in t and t["cap_usd"] == round(1 + 0.1 * 13, 2) and t["prereg"] == "prereg.md"
    assert [(c["id"], c["run"], c["tick"]) for c in t["checkpoint"]] == [("A", "/g/a", 20), ("B", "/g/b", 20)], "every checkpoint a mock-game run at the mock tick"
    assert t["guards"] == {"session_ceiling_usd": 0.2, "model": "haiku", "reflect_ceiling_usd": 0.10}, "the unresolved ceiling is the declaration's own"
    rd, ref, xf = t["arm"]
    assert rd == {"id": "rd", "config": "arms/rd.toml", "readers": 4, "checkpoint": "B", "budget_shown": "start"}
    assert ref == {"id": "ref", "config": "arms/ref.toml", "readers": 3, "checkpoint": "A", "chains": 2, "writers_per_chain": 2, "writer_config": "arms/ref-writer.toml", "note_method": "reflection",
                   "note_limit": 300, "rebuild_secs": 1200}
    assert xf == {"id": "xfer", "config": "arms/xfer.toml", "readers": 2, "checkpoint": "A", "notebooks_from": "ref", "step_budget": 12}


def test_a_twin_gets_a_goal_and_a_loss_the_mock_game_knows(real):
    m = Path(real.manifest_path)
    m.write_text(m.read_text().replace("seed_order = 5\n", 'seed_order = 5\ngoal = "creature_seen"\ngoal_text = "Find one"\n', 1).replace('id = "ref"\n', 'id = "ref"\nlose = "death"\n', 1))
    t = tomllib.loads(exp_plumbing.twin_manifest(experiment.load(m), {"A": "/a", "B": "/b"}))
    assert (t["goal"], t["goal_text"], t["arm"][1]["lose"]) == ("coin[at=-1]", "Find one", "coin[at=-2]") and "lose" not in t


def test_a_twin_config_keeps_the_settings_that_do_not_need_the_game(real):
    c = exp_plumbing.twin_arm_configs(real)
    assert sorted(c) == ["arms/rd.toml", "arms/ref-writer.toml", "arms/ref.toml", "arms/xfer.toml"]
    assert tomllib.loads(c["arms/ref.toml"]) == {"preset": "learn", "strict": True, "memory": {"write": "reflect-self"}}, "no facts, lexicon or limits"
    assert tomllib.loads(c["arms/rd.toml"]) == {"preset": "read"}


def test_a_declared_file_anywhere_in_the_repository_is_copied_into_the_twins_repository(tmp_path, monkeypatch):
    import note_method
    src, dst = tmp_path / "src", tmp_path / "dst"
    (src / "note-methods").mkdir(parents=True)
    (src / "extra").mkdir()
    dst.mkdir()
    (src / "extra" / "p.txt").write_text("prompt")
    (src / "note-methods" / "m.toml").write_text('id = "m"\nmodel = "haiku"\nceiling_usd = 0.1\nfiles = ["extra/p.txt"]\n')
    monkeypatch.setattr(note_method, "REPO_ROOT", src)
    exp_plumbing._copy_repo(src, dst, type("E", (), {"m": {"guards": {"model": "haiku"}, "arm": [{"id": "a", "note_method": "m"}]}}))
    assert (dst / "extra" / "p.txt").read_text() == "prompt" and (dst / "note-methods" / "m.toml").is_file()


def test_a_twin_checkpoint_has_the_real_checkpoints_mode_and_facts(tmp_path):
    def run_with(header):
        d = tmp_path / ("r%d" % len(list(tmp_path.iterdir())))
        d.mkdir()
        (d / "trace.jsonl").write_text(json.dumps(header) + "\n{}\n")
        return d
    assert exp_plumbing.checkpoint_flags(run_with({"type": "header", "mode": "blind"})) == ["--mode", "blind"]
    assert exp_plumbing.checkpoint_flags(run_with({"mode": "assisted", "facts": ["experience", "told"], "strict": True})) == ["--mode", "assisted", "--facts", "experience,told", "--strict"]
    assert exp_plumbing.checkpoint_flags(tmp_path / "missing") == [] and exp_plumbing.checkpoint_flags(run_with("x")) == []


def test_a_numeric_reflect_ceiling_and_writer_guards_are_kept(real, tmp_path):
    m = Path(real.manifest_path)
    m.write_text(REAL.replace('"3x pilot median"', "0.10\nwriter_model = \"haiku\"\nwriter_ceiling_usd = 0.10"))
    t = tomllib.loads(exp_plumbing.twin_manifest(experiment.load(m), {"A": "/a", "B": "/b"}))
    assert t["guards"] == {"session_ceiling_usd": 0.2, "model": "haiku", "writer_model": "haiku", "writer_ceiling_usd": 0.1, "reflect_ceiling_usd": 0.1}
    assert exp_plumbing.stub_costs(experiment.load(m)) == (0.03, 0.02)


@pytest.mark.parametrize("edit,word", [('exploratory = false', "exploratory = true"), ('exploratory = false', "plumbing = true")])
def test_a_plumbing_or_exploratory_manifest_has_no_twin(real, edit, word):
    m = Path(real.manifest_path)
    m.write_text(REAL.replace(edit, word))
    with pytest.raises(exp_plumbing.PlumbingError, match="exploratory|plumbing"):
        exp_plumbing.twin_manifest(experiment.load(m), {"A": "/a", "B": "/b"})
