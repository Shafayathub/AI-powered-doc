import logging

import pytest

from worker.config import load_settings, parse_log_level


def test_reads_settings_from_environment() -> None:
    settings = load_settings({"REDIS_URL": "redis://localhost:6379", "WORKER_CONCURRENCY": "4"})
    assert settings.redis_url == "redis://localhost:6379"
    assert settings.concurrency == 4
    assert settings.log_level == logging.INFO


def test_requires_redis_url() -> None:
    with pytest.raises(RuntimeError, match="REDIS_URL"):
        load_settings({})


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
