#!/usr/bin/env python3
"""Generate a self-contained visual HTML comparison report for an experiment in `experiments.db`.

Usage:
  study_report.py <experiment-dir> --out <dir>
  study_report.py --workspace <ws> --experiment <game>/<name> --out <dir>

Reads `experiments.db` read-only, verifies any `records.jsonl` seal if present, computes per-arm
and per-model aggregates (completion rate, goal rate, median/mean steps, ticks, deaths, cost,
end-reason breakdown), and writes `<out>/index.html` with inline SVG comparison charts and a
filterable per-run ledger table.
"""
import argparse, hashlib, html, json, os, statistics, sys
from collections import Counter, defaultdict
from pathlib import Path

STAGE = Path(__file__).resolve().parent / "stage_c"
sys.path.insert(0, str(STAGE))
import exp_db, exp_ledger
from exp_db import ExperimentError

EXP_COLS = ("id", "manifest_sha256", "plan_sha256", "freeze_sha", "git_commit", "schema_version")

COMPLETED_REASONS = {"goal_reached", "lost", "tick_budget", "step_budget"}
FAILED_REASONS = {"adapter_failed", "adapter_error"}


def classify_outcome(end_reason):
    if end_reason in COMPLETED_REASONS:
        return "completed"
    if end_reason in FAILED_REASONS:
        return "failed"
    return "stopped"


def resolve_target(target, workspace, experiment_id):
    if workspace and experiment_id:
        ws = Path(os.path.realpath(workspace))
        exp_dir = ws / "experiments" / experiment_id
        return ws, experiment_id, exp_dir
    if not target:
        raise ExperimentError("pass <experiment-dir> or both --workspace and --experiment")
    p = Path(os.path.realpath(target))
    # Expected layout: <workspace>/experiments/<game>/<name>
    if p.parent.parent.name == "experiments":
        ws = p.parent.parent.parent
        eid = f"{p.parent.name}/{p.name}"
        return ws, eid, p
    raise ExperimentError(
        f"cannot infer workspace and experiment id from {p} "
        "(expected <workspace>/experiments/<game>/<name>, or pass --workspace and --experiment)"
    )


def load_study(ws, experiment_id, exp_dir):
    conn = exp_db.connect(ws, readonly=True)
    try:
        row = conn.execute(
            "SELECT id, manifest_sha256, plan_sha256, freeze_sha, git_commit, schema_version "
            "FROM experiments WHERE id = ?",
            (experiment_id,),
        ).fetchone()
        if not row:
            raise ExperimentError(f"experiment {experiment_id!r} not found in {ws / exp_db.DB_FILE}")
        exp_meta = dict(zip(EXP_COLS, row))
        raw_runs = conn.execute(
            "SELECT row_no, row_json FROM experiment_runs WHERE experiment = ? ORDER BY row_no",
            (experiment_id,),
        ).fetchall()
        seals = [
            dict(zip(exp_ledger.EVENT_COLS, r))
            for r in conn.execute(
                "SELECT %s FROM seal_events WHERE experiment = ? ORDER BY n"
                % ", ".join(exp_ledger.EVENT_COLS),
                (experiment_id,),
            ).fetchall()
        ]
    finally:
        conn.close()

    rows = [json.loads(rj) for _, rj in raw_runs]
    latest = seals[-1] if seals else None
    seal_info = {"sealed": False, "status": "unsealed", "label": "Not sealed", "sha256": None, "at": None}
    if latest and latest["event"] == "seal":
        seal_info.update(sealed=True, sha256=latest["records_sha256"], at=latest["at"])
        covered = [json.loads(rj) for rno, rj in raw_runs if rno <= latest["last_row_no"]]
        prior = [s for s in seals if s["n"] < latest["n"]]
        recomputed = hashlib.sha256(exp_ledger.canonical_bytes(exp_meta, covered, prior)).hexdigest()
        records_file = exp_dir / "records.jsonl"
        if recomputed != latest["records_sha256"]:
            seal_info.update(status="mismatch", label="DB seal mismatch")
        elif records_file.is_file():
            file_sha = hashlib.sha256(records_file.read_bytes()).hexdigest()
            if file_sha == latest["records_sha256"]:
                seal_info.update(status="verified", label=f"Sealed & verified ({latest['at']})")
            else:
                seal_info.update(status="mismatch", label="records.jsonl hash mismatch")
        else:
            seal_info.update(status="verified", label=f"Sealed in DB ({latest['at']})")
    elif latest and latest["event"] == "unseal":
        seal_info.update(status="unsealed", label=f"Unsealed ({latest['at']}: {latest['reason']})")

    status_json = {}
    sp = exp_dir / "status.json"
    if sp.is_file():
        try:
            status_json = json.loads(sp.read_text())
        except ValueError:
            pass

    return {"meta": exp_meta, "rows": rows, "seals": seals, "seal": seal_info, "status": status_json}


