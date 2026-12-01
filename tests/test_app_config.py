#!/usr/bin/env python3
"""Tests for `autoWordle.app.schemas.AppConfig` validation."""

# ==================================================================================================
import json
import pathlib

import pytest
from pydantic import ValidationError

from autoWordle.app import schemas

# ==================================================================================================

#: The repository's own `config.json`, which must keep validating.
REPO_CONFIG = pathlib.Path(__file__).parents[1] / "config.json"
#: Minimal valid configuration (every required key, nothing optional).
BASE_CONFIG = {
    "service_id": "wordle",
    "logging_level": "INFO",
    "data_folder": "data/",
    "MAX_SESSIONS": 5,
    "SESSION_TTL_SECONDS": 1800,
}


def test_word_length_range_defaults() -> None:
    """Without the keys, word lengths 4 to 8 are accepted."""
    conf = schemas.AppConfig.model_validate(BASE_CONFIG)

    assert (conf.min_word_length, conf.max_word_length) == (4, 8)


def test_inverted_word_length_range_is_rejected() -> None:
    """`min_word_length` above `max_word_length` is a configuration error."""
    with pytest.raises(ValidationError, match="min_word_length"):
        _ = schemas.AppConfig.model_validate(
            {**BASE_CONFIG, "min_word_length": 7, "max_word_length": 6}
        )


def test_default_word_length_outside_the_range_is_rejected() -> None:
    """A length built at startup must be one the API accepts."""
    with pytest.raises(ValidationError, match="default_word_lengths"):
        _ = schemas.AppConfig.model_validate({**BASE_CONFIG, "default_word_lengths": [9]})


def test_word_length_beyond_the_solver_limit_is_rejected() -> None:
    """The solver's int32 pattern codes cap the configurable length at 19."""
    with pytest.raises(ValidationError):
        _ = schemas.AppConfig.model_validate({**BASE_CONFIG, "max_word_length": 20})


def test_unknown_key_is_rejected() -> None:
    """A misspelled key fails loudly instead of silently keeping the default."""
    with pytest.raises(ValidationError):
        _ = schemas.AppConfig.model_validate({**BASE_CONFIG, "max_word_lenght": 6})


def test_unknown_logging_level_is_rejected() -> None:
    """Only the standard level names are accepted."""
    with pytest.raises(ValidationError):
        _ = schemas.AppConfig.model_validate({**BASE_CONFIG, "logging_level": "VERBOSE"})


def test_allows_is_inclusive() -> None:
    """Both ends of the range are allowed, nothing outside it."""
    conf = schemas.AppConfig.model_validate(BASE_CONFIG)

    assert [conf.allows(length) for length in (3, 4, 8, 9)] == [False, True, True, False]


def test_repository_config_validates() -> None:
    """The shipped `config.json` uses only known keys, with the owner's limits."""
    conf = schemas.AppConfig.model_validate(json.loads(REPO_CONFIG.read_text(encoding="utf-8")))

    assert conf.max_sessions == 200
    assert conf.client_ip_header == "CF-Connecting-IP"
