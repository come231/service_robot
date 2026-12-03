"""Build the current zero-bundler app into a verified source/static ZIP."""
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import sys
import tomllib
import zipfile

from quality_common import ROOT, write_json


class InlineScripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.scripts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.active = tag == "script" and not attrs.get("src") and attrs.get("type", "") in ("", "module", "text/javascript")

    def handle_endtag(self, tag):
        if tag == "script":
            self.active = False

    def handle_data(self, data):
        if self.active and data.strip():
            self.scripts.append(data)


def run(root=ROOT, output=None):
    output = Path(output or root / ".quality/build").resolve()
    output.mkdir(parents=True, exist_ok=True)
    (output / "result.json").unlink(missing_ok=True)
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Node.js is required for frontend syntax checks")
    for base in (root / "backend", root / "scripts", root / "ci"):
        for path in base.rglob("*.py"):
            if "__pycache__" not in path.parts:
                compile(path.read_bytes(), str(path), "exec")
    for path in [root / "backend/pyproject.toml", *sorted((root / "backend/config").glob("*.toml"))]:
        tomllib.loads(path.read_text(encoding="utf-8"))
    frontend = sorted(p for p in (root / "frontend").rglob("*") if p.is_file()
                      and p.suffix.lower() in {".js", ".html", ".md", ".glb"}
                      and not (p.parent == root / "frontend/dist" and p.suffix == ".glb"))
    with (output / "javascript.log").open("w", encoding="utf-8") as log:
        import subprocess
        for path in frontend:
            scripts = []
            if path.suffix == ".js":
                scripts = [path.read_text(encoding="utf-8")]
            elif path.suffix == ".html":
                parser = InlineScripts()
                parser.feed(path.read_text(encoding="utf-8"))
                scripts = parser.scripts
            for script in scripts:
                log.write(f"CHECK {path.relative_to(root)}\n")
                log.flush()
                checked = subprocess.run([node, "--check", "--input-type=module"], input=script,
                                         text=True, encoding="utf-8", stdout=log, stderr=log,
                                         timeout=30)
                if checked.returncode:
                    raise RuntimeError(f"JavaScript syntax failed: {path.relative_to(root)}")
    files = [root / "backend/app.py", root / "backend/pyproject.toml",
             root / "scripts/smoke_app.py", *sorted((root / "backend/src").rglob("*.py")),
             *sorted((root / "backend/config").glob("*.toml")),
             *sorted((root / "backend/evals/fixtures/kb").glob("*.md")), *frontend]
    payloads = {}
    for path in files:
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise RuntimeError(f"Untrusted build path: {path}")
        payloads[path.relative_to(root).as_posix()] = path.read_bytes()
    # Canonical DDL lives with its feature design; generate the runtime resource.
    run_schema = root / 'docs/func/F28-run-event-store/schema.sql'
    if run_schema.is_symlink() or not run_schema.resolve().is_relative_to(root.resolve()):
        raise RuntimeError('Untrusted run schema path')
    payloads['backend/src/cs_framework/persistence/run_store.sql'] = run_schema.read_bytes()
    manifest = {"schema_version": 1, "format": "source-static-zip", "dependencies_bundled": False,
                "files": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(payloads.items())}}
    archive = output / "application.zip"
    pending = output / "application.zip.tmp"
    with zipfile.ZipFile(pending, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        payloads["build-manifest.json"] = json.dumps(manifest, sort_keys=True).encode("utf-8")
        for name, data in sorted(payloads.items()):
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            bundle.writestr(entry, data)
    pending.replace(archive)
    result = {"status": "passed", "archive": str(archive), "files": len(manifest["files"]),
              "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(), "format": manifest["format"]}
    write_json(output / "result.json", result)
    return result


if __name__ == "__main__":
    try:
        print(run())
    except Exception as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
