import asyncio
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from worker.config import S3Settings


def resolve_storage_path(storage_dir: Path, key: str) -> Path:
    """Maps a storage key to a path, refusing keys that escape the storage directory."""
    root = storage_dir.resolve()
    target = (root / key).resolve()
    if not target.is_relative_to(root) or target == root:
        raise ValueError(f"Invalid storage key: {key!r}")
    return target


def _download_from_s3(s3: S3Settings, key: str, dest: Path) -> None:
    import boto3  # type: ignore[import-not-found]

    kwargs: dict[str, Any] = {"region_name": s3.region}
    if s3.endpoint:
        kwargs["endpoint_url"] = s3.endpoint
    if s3.access_key_id and s3.secret_access_key:
        kwargs["aws_access_key_id"] = s3.access_key_id
        kwargs["aws_secret_access_key"] = s3.secret_access_key

    client = boto3.client("s3", **kwargs)
    client.download_file(s3.bucket, key, str(dest))


@asynccontextmanager
async def open_storage_file(
    storage_dir: Path, key: str, s3: S3Settings | None = None
) -> AsyncIterator[Path]:
    """Yields a readable local Path for a stored document, downloading from S3 if configured."""
    if s3 is None:
        yield resolve_storage_path(storage_dir, key)
        return

    suffix = Path(key).suffix
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        temp_path = Path(tmp.name)
    try:
        await asyncio.to_thread(_download_from_s3, s3, key, temp_path)
        yield temp_path
    finally:
        await asyncio.to_thread(temp_path.unlink, missing_ok=True)
