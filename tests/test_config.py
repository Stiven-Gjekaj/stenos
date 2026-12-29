"""Tests for environment parsing and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from stenos.config import (
    BACKEND_AUTO,
    BACKEND_FASTER_WHISPER,
    BACKEND_MLX,
    Config,
    ConfigError,
    load_config,
    update_env_file,
)

MINIMAL_ENV = {"DISCORD_TOKEN": "token-value"}


def test_token_is_required() -> None:
    with pytest.raises(ConfigError, match="DISCORD_TOKEN"):
        load_config({})


def test_blank_token_is_treated_as_missing() -> None:
    with pytest.raises(ConfigError, match="DISCORD_TOKEN"):
        load_config({"DISCORD_TOKEN": "   "})


def test_defaults_match_the_documented_values() -> None:
    config = load_config(MINIMAL_ENV)

    assert config.discord_token == "token-value"
    assert config.guild_id is None
    assert config.whisper_backend == BACKEND_AUTO
    assert config.whisper_model == "small"
    assert config.language is None
    assert config.segment_gap == pytest.approx(0.4)
    assert config.min_segment == pytest.approx(0.3)
    assert config.keep_audio is False
    assert config.output_dir == Path("transcripts")


def test_a_desktop_locale_in_the_environment_does_not_replace_the_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # GNU gettext uses LANGUAGE for the language of menus and messages, and
    # some Linux desktops set it to a value such as en_US:en. load_dotenv
    # does not replace a variable that is already in the environment, so the
    # desktop value used to win over the file and stop the transcription.
    (tmp_path / ".env").write_text(
        "DISCORD_TOKEN=token-value\nLANGUAGE=sq\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LANGUAGE", "en_US:en")
    forget(monkeypatch, "DISCORD_TOKEN")

    assert load_config().language == "sq"


def test_a_desktop_locale_with_no_file_value_means_auto(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / ".env").write_text("DISCORD_TOKEN=token-value\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LANGUAGE", "en_US:en")
    forget(monkeypatch, "DISCORD_TOKEN")

    assert load_config().language is None


def test_a_language_code_in_the_environment_still_works(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / ".env").write_text(
        "DISCORD_TOKEN=token-value\nLANGUAGE=en\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LANGUAGE", "sq")
    forget(monkeypatch, "DISCORD_TOKEN")

    assert load_config().language == "sq"


def test_a_locale_in_the_file_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / ".env").write_text(
        "DISCORD_TOKEN=token-value\nLANGUAGE=en_US\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    forget(monkeypatch, "LANGUAGE")
    forget(monkeypatch, "DISCORD_TOKEN")

    with pytest.raises(ConfigError, match="LANGUAGE"):
        load_config()


def test_values_are_read_from_the_mapping() -> None:
    config = load_config(
        {
            "DISCORD_TOKEN": "abc",
            "GUILD_ID": "1234567890",
            "WHISPER_BACKEND": "faster-whisper",
            "WHISPER_MODEL": "medium",
            "LANGUAGE": "sq",
            "SEGMENT_GAP": "0.75",
            "MIN_SEGMENT": "0.5",
            "KEEP_AUDIO": "true",
        }
    )

    assert config.guild_id == 1234567890
    assert config.whisper_backend == BACKEND_FASTER_WHISPER
    assert config.whisper_model == "medium"
    assert config.language == "sq"
    assert config.segment_gap == pytest.approx(0.75)
    assert config.min_segment == pytest.approx(0.5)
    assert config.keep_audio is True


def test_language_auto_becomes_none() -> None:
    assert load_config({**MINIMAL_ENV, "LANGUAGE": "auto"}).language is None
    assert load_config({**MINIMAL_ENV, "LANGUAGE": "AUTO"}).language is None
    assert load_config({**MINIMAL_ENV, "LANGUAGE": ""}).language is None


def test_language_is_normalised_to_lower_case() -> None:
    assert load_config({**MINIMAL_ENV, "LANGUAGE": "EN"}).language == "en"


@pytest.mark.parametrize("value", ["true", "TRUE", "1", "yes", "on"])
def test_truthy_boolean_spellings(value: str) -> None:
    assert load_config({**MINIMAL_ENV, "KEEP_AUDIO": value}).keep_audio is True


@pytest.mark.parametrize("value", ["false", "FALSE", "0", "no", "off"])
def test_falsy_boolean_spellings(value: str) -> None:
    assert load_config({**MINIMAL_ENV, "KEEP_AUDIO": value}).keep_audio is False


def test_invalid_boolean_is_rejected() -> None:
    with pytest.raises(ConfigError, match="KEEP_AUDIO"):
        load_config({**MINIMAL_ENV, "KEEP_AUDIO": "maybe"})


def test_invalid_guild_id_is_rejected() -> None:
    with pytest.raises(ConfigError, match="GUILD_ID"):
        load_config({**MINIMAL_ENV, "GUILD_ID": "not-a-number"})


def test_invalid_float_is_rejected() -> None:
    with pytest.raises(ConfigError, match="SEGMENT_GAP"):
        load_config({**MINIMAL_ENV, "SEGMENT_GAP": "soon"})


def test_negative_gap_is_rejected() -> None:
    with pytest.raises(ConfigError, match="at least"):
        load_config({**MINIMAL_ENV, "SEGMENT_GAP": "-1"})


def test_unknown_backend_is_rejected() -> None:
    with pytest.raises(ConfigError, match="WHISPER_BACKEND"):
        load_config({**MINIMAL_ENV, "WHISPER_BACKEND": "vosk"})


def test_backend_underscore_alias_is_accepted() -> None:
    config = load_config({**MINIMAL_ENV, "WHISPER_BACKEND": "faster_whisper"})
    assert config.whisper_backend == BACKEND_FASTER_WHISPER


def test_backend_is_case_insensitive() -> None:
    assert load_config({**MINIMAL_ENV, "WHISPER_BACKEND": "MLX"}).whisper_backend == BACKEND_MLX


def test_blank_optional_values_fall_back_to_defaults() -> None:
    config = load_config(
        {
            "DISCORD_TOKEN": "abc",
            "GUILD_ID": "",
            "WHISPER_MODEL": "",
            "SEGMENT_GAP": "",
        }
    )

    assert config.guild_id is None
    assert config.whisper_model == "small"
    assert config.segment_gap == pytest.approx(0.4)


def test_config_is_immutable() -> None:
    config = load_config(MINIMAL_ENV)
    with pytest.raises((AttributeError, TypeError)):
        config.whisper_model = "large-v3"  # type: ignore[misc]


def test_config_can_be_constructed_directly(tmp_path: Path) -> None:
    config = Config(discord_token="abc", output_dir=tmp_path)
    assert config.output_dir == tmp_path
    assert config.whisper_backend == BACKEND_AUTO


def test_the_segment_and_buffer_limits_have_defaults() -> None:
    config = load_config(MINIMAL_ENV)

    assert config.max_segment == pytest.approx(30.0)
    assert config.max_buffer_mb == pytest.approx(1024.0)


def test_the_segment_and_buffer_limits_are_read_from_the_environment() -> None:
    config = load_config(MINIMAL_ENV | {"MAX_SEGMENT": "12.5", "MAX_BUFFER_MB": "256"})

    assert config.max_segment == pytest.approx(12.5)
    assert config.max_buffer_mb == pytest.approx(256.0)


def test_a_zero_buffer_limit_is_accepted_as_no_limit() -> None:
    # A host with the memory for it, and a reason to use it.
    assert load_config(MINIMAL_ENV | {"MAX_BUFFER_MB": "0"}).max_buffer_mb == 0.0


def test_the_disconnect_grace_has_a_default_and_is_read_from_the_environment() -> None:
    assert load_config(MINIMAL_ENV).disconnect_grace == pytest.approx(60.0)
    assert load_config(MINIMAL_ENV | {"DISCONNECT_GRACE": "15"}).disconnect_grace == pytest.approx(
        15.0
    )


def test_a_zero_disconnect_grace_is_accepted_as_waiting_forever() -> None:
    assert load_config(MINIMAL_ENV | {"DISCONNECT_GRACE": "0"}).disconnect_grace == 0.0


def test_a_segment_length_of_zero_is_rejected() -> None:
    # It would close a segment on every packet, and each one would then be
    # discarded for being shorter than the minimum.
    with pytest.raises(ConfigError, match="MAX_SEGMENT"):
        load_config(MINIMAL_ENV | {"MAX_SEGMENT": "0"})


def test_the_output_directory_defaults_and_is_read_from_the_environment() -> None:
    # The field existed and was plumbed through the whole pipeline, and nothing
    # ever read it from anywhere, so the only way to move transcripts off the
    # default was to edit the source.
    assert load_config(MINIMAL_ENV).output_dir == Path("transcripts")
    assert load_config(MINIMAL_ENV | {"OUTPUT_DIR": "calls"}).output_dir == Path("calls")


def test_a_leading_tilde_in_the_output_directory_is_expanded() -> None:
    # Otherwise a literal directory named "~" appears in the working directory,
    # which is never what anybody meant.
    expanded = load_config(MINIMAL_ENV | {"OUTPUT_DIR": "~/calls"}).output_dir

    assert not str(expanded).startswith("~")
    assert expanded == Path.home() / "calls"


@pytest.mark.parametrize("key", ["SEGMENT_GAP", "MIN_SEGMENT", "MAX_SEGMENT", "MAX_BUFFER_MB"])
@pytest.mark.parametrize("value", ["nan", "NaN", "inf", "-inf", "1e400"])
def test_a_setting_that_is_not_a_finite_number_is_refused(key: str, value: str) -> None:
    # Every comparison against a NaN is false, so it satisfies any bound
    # written as one and passes validation while meaning nothing. A NaN buffer
    # limit then reaches int() on the watchdog loop and raises there, once
    # every check, and a NaN threshold is never exceeded so nothing it guards
    # ever fires. An infinity passes the bound honestly and means the same.
    with pytest.raises(ConfigError, match="finite"):
        load_config(MINIMAL_ENV | {key: value})


def test_the_disconnect_grace_is_refused_the_same_way() -> None:
    with pytest.raises(ConfigError, match="finite"):
        load_config(MINIMAL_ENV | {"DISCONNECT_GRACE": "nan"})


def forget(monkeypatch: pytest.MonkeyPatch, *keys: str) -> None:
    """Remove settings from the environment, and put them back after the test.

    load_dotenv writes into os.environ. A plain delenv of a key that is not
    set records nothing to undo, so a value that load_dotenv wrote stayed for
    the tests after this one.
    """
    for key in keys:
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)


def test_the_env_file_comes_from_the_working_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    forget(monkeypatch, "DISCORD_TOKEN")
    (tmp_path / ".env").write_text(
        "DISCORD_TOKEN=from-the-working-directory\n", encoding="utf-8"
    )

    assert load_config().discord_token == "from-the-working-directory"


def test_no_env_file_in_the_working_directory_means_no_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The source checkout can have a .env file of its own. A run from another
    # directory must not read it.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DISCORD_TOKEN", raising=False)

    with pytest.raises(ConfigError):
        load_config()


# update_env_file writes the settings that the window saves.


def test_a_set_value_is_replaced_and_the_comments_stay(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("# The model.\nWHISPER_MODEL=small\nLANGUAGE=auto\n", encoding="utf-8")

    update_env_file(env, {"WHISPER_MODEL": "medium"})

    assert env.read_text(encoding="utf-8") == "# The model.\nWHISPER_MODEL=medium\nLANGUAGE=auto\n"


def test_a_line_with_spaces_or_export_is_still_the_setting(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("WHISPER_MODEL = small\nexport LANGUAGE=en\n", encoding="utf-8")

    update_env_file(env, {"WHISPER_MODEL": "base", "LANGUAGE": "sq"})

    assert env.read_text(encoding="utf-8") == "WHISPER_MODEL=base\nLANGUAGE=sq\n"


def test_a_commented_setting_becomes_the_setting(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("# Path to libopus.\n# OPUS_LIBRARY_PATH=\n", encoding="utf-8")

    update_env_file(env, {"OPUS_LIBRARY_PATH": "/opt/opus.dylib"})

    assert (
        env.read_text(encoding="utf-8") == "# Path to libopus.\nOPUS_LIBRARY_PATH=/opt/opus.dylib\n"
    )


def test_a_new_setting_goes_at_the_end_of_a_new_file(tmp_path: Path) -> None:
    env = tmp_path / "config" / ".env"

    update_env_file(env, {"KEEP_AUDIO": "true"})

    assert env.read_text(encoding="utf-8") == "KEEP_AUDIO=true\n"


def test_a_value_with_spaces_and_quotes_reads_back_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = tmp_path / ".env"
    folder = 'C:\\Users\\Alpha\\My "calls"'
    update_env_file(env, {"DISCORD_TOKEN": "abc", "OUTPUT_DIR": folder})
    monkeypatch.chdir(tmp_path)
    forget(monkeypatch, "DISCORD_TOKEN", "OUTPUT_DIR")

    assert load_config().output_dir == Path(folder)


def test_the_extra_formats_are_read_in_a_fixed_order() -> None:
    config = load_config(
        {"DISCORD_TOKEN": "x", "OUTPUT_FORMATS": " MD, .srt ,txt, json,srt"}, use_dotenv=False
    )

    assert config.output_formats == ("srt", "md")


def test_an_unknown_format_names_the_setting() -> None:
    with pytest.raises(ConfigError, match="OUTPUT_FORMATS"):
        load_config({"DISCORD_TOKEN": "x", "OUTPUT_FORMATS": "srt,docx"}, use_dotenv=False)
