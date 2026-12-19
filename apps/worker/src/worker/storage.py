from pathlib import Path


def resolve_storage_path(storage_dir: Path, key: str) -> Path:
    """Maps a storage key to a path, refusing keys that escape the storage directory."""
    root = storage_dir.resolve()
    target = (root / key).resolve()
    if not target.is_relative_to(root) or target == root:
        raise ValueError(f"Invalid storage key: {key!r}")
    return target
