"""Differential validation: runs all 18 properties on my_checker and on NuSMV.

Usage:
    python3 scripts/compare_ltl.py [--runs N] [--nusmv PATH]

For every property the script
  1. runs `checker.py --check <model.json> <property.json>` and reads [RESULT],
  2. runs NuSMV on the matching .smv file with `check_ltlspec -p "<formula>"`,
  3. records both verdicts and the wall-clock time of each tool (median of N runs).

The LTL formula of each property must appear as an LTLSPEC in its .smv file;
the script checks this, so the table always reflects the submitted .smv files.

Outputs (in report/outputs/):
  ltl_comparison.md    Markdown table
  ltl_comparison.tex   LaTeX table body
  ltl_checker_out.txt  full checker output for every property (counterexamples)
"""
import argparse
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECKER = os.path.join(ROOT, "src", "checker.py")
OUT_DIR = os.path.join(ROOT, "report", "outputs")

# (system, property id, model name, LTL formula as written in the .smv, expected verdict)
PROPERTIES = [
    ("Philosophers", "DP1", "philosophers", "G !(P0_eating & P1_eating)", "SATISFIED"),
    ("Philosophers", "DP2", "philosophers", "G !(P1_eating & P2_eating)", "SATISFIED"),
    ("Philosophers", "DP3", "philosophers", "G !(P2_eating & P0_eating)", "SATISFIED"),
    ("Philosophers", "DP4", "philosophers", "G !deadlock", "VIOLATED"),
    ("Peterson", "PET1", "peterson", "G !(P0_in_CS & P1_in_CS)", "SATISFIED"),
    ("Peterson", "PET2", "peterson", "G (flag0 -> F P0_in_CS)", "VIOLATED"),
    ("Peterson", "PET3", "peterson", "G (flag1 -> F P1_in_CS)", "VIOLATED"),
    ("Peterson", "PET4", "peterson", "G (flag0 -> P0_in_CS)", "VIOLATED"),
    ("ABP", "ABP1", "abp", "G !(bit_error & !ack_received)", "VIOLATED"),
    ("ABP", "ABP2", "abp", "G (packet_lost -> F !ack_received)", "SATISFIED"),
    ("Railway", "RW1", "railway", "G !unsafe_state", "VIOLATED"),
    ("Railway", "RW2", "railway", "G (unsafe_state -> F !unsafe_state)", "VIOLATED"),
    ("Railway", "RW3", "railway", "G (gate_is_down -> F !unsafe_state)", "SATISFIED"),
    ("Elevator", "EL1", "elevator", "G !(moving & doors_open)", "SATISFIED"),
    ("Elevator", "EL2", "elevator", "G (stalled -> F !stalled)", "VIOLATED"),
    ("Elevator", "EL3", "elevator", "G (!stalled | F !moving)", "SATISFIED"),
    ("Elevator", "custom_prop1", "elevator", "G (doors_open -> F !doors_open)", "SATISFIED"),
    ("Railway", "custom_prop2", "railway", "G (train_in_crossing -> F gate_is_down)", "VIOLATED"),
]

NUSMV_RESULT = re.compile(r"^-- specification .* is (true|false)\s*$", re.MULTILINE)


def squash(text):
    return re.sub(r"\s+", "", text)


def check_formula_in_smv(model, formula):
    path = os.path.join(ROOT, "models", f"{model}.smv")
    with open(path, encoding="utf-8") as f:
        specs = [squash(line.split("--")[0][len("LTLSPEC"):])
                 for line in f if line.strip().startswith("LTLSPEC")]
    if squash(formula) not in specs:
        sys.exit(f"LTLSPEC '{formula}' not found in {path}")


def timed(cmd):
    start = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    return proc, (time.perf_counter() - start) * 1000.0


