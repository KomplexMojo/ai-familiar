import subprocess
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]


def test_only_env_example_is_tracked():
    tracked = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\0")
    env_files = [
        path
        for path in tracked
        if any(part.startswith(".env") for part in PurePosixPath(path).parts)
    ]
    assert env_files == [".env.example"]
