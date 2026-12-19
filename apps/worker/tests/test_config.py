import logging
from pathlib import Path

import pytest

from worker.config import REPO_ROOT, load_settings, parse_log_level, to_libpq_url

BASE = {"REDIS_URL": "redis://localhost:6379", "DATABASE_URL": "postgresql://u:p@localhost/db"}


def test_reads_settings_from_environment() -> None:
    settings = load_settings({**BASE, "WORKER_CONCURRENCY": "4", "OCR_DPI": "300"})
    assert settings.redis_url == "redis://localhost:6379"
    assert settings.concurrency == 4
    assert settings.ocr_dpi == 300
    assert settings.log_level == logging.INFO


def test_relative_storage_dir_resolves_from_repo_root(tmp_path: Path) -> None:
    assert load_settings(BASE).storage_dir == (REPO_ROOT / "storage").resolve()
    assert load_settings({**BASE, "STORAGE_DIR": str(tmp_path)}).storage_dir == tmp_path


@pytest.mark.parametrize("missing", ["REDIS_URL", "DATABASE_URL"])
def test_requires_connection_urls(missing: str) -> None:
    env = {k: v for k, v in BASE.items() if k != missing}
    with pytest.raises(RuntimeError, match=missing):
        load_settings(env)


def test_strips_prisma_only_query_parameters() -> None:
    url = "postgresql://u:p@localhost:5432/db?schema=public&sslmode=require"
    assert to_libpq_url(url) == "postgresql://u:p@localhost:5432/db?sslmode=require"


@pytest.mark.parametrize(
    ("value", "expected"),
    [("fatal", logging.CRITICAL), ("warn", logging.WARNING), ("trace", logging.DEBUG)],
)
def test_maps_api_log_levels_to_python_levels(value: str, expected: int) -> None:
    assert parse_log_level(value) == expected


def test_silent_suppresses_everything() -> None:
    assert parse_log_level("silent") > logging.CRITICAL


def test_rejects_unknown_log_level() -> None:
    with pytest.raises(RuntimeError, match="LOG_LEVEL"):
        parse_log_level("loud")
