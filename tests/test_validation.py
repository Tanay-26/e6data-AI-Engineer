"""Input validation. MOCKED — pure functions, no network."""

from __future__ import annotations

import pytest

from src.errors import InputValidationError
from src.planner import MAX_QUESTION_CHARS, validate_question


@pytest.mark.parametrize("bad", ["", "   ", "\n\t  \r", None])
def test_empty_input_rejected(bad):
    with pytest.raises(InputValidationError) as exc:
        validate_question(bad)
    assert exc.value.user_message  # a friendly message, not a stack trace


def test_too_short_rejected():
    with pytest.raises(InputValidationError):
        validate_question("hi")


def test_too_long_rejected():
    with pytest.raises(InputValidationError) as exc:
        validate_question("a" * (MAX_QUESTION_CHARS + 1))
    assert str(MAX_QUESTION_CHARS) in exc.value.user_message


def test_control_characters_are_stripped():
    assert validate_question("What is\x00 Kafka\x07?") == "What is Kafka?"


def test_whitespace_is_collapsed():
    assert validate_question("  What   is\n\nKafka?  ") == "What is Kafka?"


def test_unicode_question_is_accepted():
    assert validate_question("¿Qué es el almacenamiento columnar?").startswith("¿Qué")


def test_exactly_at_limits_is_accepted():
    assert len(validate_question("a" * MAX_QUESTION_CHARS)) == MAX_QUESTION_CHARS
    assert validate_question("abcde") == "abcde"
