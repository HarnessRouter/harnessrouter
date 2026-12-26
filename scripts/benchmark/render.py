"""Render benchmark results as markdown: one table per provider x pack, a row per harness x model.

A row's score counts only the runs that were what they claimed to be: a run served by another
connection, served as another model, or that reached the network is a finding listed under the
table and left out of the score, the matrix's rules 1 and 2 plus this suite's rule 3. Tokens are on
one convention — fresh input, cached input and output reported apart — and never summed across
the three, since a cached read is the same prompt read again, not new input.
Usage: python3 render.py results.json [more.json ...] > ../../docs/benchmark.md
"""
import collections
import hashlib
import json
import statistics
import sys


# The turn records omit the deployment history and task selection.
# Bind the notes to the complete published run, ordered by session ID (sid)
# so file names, JSON formatting and record order do not affect the match.
PUBLISHED_RUN_SHA256 = "227861a384696caead0e4805e73c2786530b2b063420c6ceb41e3733b2915d11"


def is_published_run(records):
    if not all(isinstance(r.get("sid"), str) for r in records):
        return False
    ordered = sorted(records, key=lambda r: r["sid"])
    return hashlib.sha256(json.dumps(ordered, sort_keys=True).encode()).hexdigest() == PUBLISHED_RUN_SHA256



PUBLISHED_METHOD = r"""### Method

Each harness ran each task once on the first 50 tasks in SpreadsheetBench Verified’s `dataset.json`.
All four used `deepseek-v4.1-flash` through one custom OpenAI-format DeepSeek connection.
Web tools were disabled by a hard switch on opencode and pi and by instruction on cline and dsh.
Dollars, credits, and run-to-run variance are not measured yet.

Self-hosted CE versions for each row were as follows.

- pi and dsh ran on 0.18.0 (2026-09-18).
- cline ran on 0.18.4 (2026-09-19), which includes #209 for fresh input reporting.
- opencode ran on 0.18.4 with #216 applied (2026-09-19) to include reasoning in output.

To rerun from the repository root, export `BASE`, `HR_API_KEY`, `PACK_ROOT` and `HARNESSES`
as in the [runner setup](../scripts/benchmark/README.md#running-it).
The command cannot pin CE versions or apply #216. Prepare each deployment separately,
then run the command once per configuration with the matching harness IDs.
Start with a fresh results file and reuse it across configurations.

```sh
PROVIDER=deepseek EXPECT_CONNECTION=integration:deepseek PACK=spreadsheetbench \
  MODELS=deepseek-v4.1-flash TASKS=first:50 WORKERS=2 TASK_CAP_S=900 \
  RESULTS=results-deepseek.json LOG=log-deepseek.txt python3 scripts/benchmark/run.py
```

To regenerate this report from the published records, run the following from the repository root.

```sh
python3 scripts/benchmark/render.py docs/benchmark-results.json > docs/benchmark.md
```
"""

PUBLISHED_NOTES = """\
- Two earlier columns are set aside: cline on 0.18.0 (36 of 50, input reported gross at 18.87M) and opencode before #216 (37 of 48, output reported as 81k of visible text).
- The console proxy of both versions cut synchronous turns at five minutes (#214 open at the time); 20 runs went past it, were found in the session list and graded from the record.
- Tasks 130-9 and 283-32 fail their own grader (a sheet name with commas; a whole-column range) and are left out of every row.
"""


def wall_quartiles(values):
    """Return inclusive Q1, median and Q3 for reported wall times."""
    times = [x for x in values if isinstance(x, (int, float))]
    if len(times) < 2:
        return (None, times[0] if times else None, None)
    return tuple(statistics.quantiles(times, n=4, method="inclusive"))


def fmt_s(x):
    return "-" if x is None else f"{x:.0f} s"


def fmt_k(n):
    return "-" if n is None else (f"{n / 1e6:.2f}M" if n >= 1e6 else f"{n / 1e3:.0f}k")


def runs(n: int) -> str:
    return "1 run" if n == 1 else f"{n} runs"


