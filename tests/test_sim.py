import subprocess
import sys


def test_simulator_command_runs():
    result = subprocess.run(
        [sys.executable, "-m", "familiar.sim"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "not built yet" in result.stdout
