"""Sample the Windows host's CPU clock and thermal limits while a command runs.

Run on the host (not in a container), wrapping the measured command:

    python loadtest/sample_host.py --out docs/results/<scenario>/<run> -- \
      docker compose --profile test run --rm e2e python -m e2e.burst ... --out /results/...

Writes to --out:
  host.csv   typeperf every SAMPLE_S: CPU performance % (above 100 = turbo, below = slowed),
             frequency (base clock), utility %, time %, thermal passive limit %, throttle reasons
  host.json  CPU name, power source and power plan at start and end, the command, exit code

A laptop CPU that slows down (heat, power limit) makes jobs slower with no change in the
system, so measured runs record the clock beside the job times. Windows only: typeperf and
PowerShell ship with Windows and need no admin for these counters.
"""

import argparse
import json
import os
import shutil
import subprocess  # noqa: S404  # fixed Windows tools and the user's own command
import sys
from datetime import UTC, datetime
from pathlib import Path

SAMPLE_S = 2
COUNTERS = (
    r"\Processor Information(_Total)\% Processor Performance",
    r"\Processor Information(_Total)\Processor Frequency",
    r"\Processor Information(_Total)\% Processor Utility",
    r"\Processor Information(_Total)\% Processor Time",
    r"\Thermal Zone Information(*)\% Passive Limit",
    r"\Thermal Zone Information(*)\Throttle Reasons",
    # Who used the CPU: the Docker Desktop VM versus the rest of Windows (in units of one
    # logical CPU, so up to the logical CPU count). Defender is the usual other suspect.
    r"\Process(vmmemWSL)\% Processor Time",
    r"\Process(MsMpEng)\% Processor Time",
)
# Absolute paths to the Windows tools: no PATH lookup
SYSTEM32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
TYPEPERF = str(SYSTEM32 / "typeperf.exe")
POWERSHELL = str(SYSTEM32 / "WindowsPowerShell" / "v1.0" / "powershell.exe")
POWERSHELL_TIMEOUT_S = 30
SAMPLER_STOP_TIMEOUT_S = 30
# Win32_Battery.BatteryStatus 2 means on AC power
ON_AC = 2
POWER_QUERY = (
    "$b = Get-CimInstance Win32_Battery | Select-Object -First 1; "
    "$c = Get-CimInstance Win32_Processor | Select-Object -First 1; "
    "[pscustomobject]@{cpu=$c.Name; battery_status=$b.BatteryStatus; "
    "charge_pct=$b.EstimatedChargeRemaining; power_plan=(powercfg /getactivescheme)} "
    "| ConvertTo-Json -Compress"
)


def host_state() -> dict[str, object]:
    """CPU, power source and power plan right now."""
    proc = subprocess.run(  # noqa: S603  # fixed tool and query
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", POWER_QUERY],
        capture_output=True,
        text=True,
        timeout=POWERSHELL_TIMEOUT_S,
        check=False,
    )
    state: dict[str, object] = {"at_utc": datetime.now(UTC).isoformat()}
    try:
        state |= json.loads(proc.stdout)
    except ValueError:
        state["error"] = proc.stderr.strip()[-300:]
    state["on_ac_power"] = state.get("battery_status") == ON_AC
    return state


def strip_machine_name(csv_path: Path) -> None:
    """typeperf prefixes every counter with \\\\<computer name>; results are public, so drop it."""
    if not csv_path.exists():
        return
    text = csv_path.read_text(encoding="utf-8", errors="replace")
    prefix = "\\\\" + os.environ.get("COMPUTERNAME", "") + "\\"
    if os.environ.get("COMPUTERNAME"):
        text = text.replace(prefix, "\\")
    csv_path.write_text(text, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- then the command to run")
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else list(args.command)
    if not command:
        parser.error("give the command to run after --")
    # Windows does not resolve names like .venv/Scripts/python or docker on its own
    command[0] = shutil.which(command[0]) or command[0]
    args.out.mkdir(parents=True, exist_ok=True)

    meta: dict[str, object] = {
        "sample_s": SAMPLE_S,
        "logical_cpus": os.cpu_count(),
        "command": command,
        "start": host_state(),
    }
    sampler = subprocess.Popen(  # noqa: S603  # fixed tool and counters
        [TYPEPERF, *COUNTERS, "-si", str(SAMPLE_S), "-f", "CSV", "-y"]
        + ["-o", str(args.out / "host.csv")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    code = 1
    try:
        code = subprocess.run(command, check=False).returncode  # noqa: S603  # the user's command
    finally:
        sampler.terminate()
        sampler.wait(timeout=SAMPLER_STOP_TIMEOUT_S)
        strip_machine_name(args.out / "host.csv")
        meta["end"] = host_state()
        meta["exit_code"] = code
        (args.out / "host.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())
