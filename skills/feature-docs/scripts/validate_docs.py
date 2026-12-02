"""Read-only documentation checks; run from any directory, no third-party deps."""
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit


def outside_fences(text):
    marker = None
    lines = []
    for line in text.splitlines():
        fence = re.match(r"^\s*(`{3,}|~{3,})(.*)$", line)
        if fence:
            token, tail = fence.groups()
            if marker is None:
                marker = token
            elif token[0] == marker[0] and len(token) >= len(marker) and not tail.strip():
                marker = None
            continue
        if marker is None:
            lines.append(line)
    return "\n".join(lines), marker


def validate(root):
    errors = []
    files = sorted((root / "docs").rglob("*.md"))
    files += sorted((root / "skills").rglob("*.md"))
    files += [root / name for name in ("README.md", "AGENT.md", "AGENTS.md")]
    for path in files:
        if not path.is_file():
            errors.append(f"Missing document: {path.relative_to(root)}")
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeError as exc:
            errors.append(f"Encoding: {path.relative_to(root)}: {exc}")
            continue
        visible, open_fence = outside_fences(text)
        if open_fence:
            errors.append(f"Unclosed code fence: {path.relative_to(root)}")
        if "\ufffd" in text:
            errors.append(f"Replacement character: {path.relative_to(root)}")
        for raw in re.findall(r"\]\(([^\n)]+)\)", visible):
            target = raw.strip()
            if target.startswith("<") and target.endswith(">"):
                target = target[1:-1]
            if not target or target.startswith("#") or urlsplit(target).scheme:
                continue
            location = unquote(target.split("#", 1)[0])
            if not (path.parent / location).resolve().exists():
                errors.append(f"Broken link: {path.relative_to(root)} -> {target}")

    overview = root / "docs" / "功能分析总览.md"
    features = sorted((root / "docs" / "func").glob("*.md"))
    if not overview.is_file():
        errors.append("Missing feature overview")
        return errors, len(files), len(features)
    overview_text = overview.read_text(encoding="utf-8-sig")
    references = set(re.findall(r"\]\(\./func/([^)#]+\.md)\)", overview_text))
    actual = {path.name for path in features}
    for name in sorted(actual - references):
        errors.append(f"Feature missing from overview: {name}")
    for name in sorted(references - actual):
        errors.append(f"Overview references missing feature: {name}")
    seen_ids = set()
    for path in features:
        match = re.match(r"(F\d+)-[a-z0-9-]+\.md$", path.name)
        if not match:
            errors.append(f"Invalid feature filename: {path.name}")
            continue
        feature_id = match[1]
        if feature_id in seen_ids:
            errors.append(f"Duplicate feature ID: {feature_id}")
        seen_ids.add(feature_id)
        text = path.read_text(encoding="utf-8-sig")
        if not text.startswith(f"# {feature_id} "):
            errors.append(f"Feature heading/ID mismatch: {path.name}")
    return errors, len(files), len(features)


if __name__ == "__main__":
    repo_root = Path(__file__).resolve().parents[3]
    problems, docs_count, feature_count = validate(repo_root)
    if problems:
        for problem in problems:
            print(problem)
        sys.exit(1)
    print(f"PASS: {docs_count} Markdown files, {feature_count} feature docs; links, fences, IDs and overview coverage.")
