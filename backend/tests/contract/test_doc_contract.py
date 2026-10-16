"""元数据契约（《v3》§1.4）。"""

from __future__ import annotations

import pytest

from cs_framework.compat.lc import Document
from cs_framework.contracts import DocContractError, assert_doc_contract


def test_accepts_full_metadata():
    d = Document(page_content="x", metadata={"doc_id": "a#0", "source": "a.md", "chunk_index": 0})
    assert assert_doc_contract(d) is d


@pytest.mark.parametrize("missing", ["doc_id", "source", "chunk_index"])
def test_rejects_missing_required_field(missing):
    md = {"doc_id": "a#0", "source": "a.md", "chunk_index": 0}
    md.pop(missing)
    with pytest.raises(DocContractError) as e:
        assert_doc_contract(Document(page_content="x", metadata=md))
    assert missing in str(e.value)


def test_rejects_empty_metadata():
    with pytest.raises(DocContractError):
        assert_doc_contract(Document(page_content="x"))


def test_chunk_index_zero_is_not_treated_as_missing():
    d = Document(page_content="x", metadata={"doc_id": "a#0", "source": "a.md", "chunk_index": 0})
    assert_doc_contract(d)
