"""Install declared backend and CI dependencies in the current CI venv."""
from pathlib import Path
import subprocess
import sys
import tomllib

root = Path(__file__).resolve().parents[1]
dependencies = tomllib.loads((root / "backend/pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
subprocess.run([sys.executable, "-m", "pip", "install", *dependencies, "pytest", "httpx"], check=True)
