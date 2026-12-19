from pathlib import Path

import pytest

from worker.storage import resolve_storage_path


def test_resolves_keys_inside_storage(tmp_path: Path) -> None:
    assert resolve_storage_path(tmp_path, "documents/a.pdf") == tmp_path / "documents" / "a.pdf"


@pytest.mark.parametrize("key", ["../secret.txt", "documents/../../x", ""])
def test_refuses_keys_that_escape_storage(tmp_path: Path, key: str) -> None:
    with pytest.raises(ValueError):
        resolve_storage_path(tmp_path, key)
