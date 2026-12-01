"""Windows-friendly wrapper for the Docker Compose commands in start.sh."""

import argparse
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_compose(*args: str) -> int:
    return subprocess.run(
        ["docker", "compose", *args], cwd=ROOT, check=False
    ).returncode


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Manage the project Docker Compose services."
    )
    parser.add_argument("command", choices=("up", "down", "restart", "logs"))
    command = parser.parse_args().command

    if not (ROOT / ".env").is_file():
        parser.error(".env is not present. Create one from .env.example and update it.")

    try:
        if command == "up":
            print("Configure Docker", flush=True)
            result = run_compose("config", "--quiet")
            if result:
                return result

            print("Starting containers and waiting for healthchecks...", flush=True)
            result = run_compose("up", "-d", "--build", "--wait")
            if result:
                return result

            print("Running migrations...", flush=True)
            result = run_compose("exec", "-T", "app", "python", "manage.py", "migrate")
            if result:
                return result

            print("Checking status", flush=True)
            return run_compose("ps")

        if command == "down":
            print("Stopping containers", flush=True)
            result = run_compose("stop")
            if result:
                return result
            return run_compose("ps")

        if command == "restart":
            print("Restarting containers", flush=True)
            return run_compose("restart")

        print("Checking logs", flush=True)
        return run_compose("logs", "-f")
    except FileNotFoundError:
        parser.error(
            "Docker was not found. Install Docker Desktop and ensure it is on PATH."
        )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