def _num_stats(vals):
    if not vals:
        return {"mean": None, "median": None, "total": 0.0}
    return {
        "mean": sum(vals) / len(vals),
        "median": statistics.median(vals),
        "total": sum(vals),
    }


def summarize_groups(rows):
    buckets = defaultdict(list)
    for r in rows:
        model = r.get("player_model") or r.get("model") or "unknown"
        provider = r.get("provider") or ""
        label = f"{provider}/{model}" if provider and "/" not in model else model
        buckets[(r.get("arm", "?"), label, r.get("role", "?"))].append(r)

    groups = []
    for (arm, model, role), rs in sorted(buckets.items()):
        ok = [r for r in rs if r.get("status") == "ok"]
        steps = [r["steps"] for r in ok if isinstance(r.get("steps"), (int, float))]
        ticks = [r["ticks"] for r in ok if isinstance(r.get("ticks"), (int, float))]
        deaths = [r["deaths"] for r in ok if isinstance(r.get("deaths"), (int, float))]
        costs = [
            float(r.get("cost") or 0) + float(r.get("note_cost") or 0) + float(r.get("probe_cost") or 0)
            for r in rs
        ]
        reasons = Counter(r.get("end_reason") or "none" for r in rs)
        outcomes = Counter(classify_outcome(r.get("end_reason")) for r in ok)
        goals = sum(1 for r in ok if r.get("end_reason") == "goal_reached")
        groups.append({
            "arm": arm,
            "model": model,
            "role": role,
            "label": f"{arm} · {model} ({role})",
            "total": len(rs),
            "ok": len(ok),
            "invalid": len(rs) - len(ok),
            "completed": outcomes["completed"],
            "completed_rate": (outcomes["completed"] / len(ok)) if ok else 0.0,
            "goal_rate": (goals / len(ok)) if ok else 0.0,
            "steps": _num_stats(steps),
            "ticks": _num_stats(ticks),
            "deaths": _num_stats(deaths),
            "cost_total": sum(costs),
            "cost_mean": (sum(costs) / len(rs)) if rs else 0.0,
            "end_reasons": dict(sorted(reasons.items())),
        })
    return groups


def _svg_bar_chart(title, items, value_fn, fmt_fn, color, max_val=None):
    if not items:
        return ""
    vals = [value_fn(g) for g in items]
    peak = max_val if max_val is not None else max(vals + [1e-9])
    if peak <= 0:
        peak = 1.0
    row_h, pad_top, label_w, bar_w, val_w = 34, 8, 220, 260, 74
    width = label_w + bar_w + val_w + 20
    height = pad_top * 2 + row_h * len(items)
    lines = [
        f'<div class="chart-card"><h3>{html.escape(title)}</h3>',
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}">',
    ]
    for i, (g, v) in enumerate(zip(items, vals)):
        y = pad_top + i * row_h
        w = max(2.0, (v / peak) * bar_w) if v > 0 else 0.0
        lbl = g["label"]
        if len(lbl) > 30:
            lbl = lbl[:29] + "…"
        lines.append(
            f'<text x="{label_w - 10}" y="{y + 20}" text-anchor="end" class="lbl">{html.escape(lbl)}</text>'
            f'<rect x="{label_w}" y="{y + 6}" width="{bar_w}" height="18" rx="4" class="track"/>'
            f'<rect x="{label_w}" y="{y + 6}" width="{w:.1f}" height="18" rx="4" fill="{color}"/>'
            f'<text x="{label_w + bar_w + 10}" y="{y + 20}" class="val">{html.escape(fmt_fn(v))}</text>'
        )
    lines.append("</svg></div>")
    return "\n".join(lines)


