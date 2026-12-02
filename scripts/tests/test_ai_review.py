import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("ai_review", Path(__file__).resolve().parents[2] / "ci/ai_review.py")
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)
SOURCE, TARGET = "a" * 40, "b" * 40


def test_review_records_exact_commit_and_posts_comment(tmp_path):
    posted = []
    def api(method, path, body=None):
        if method == "POST":
            posted.append(body["body"])
            return {"id": 7}
        if path.endswith("/files?page=1&per_page=100"):
            return [{"filename": "app.py", "patch": "@@ -1 +1 @@\n-old\n+new"}]
        return {"state": "open", "head": {"sha": SOURCE}, "base": {"sha": TARGET}}
    result = review.review_pr("owner/repo", "1", SOURCE, TARGET, tmp_path, api=api,
                             reviewer=lambda _: {"summary": "检查完成", "findings": []})
    assert result["status"] == "passed"
    assert (tmp_path / "review.json").is_file()
    assert SOURCE in posted[0] and TARGET in posted[0]


def fake_api(*, stale_after=None, patch="@@ -1 +1 @@\n-old\n+new", post_error=False):
    calls, comments = [], []
    def api(method, path, body=None):
        calls.append((method, path))
        if method == "POST":
            if post_error:
                raise RuntimeError("simulated transport failure")
            comments.append(body["body"])
            return {"id": 8}
        if "/files?" in path:
            return [{"filename": "app.py", "patch": patch}]
        count = sum(method == "GET" and "/files?" not in path for method, path in calls)
        return {"state": "open", "head": {"sha": "c" * 40 if stale_after and count >= stale_after else SOURCE}, "base": {"sha": TARGET}}
    return api, comments


def test_high_severity_posts_findings_but_blocks_ci(tmp_path):
    api, posted = fake_api()
    result = review.review_pr("owner/repo", "1", SOURCE, TARGET, tmp_path, api=api, reviewer=lambda _: {
        "summary": "有高风险缺陷", "findings": [{"path": "app.py", "line": 1, "severity": "high", "message": "缺少权限检查"}]})
    assert result["status"] == "blocked" and posted


def test_commit_changed_during_review_does_not_publish_stale_comment(tmp_path):
    api, posted = fake_api(stale_after=3)
    with pytest.raises(RuntimeError, match="changed"):
        review.review_pr("owner/repo", "1", SOURCE, TARGET, tmp_path, api=api,
                         reviewer=lambda _: {"summary": "完成", "findings": []})
    assert not posted
    assert '"status": "failed"' in (tmp_path / "review.json").read_text()


@pytest.mark.parametrize("finding", [
    {"path": "other.py", "line": 1, "severity": "high", "message": "bad"},
    {"path": "app.py", "line": 900, "severity": "high", "message": "bad"},
    {"path": "app.py", "line": True, "severity": "high", "message": "bad"},
    {"path": "app.py", "line": 1, "severity": "unknown", "message": "bad"},
])
def test_fabricated_findings_cannot_be_posted(tmp_path, finding):
    api, posted = fake_api()
    with pytest.raises(ValueError):
        review.review_pr("owner/repo", "1", SOURCE, TARGET, tmp_path, api=api,
                         reviewer=lambda _: {"summary": "完成", "findings": [finding]})
    assert not posted


@pytest.mark.parametrize("patch", ["", "+" * 100_001, "@@ -1 +1 @@\n+sk-" + "x" * 30], ids=["empty", "oversized", "possible-secret"])
def test_missing_oversized_or_secret_patch_is_not_sent_to_model(tmp_path, patch):
    api, posted = fake_api(patch=patch)
    reviewed = []
    with pytest.raises(ValueError):
        review.review_pr("owner/repo", "1", SOURCE, TARGET, tmp_path, api=api,
                         reviewer=lambda files: reviewed.append(files))
    assert not reviewed and not posted


def test_comment_failure_is_not_a_pass_and_error_artifact_does_not_leak_text(tmp_path):
    api, _ = fake_api(post_error=True)
    with pytest.raises(RuntimeError):
        review.review_pr("owner/repo", "1", SOURCE, TARGET, tmp_path, api=api,
                         reviewer=lambda _: {"summary": "完成", "findings": []})
    text = (tmp_path / "review.json").read_text()
    assert '"status": "failed"' in text and "transport failure" not in text
