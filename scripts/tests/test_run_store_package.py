"""The source/static distribution must contain its canonical run schema."""
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_project
from smoke_service import unpack_verified


def test_run_storage_works_from_built_zip_without_repository_docs(tmp_path):
    root = Path(__file__).resolve().parents[2]
    result = build_project.run(root=root, output=tmp_path / 'build')
    package = tmp_path / 'package'
    package.mkdir()
    unpack_verified(result['archive'], package)
    assert not (package / 'docs').exists()
    code = '''
from cs_framework.domain.runs import RunScope, RunRequest
from cs_framework.persistence.run_store import SqliteRunStore
scope = RunScope('project', 'assistant', 'user', 'conversation')
store = SqliteRunStore('runtime.sqlite3')
run, created = store.create(scope, RunRequest('hello', 'builtin'), 'key')
assert created
assert SqliteRunStore('runtime.sqlite3').get(scope, run.id) == run
assert store.events(scope, run.id)[0].event_type == 'run.created'
'''
    checked = subprocess.run([sys.executable, '-c', code], cwd=tmp_path,
                             env=dict(os.environ, PYTHONPATH=str(package / 'backend/src'), PYTHONUTF8='1'),
                             capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert checked.returncode == 0, checked.stdout + checked.stderr