def render(records: list[dict], *, run_notes=()) -> str:
    by = collections.defaultdict(list)
    for r in records:
        by[(r.get("provider", "?"), r.get("pack", "?"))].append(r)
    out = ["# Harness benchmark", "",
           "How a row is measured, and the rules that decide it, are in "
           "[scripts/benchmark/README.md](../scripts/benchmark/README.md). One task is one session; "
           "the pack's own grader decides; every number is read from the turn record.", ""]
    for (prov, pack), rows in sorted(by.items()):
        out += [f"## Provider: {prov}, pack: {pack}", ""]
        published = is_published_run(rows)
        if published:
            out.append(PUBLISHED_METHOD)
        out += ["Fresh input, cached input and output tokens are reported separately. Cached reads do not count as fresh input.", "",
                "Spread across tasks shows the 25th and 75th percentiles (Q1–Q3) of wall time for counted tasks, "
                "using the inclusive method.", "",
                "| Harness | Model | Tasks | Resolved | Reward | Wall (sum) | Median wall | Spread across tasks (Q1–Q3) | Tool calls | Calls failed | Fresh in | Cached in | Output | Served by | Notes |",
                "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        findings, errors = [], []
        groups = collections.defaultdict(list)
        for r in rows:
            groups[(r.get("harness", "?"), r.get("model", "?"))].append(r)
        for (h, m), rs in sorted(groups.items()):
            ran = [r for r in rs if not r.get("error")]
            errors += [f"{h} x {m} {r.get('task')}: {r['error'][:120]}" for r in rs if r.get("error")]
            clean, notes, ungraded = [], [], 0
            for r in ran:
                why = []
                if r.get("foreign"):
                    why.append(f"served by {r['foreign']}")
                if r.get("substituted"):
                    why.append(f"served as {r.get('served')}")
                if r.get("network"):
                    why.append("reached the network: " + "; ".join(str(x) for x in r["network"])[:120])
                if r.get("lookup"):
                    why.append("looked for the task outside the workspace: " + "; ".join(str(x) for x in r["lookup"])[:120])
                if why:
                    findings.append(f"{h} x {m} {r.get('task')}: " + ", ".join(why))
                elif r.get("resolved") is None:
                    ungraded += 1   # the pack could not grade it: noted, never a failure
                else:
                    clean.append(r)
            if ungraded:
                notes.append(f"{runs(ungraded)} the pack could not grade (the task fails its own grader), left out")
            capped = sum(1 for r in clean if r.get("capped"))
            if capped:
                notes.append(f"{runs(capped)} hit the time cap (counted as failures)")
            unreported = sum(1 for r in ran if r.get("served_unreported"))
            if unreported:
                notes.append(f"served model unreported on {unreported} of {len(ran)} runs (rule 2 unverifiable there)")
            if len(clean) + ungraded < len(ran):
                notes.append(f"{runs(len(ran) - len(clean) - ungraded)} {'is a finding' if len(ran) - len(clean) - ungraded == 1 else 'are findings'}, not counted")
            u = [r.get("usage") or {} for r in clean]
            served = sorted({str(r.get("connection") or "").replace("integration:", "") for r in ran if r.get("connection")}) or ["?"]
            resolved = sum(1 for r in clean if r.get("resolved"))
            reward = statistics.mean(float(r.get("reward") or 0) for r in clean) if clean else None
            wall_sum = sum(float(r.get("wall_s") or 0) for r in clean)
            calls = sum(int(r.get("tool_calls") or 0) for r in clean)
            # failed calls are known only for runs whose trace was read; the rate is over those
            with_trace = [r for r in clean if r.get("tool_results") is not None]
            results_n = sum(int(r.get("tool_results") or 0) for r in with_trace)
            failed_n = sum(int(r.get("tool_failed") or 0) for r in with_trace)
            if with_trace and len(with_trace) < len(clean):
                notes.append(f"tool outcomes read on {len(with_trace)} of {len(clean)} runs")
            failed_cell = f"{failed_n} ({100 * failed_n / results_n:.0f}%)" if results_n else "-"
            q1, median, q3 = wall_quartiles(r.get("wall_s") for r in clean)
            spread = "-" if q1 is None else f"{fmt_s(q1)}–{fmt_s(q3)}"
            out.append(
                f"| {h} | {m} | {len(clean)} | {resolved} ({100 * resolved / len(clean):.0f}%) | "
                f"{'-' if reward is None else f'{reward:.2f}'} | {fmt_s(wall_sum)} | {fmt_s(median)} | {spread} | "
                f"{calls} | {failed_cell} | "
                f"{fmt_k(sum(x.get('fresh_input', 0) for x in u)) if u else '-'} | "
                f"{fmt_k(sum(x.get('cached_input', 0) for x in u)) if u else '-'} | "
                f"{fmt_k(sum(x.get('output', 0) for x in u)) if u else '-'} | {', '.join(served)} | "
                f"{' ; '.join(notes).replace('|', '/')} |"
                if clean else
                f"| {h} | {m} | 0 | - | - | - | - | - | - | - | - | - | - | {', '.join(served)} | {' ; '.join(notes) or 'no counted runs'} |")
        out.append("")
        if findings:
            out += ["Findings, runs served by another connection, as another model, or that reached the network or looked for the task outside the workspace: listed, not scored.", ""]
            out += [f"- {f}" for f in findings] + [""]
        if errors:
            out += ["Runner errors (the run never produced a record to judge; re-run them):", ""] + [f"- {e}" for e in errors] + [""]
        lines = PUBLISHED_NOTES.splitlines() if published else []
        lines.extend(f"- {note}" for note in run_notes)
        if lines:
            out += ["### Run notes", "", *lines, ""]
    return "\n".join(out)


if __name__ == "__main__":
    # `--note "..."` (repeatable) records what the run ran on: the instance version, the date, the
    # connection, anything a reader needs to reproduce the column. The document is generated, so
    # this is where such a sentence lives.
    recs: list[dict] = []
    notes: list[str] = []
    args = sys.argv[1:]
    while args:
        a = args.pop(0)
        if a == "--note":
            notes.append(args.pop(0))
            continue
        data = json.load(open(a, encoding="utf-8"))
        recs += list(data.values()) if isinstance(data, dict) else list(data)
    print(render(recs, run_notes=notes))
