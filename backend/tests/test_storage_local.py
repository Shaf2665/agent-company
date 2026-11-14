# Local-folder storage used when no EMERGENT_LLM_KEY is set. Run: python -m pytest tests/test_storage_local.py -n 0
import pytest
import storage


def test_local_roundtrip(tmp_path, monkeypatch):
    monkeypatch.delenv("EMERGENT_LLM_KEY", raising=False)
    monkeypatch.setenv("AGENTOS_DATA_DIR", str(tmp_path))
    assert storage.init_storage() is None
    path = "agentos/projects/p/f/v1.md"
    assert storage._put(path, b"hi", "text/markdown") == {"path": path, "size": 2}
    assert storage._get(path) == (b"hi", "text/markdown")
    with pytest.raises(ValueError):
        storage._put("../x", b"no", "text/plain")