def _fmt_opt(val, fmt="{:.1f}"):
    return "—" if val is None else fmt.format(val)


def render_html(study):
    meta = study["meta"]
    rows = study["rows"]
    seal = study["seal"]
    groups = summarize_groups(rows)

    total_cost = sum(
        float(r.get("cost") or 0) + float(r.get("note_cost") or 0) + float(r.get("probe_cost") or 0)
        for r in rows
    )
    ok_count = sum(1 for r in rows if r.get("status") == "ok")
    seal_cls = {"verified": "ok", "mismatch": "bad"}.get(seal["status"], "warn")

    charts = "\n".join([
        _svg_bar_chart("Completion Rate (% of ok runs)", groups, lambda g: g["completed_rate"] * 100.0, lambda v: f"{v:.0f}%", "#2563eb", max_val=100.0),
        _svg_bar_chart("Mean Steps (ok runs)", groups, lambda g: g["steps"]["mean"] or 0.0, lambda v: f"{v:.1f}", "#0d9488"),
        _svg_bar_chart("Mean Deaths (ok runs)", groups, lambda g: g["deaths"]["mean"] or 0.0, lambda v: f"{v:.2f}", "#dc2626"),
        _svg_bar_chart("Mean Cost per Run ($)", groups, lambda g: g["cost_mean"], lambda v: f"${v:.4f}", "#7c3aed"),
    ])

    group_rows_html = []
    for g in groups:
        reasons_str = ", ".join(f"{k}: {v}" for k, v in g["end_reasons"].items())
        group_rows_html.append(
            "<tr>"
            f"<td><strong>{html.escape(g['arm'])}</strong></td>"
            f"<td>{html.escape(g['model'])}</td>"
            f"<td>{html.escape(g['role'])}</td>"
            f"<td class='num'>{g['ok']}/{g['total']}</td>"
            f"<td class='num'>{g['completed_rate']*100:.0f}%</td>"
            f"<td class='num'>{g['goal_rate']*100:.0f}%</td>"
            f"<td class='num'>{_fmt_opt(g['steps']['mean'])} / {_fmt_opt(g['steps']['median'])}</td>"
            f"<td class='num'>{_fmt_opt(g['ticks']['mean'], '{:.0f}')}</td>"
            f"<td class='num'>{_fmt_opt(g['deaths']['mean'], '{:.2f}')} ({int(g['deaths']['total'])})</td>"
            f"<td class='num'>${g['cost_total']:.4f}</td>"
            f"<td class='muted'>{html.escape(reasons_str)}</td>"
            "</tr>"
        )

    safe_rows = []
    for r in rows:
        nb_read = r.get("nb_read")
        safe_rows.append({
            "idx": r.get("idx"),
            "arm": r.get("arm", ""),
            "role": r.get("role", ""),
            "model": r.get("player_model") or r.get("model") or "",
            "status": r.get("status", ""),
            "end_reason": r.get("end_reason") or "",
            "outcome": classify_outcome(r.get("end_reason")) if r.get("status") == "ok" else "invalid",
            "steps": r.get("steps"),
            "ticks": r.get("ticks"),
            "deaths": r.get("deaths"),
            "cost": float(r.get("cost") or 0) + float(r.get("note_cost") or 0) + float(r.get("probe_cost") or 0),
            "nb_read": nb_read.get("entries") if isinstance(nb_read, dict) else None,
            "run_id": r.get("run_id") or "",
        })
    embedded_json = (
        json.dumps(safe_rows)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )

    arms_opts = "".join(
        f'<option value="{html.escape(a)}">{html.escape(a)}</option>'
        for a in sorted({r["arm"] for r in safe_rows})
    )
    status_opts = "".join(
        f'<option value="{html.escape(s)}">{html.escape(s)}</option>'
        for s in sorted({r["status"] for r in safe_rows})
    )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Gruesight Study Report — {html.escape(meta['id'])}</title>