def run_checker(model, prop_id, runs):
    cmd = [sys.executable, CHECKER, "--check",
           f"models/{model}.json", f"properties/{prop_id}.json"]
    times, proc = [], None
    for _ in range(runs):
        proc, ms = timed(cmd)
        times.append(ms)
    if proc.returncode != 0:
        sys.exit(f"checker failed on {prop_id} (exit {proc.returncode}):\n{proc.stderr}")
    m = re.search(r"^\[RESULT\]: (SATISFIED|VIOLATED)", proc.stdout, re.MULTILINE)
    if not m:
        sys.exit(f"no [RESULT] line in checker output for {prop_id}:\n{proc.stdout}")
    return m.group(1), statistics.median(times), proc.stdout


def run_nusmv(nusmv, model, formula, runs, tmpdir):
    cmd_file = os.path.join(tmpdir, "cmds.txt")
    with open(cmd_file, "w", encoding="ascii", newline="\n") as f:
        f.write(f'go\ncheck_ltlspec -p "{formula}"\nquit\n')
    cmd = [nusmv, "-source", cmd_file, f"models/{model}.smv"]
    times, proc = [], None
    for _ in range(runs):
        proc, ms = timed(cmd)
        times.append(ms)
    found = NUSMV_RESULT.findall(proc.stdout)
    if len(found) != 1:
        sys.exit(f"could not read NuSMV verdict for '{formula}':\n{proc.stdout}\n{proc.stderr}")
    return ("SAT" if found[0] == "true" else "VIO"), statistics.median(times)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs", type=int, default=5, help="runs per tool, median is reported")
    ap.add_argument("--nusmv", default=os.environ.get("NUSMV") or shutil.which("NuSMV"),
                    help="path to the NuSMV executable")
    args = ap.parse_args()
    if not args.nusmv:
        sys.exit("NuSMV not found: put it on PATH, set NUSMV, or pass --nusmv")

    os.chdir(ROOT)
    rows, logs = [], []
    with tempfile.TemporaryDirectory() as tmpdir:
        for system, pid, model, formula, expected in PROPERTIES:
            check_formula_in_smv(model, formula)
            verdict, ck_ms, out = run_checker(model, pid, args.runs)
            nusmv, nu_ms = run_nusmv(args.nusmv, model, formula, args.runs, tmpdir)
            match = (verdict == "SATISFIED") == (nusmv == "SAT")
            rows.append((system, pid, verdict, nusmv, match, ck_ms, nu_ms, expected))
            logs.append(f"$ ./my_checker --check models/{model}.json properties/{pid}.json\n{out}")
            print(f"{pid:13} checker={verdict:9} nusmv={nusmv}  "
                  f"{'match' if match else 'MISMATCH'}  {ck_ms:7.1f} ms / {nu_ms:7.1f} ms")

    os.makedirs(OUT_DIR, exist_ok=True)
    md = ["| System | Property | Your Verdict | NuSMV | Match | Time (ms) | NuSMV time (ms) | Expected |",
          "|---|---|---|---|---|---|---|---|"]
    tex = []
    for system, pid, verdict, nusmv, match, ck_ms, nu_ms, expected in rows:
        md.append(f"| {system} | {pid} | {verdict} | {nusmv} | {'✓' if match else '✗'} "
                  f"| {ck_ms:.1f} | {nu_ms:.1f} | {expected} |")
        tex_pid = pid.replace("_", "\\_")
        tex_match = "$\\checkmark$" if match else "$\\times$"
        tex.append(f"{system} & {tex_pid} & {verdict} & {nusmv} & {tex_match} "
                   f"& {ck_ms:.1f} & {nu_ms:.1f} \\\\")
    with open(os.path.join(OUT_DIR, "ltl_comparison.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    with open(os.path.join(OUT_DIR, "ltl_comparison.tex"), "w", encoding="utf-8") as f:
        f.write("\n".join(tex) + "\n")
    with open(os.path.join(OUT_DIR, "ltl_checker_out.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(logs))

    mismatches = sum(not r[4] for r in rows)
    unexpected = sum(r[2] != r[7] for r in rows)
    print(f"\n{len(rows) - mismatches}/{len(rows)} verdicts match NuSMV, "
          f"{len(rows) - unexpected}/{len(rows)} match the expected verdict "
          f"(median of {args.runs} runs per tool)")


if __name__ == "__main__":
    main()
