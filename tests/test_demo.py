import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_demo_runs_all_scenarios():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "examples" / "ledger" / "client.py")],
        timeout=60,
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = proc.stdout
    needles = [
        "Scenario 1",
        "Scenario 2",
        "needs approval from role:treasury-approver",
        "Scenario 3",
        "Scenario 4",
        "retryAfter 3600 exceeds maxWait 60",
        "Scenario 5",
        "retry limit of 2 reached",
    ]
    pos = 0
    for needle in needles:
        found = out.find(needle, pos)
        assert found >= 0, f"{needle!r} missing or out of order in:\n{out}"
        pos = found
