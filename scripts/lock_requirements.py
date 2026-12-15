from pathlib import Path
import subprocess
import sys


def main() -> None:
    project_root = Path(__file__).resolve().parent.parent
    subprocess.run(
        [
            sys.executable,
            "-m",
            "piptools",
            "compile",
            "--generate-hashes",
            "--resolver=backtracking",
            "--strip-extras",
            "--output-file",
            "backend/requirements.lock",
            "backend/requirements.txt",
        ],
        cwd=project_root,
        check=True,
    )


if __name__ == "__main__":
    main()