<style>
  :root {{ --bg:#0f172a; --card:#1e293b; --line:#334155; --fg:#f1f5f9; --muted:#94a3b8; --ok:#16a34a; --warn:#d97706; --bad:#dc2626; }}
  @media (prefers-color-scheme: light) {{
    :root {{ --bg:#f8fafc; --card:#ffffff; --line:#e2e8f0; --fg:#0f172a; --muted:#475569; }}
  }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font:14px/1.5 system-ui,-apple-system,sans-serif; background:var(--bg); color:var(--fg); padding:24px; }}
  .wrap {{ max-width:1280px; margin:0 auto; }}
  header {{ display:flex; flex-wrap:wrap; gap:12px; align-items:center; justify-content:space-between; margin-bottom:20px; }}
  h1 {{ margin:0; font-size:22px; }}
  h2 {{ margin:28px 0 12px; font-size:16px; }}
  h3 {{ margin:0 0 10px; font-size:14px; color:var(--muted); font-weight:600; }}
  .badge {{ display:inline-block; padding:4px 10px; border-radius:999px; font-size:12px; font-weight:600; color:#fff; }}
  .badge.ok {{ background:var(--ok); }} .badge.warn {{ background:var(--warn); }} .badge.bad {{ background:var(--bad); }}
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:12px; margin-bottom:20px; }}
  .kpi {{ background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px; }}
  .kpi .k {{ color:var(--muted); font-size:12px; }} .kpi .v {{ font-size:22px; font-weight:700; margin-top:4px; }}
  .charts {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(460px,1fr)); gap:14px; }}
  .chart-card {{ background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px; }}
  svg {{ width:100%; height:auto; display:block; }}
  svg .lbl {{ fill:var(--fg); font-size:12px; }} svg .val {{ fill:var(--muted); font-size:12px; font-variant-numeric:tabular-nums; }}
  svg .track {{ fill:var(--line); opacity:.45; }}
  .table-wrap {{ overflow-x:auto; background:var(--card); border:1px solid var(--line); border-radius:10px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th, td {{ padding:9px 12px; border-bottom:1px solid var(--line); text-align:left; white-space:nowrap; }}
  th {{ color:var(--muted); font-weight:600; font-size:12px; }}
  td.num, th.num {{ text-align:right; font-variant-numeric:tabular-nums; }}
  td.muted {{ color:var(--muted); white-space:normal; }}
  .filters {{ display:flex; flex-wrap:wrap; gap:10px; margin-bottom:10px; }}
  select, input {{ background:var(--card); color:var(--fg); border:1px solid var(--line); border-radius:6px; padding:6px 10px; font:inherit; }}
  code {{ font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:12px; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>{html.escape(meta['id'])}</h1>
      <div style="color:var(--muted);font-size:12px;margin-top:4px;">
        commit <code>{html.escape(meta['git_commit'][:12])}</code> · manifest <code>{html.escape(meta['manifest_sha256'][:12])}</code> · plan <code>{html.escape(meta['plan_sha256'][:12])}</code>
      </div>
    </div>
    <span class="badge {seal_cls}">{html.escape(seal['label'])}</span>
  </header>

  <section class="kpis">
    <div class="kpi"><div class="k">Total Runs</div><div class="v">{len(rows)}</div></div>
    <div class="kpi"><div class="k">Valid (ok)</div><div class="v">{ok_count}</div></div>
    <div class="kpi"><div class="k">Arms / Groups</div><div class="v">{len(groups)}</div></div>
    <div class="kpi"><div class="k">Total Cost</div><div class="v">${total_cost:.4f}</div></div>
  </section>

  <h2>Visual Comparison</h2>
  <section class="charts">{charts}</section>

  <h2>Arm &amp; Model Summary</h2>
  <div class="table-wrap">
    <table>
      <thead><tr>
        <th>Arm</th><th>Model</th><th>Role</th><th class="num">Ok / Total</th>
        <th class="num">Completed</th><th class="num">Goal</th>
        <th class="num">Steps (mean / med)</th><th class="num">Mean Ticks</th>
        <th class="num">Deaths (mean / tot)</th><th class="num">Total Cost</th><th>End Reasons</th>
      </tr></thead>
      <tbody>{"".join(group_rows_html)}</tbody>
    </table>
  </div>

  <h2>Per-Run Ledger</h2>
  <div class="filters">
    <select id="f-arm"><option value="">All arms</option>{arms_opts}</select>
    <select id="f-status"><option value="">All statuses</option>{status_opts}</select>
    <input id="f-q" type="search" placeholder="Search model, run_id, end_reason...">
  </div>
  <div class="table-wrap">
    <table>
      <thead><tr>
        <th class="num">#</th><th>Arm</th><th>Role</th><th>Model</th><th>Status</th>
        <th>End Reason</th><th>Outcome</th><th class="num">Steps</th><th class="num">Ticks</th>
        <th class="num">Deaths</th><th class="num">Notes Read</th><th class="num">Cost</th><th>Run ID</th>
      </tr></thead>
      <tbody id="run-body"></tbody>
    </table>
  </div>
</div>
<script id="run-data" type="application/json">{embedded_json}</script>
<script>
const ROWS = JSON.parse(document.getElementById("run-data").textContent);
const body = document.getElementById("run-body");
const fArm = document.getElementById("f-arm"), fStatus = document.getElementById("f-status"), fQ = document.getElementById("f-q");
function cell(text, cls) {{ const td = document.createElement("td"); if (cls) td.className = cls; td.textContent = text; return td; }}
function render() {{
  const arm = fArm.value, st = fStatus.value, q = fQ.value.trim().toLowerCase();
  body.textContent = "";
  for (const r of ROWS) {{
    if (arm && r.arm !== arm) continue;
    if (st && r.status !== st) continue;
    if (q && !(r.model + " " + r.run_id + " " + r.end_reason + " " + r.arm).toLowerCase().includes(q)) continue;
    const tr = document.createElement("tr");
    tr.append(
      cell(r.idx ?? "", "num"), cell(r.arm), cell(r.role), cell(r.model), cell(r.status),
      cell(r.end_reason), cell(r.outcome),
      cell(r.steps ?? "—", "num"), cell(r.ticks ?? "—", "num"), cell(r.deaths ?? "—", "num"),
      cell(r.nb_read ?? "—", "num"), cell("$" + r.cost.toFixed(4), "num"), cell(r.run_id ? r.run_id.slice(0, 12) : "—")
    );
    body.append(tr);
  }}
}}
fArm.onchange = fStatus.onchange = fQ.oninput = render;
render();
</script>
</body>
</html>
"""


def write_report(ws, experiment_id, exp_dir, out_dir):
    study = load_study(ws, experiment_id, exp_dir)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    target = out / "index.html"
    target.write_text(render_html(study), encoding="utf-8")
    return target


def main():
    ap = argparse.ArgumentParser(description="Generate a visual HTML study comparison report from experiments.db")
    ap.add_argument("target", nargs="?", help="<workspace>/experiments/<game>/<name>")
    ap.add_argument("--workspace", help="workspace folder containing experiments.db")
    ap.add_argument("--experiment", help="experiment id (<game>/<name>)")
    ap.add_argument("--out", required=True, help="output directory for index.html")
    args = ap.parse_args()
    ws, eid, exp_dir = resolve_target(args.target, args.workspace, args.experiment)
    page = write_report(ws, eid, exp_dir, args.out)
    print(page)


if __name__ == "__main__":
    main()
