"""Package the standalone portable skill distribution; no global installation."""
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def package():
    source = ROOT / "skillpack"
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    for skill in manifest["skills"]:
        path = source / "skills" / skill["name"]
        for required in ("SKILL.md", "agents/openai.yaml"):
            if not (path / required).is_file():
                raise ValueError(f"Missing skill resource: {path / required}")
    output = ROOT / ".quality/distributions/development-skills-zh.zip"
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            if path.is_symlink():
                raise ValueError(f"Symlink not allowed: {path}")
            if path.is_file():
                archive.write(path, path.relative_to(source).as_posix())
    print(output)
    return output


if __name__ == "__main__":
    package()
