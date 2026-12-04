"""Key hygiene: settings whose names merely look like keys are neither reported nor removed."""
import os

import pytest

from brutal_scholar import doctor, hygiene

SWITCHES = ("HF_HUB_DISABLE_IMPLICIT_TOKEN", "TOKENIZERS_PARALLELISM")


@pytest.fixture
def clean_slate(monkeypatch):
    """Each test starts without the switches and with its own list of scrubbed names."""
    for name in (*SWITCHES, "HF_HUB_DISABLE_TELEMETRY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(hygiene, "SCRUBBED", [])
    return monkeypatch


def test_the_safety_switches_are_not_key_like():
    names = {"HF_HUB_DISABLE_IMPLICIT_TOKEN": "", "TOKENIZERS_PARALLELISM": "", "tokenizers_parallelism": "",
             "MAX_THINKING_TOKENS": "", "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "", "PATH": ""}
    assert hygiene.key_like_names(names) == []


def test_real_looking_keys_are_still_key_like():
    names = ["FOO_API_KEY", "HF_TOKEN", "GITHUB_TOKEN", "DB_PASSWORD", "AWS_SECRET_ACCESS_KEY",
             "OPENREVIEW_USERNAME", "ANTHROPIC_API_KEY",
             # near misses of the allow-list are still reported: it is exact names only
             "HF_HUB_DISABLE_IMPLICIT_TOKEN_2", "MY_TOKENIZERS_PARALLELISM_TOKEN", "HF_TOKEN_PATH"]
    assert hygiene.key_like_names({n: "" for n in names}) == sorted(names)


def test_the_allow_list_is_short_and_every_name_on_it_needs_to_be_there():
    assert len(hygiene._NOT_SECRETS) <= 8
    for name in hygiene._NOT_SECRETS:
        assert name == name.upper()
        assert any(marker in name for marker in hygiene._MARKERS), f"{name} matches no marker: drop it"
        assert name not in hygiene._EXACT


def test_scrub_removes_keys_and_keeps_the_switches(clean_slate):
    clean_slate.setenv("FOO_API_KEY", "planted-secret")
    clean_slate.setenv("TOKENIZERS_PARALLELISM", "true")          # the user's own choice
    dropped = hygiene.scrub()
    assert "FOO_API_KEY" in dropped and "FOO_API_KEY" not in os.environ
    assert not set(SWITCHES) & set(dropped)
    assert os.environ["TOKENIZERS_PARALLELISM"] == "true", "a setting the user chose is kept"
    assert os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] == "1"
    assert "FOO_API_KEY" in hygiene.SCRUBBED and not set(SWITCHES) & set(hygiene.SCRUBBED)


def test_a_second_scrub_does_not_remove_what_the_first_one_set(clean_slate):
    hygiene.scrub()
    assert os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] == "1" and os.environ["TOKENIZERS_PARALLELISM"] == "false"
    dropped = hygiene.scrub()
    assert not set(SWITCHES) & set(dropped) and not set(SWITCHES) & set(hygiene.SCRUBBED)
    assert os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] == "1" and os.environ["TOKENIZERS_PARALLELISM"] == "false"


def test_doctor_does_not_report_the_switches_the_command_sets_itself(clean_slate):
    clean_slate.setenv("FOO_API_KEY", "planted-secret")
    hygiene.scrub()                                   # what the command does before doctor runs
    names = doctor._environ_names()
    assert set(SWITCHES) <= set(names), "they are in the environment"
    checks = {c["id"]: c for c in doctor.check_keys(doctor.Probes(environ_names=lambda: names))}
    detail = checks["key-variables"]["detail"]
    assert "FOO_API_KEY" in detail and "planted-secret" not in detail
    assert "HF_HUB_DISABLE_IMPLICIT_TOKEN" not in detail and "TOKENIZERS_PARALLELISM" not in detail


def test_with_only_the_switches_set_the_key_check_passes():
    checks = {c["id"]: c for c in doctor.check_keys(doctor.Probes(environ_names=lambda: [*SWITCHES, "PATH"]))}
    assert checks["key-variables"]["status"] == "pass"
