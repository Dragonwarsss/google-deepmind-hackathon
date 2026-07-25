"""Runtime configuration: state locations, environment parsing, and versioning."""

from __future__ import annotations

from pathlib import Path

import pytest

from local_knowledge.application.config import (
    APPLICATION_NAME,
    ENV_PREFIX,
    IndexNaming,
    RuntimeConfig,
    default_log_directory,
    default_state_directory,
)
from local_knowledge.domain.models import ExtractionLimits


class TestStateLocations:
    def test_state_lives_under_application_support(self) -> None:
        directory = default_state_directory()
        assert directory.parts[-3:] == (
            "Library",
            "Application Support",
            APPLICATION_NAME,
        )

    def test_logs_live_under_the_matching_logs_directory(self) -> None:
        directory = default_log_directory()
        assert directory.parts[-2:] == ("Logs", APPLICATION_NAME)

    def test_the_database_sits_inside_the_state_directory(self, tmp_path: Path) -> None:
        config = RuntimeConfig(state_dir=tmp_path / "state")
        assert config.database_path.parent == tmp_path / "state"
        assert config.database_path.suffix == ".sqlite3"


class TestBounds:
    @pytest.mark.parametrize("port", [0, -1, 70000])
    def test_an_invalid_port_is_rejected(self, port: int) -> None:
        with pytest.raises(ValueError, match="valid TCP port"):
            RuntimeConfig(api_port=port)

    @pytest.mark.parametrize("value", [0, -1])
    def test_a_non_positive_batch_size_is_rejected(self, value: int) -> None:
        with pytest.raises(ValueError, match="embedding_batch_size"):
            RuntimeConfig(embedding_batch_size=value)

    @pytest.mark.parametrize("value", [0, -1])
    def test_a_non_positive_concurrency_is_rejected(self, value: int) -> None:
        with pytest.raises(ValueError, match="index_concurrency"):
            RuntimeConfig(index_concurrency=value)

    def test_a_non_positive_reconcile_interval_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="reconcile_interval_seconds"):
            RuntimeConfig(reconcile_interval_seconds=0)

    def test_a_trailing_slash_is_normalized_away(self) -> None:
        config = RuntimeConfig(ollama_url="http://127.0.0.1:11434/")
        assert config.ollama_url == "http://127.0.0.1:11434"


class TestExtractionLimits:
    def test_documented_defaults(self) -> None:
        limits = ExtractionLimits()
        assert limits.max_file_bytes == 100 * 1024 * 1024
        assert limits.max_seconds > 0
        assert limits.max_xml_depth > 0

    @pytest.mark.parametrize(
        "field",
        [
            "max_file_bytes",
            "max_expanded_bytes",
            "max_archive_members",
            "max_xml_depth",
            "max_blocks",
            "max_pages",
            "max_decoded_characters",
        ],
    )
    def test_every_bound_must_be_positive(self, field: str) -> None:
        with pytest.raises(ValueError, match=field):
            ExtractionLimits(**{field: 0})

    def test_a_non_positive_time_limit_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="max_seconds"):
            ExtractionLimits(max_seconds=0)


class TestResolvedPaths:
    """Provisioning conventions are adopted only when the files really exist."""

    def test_nothing_is_adopted_when_provisioning_has_not_run(
        self, tmp_path: Path
    ) -> None:
        config = RuntimeConfig(state_dir=tmp_path / "state").resolved()
        assert config.tokenizer_dir is None
        assert config.elasticsearch_ca_certs is None

    def test_a_provisioned_tokenizer_directory_is_adopted(self, tmp_path: Path) -> None:
        state = tmp_path / "state"
        (state / "tokenizer").mkdir(parents=True)
        config = RuntimeConfig(state_dir=state).resolved()
        assert config.tokenizer_dir == state / "tokenizer"

    def test_an_installed_ca_certificate_is_adopted(self, tmp_path: Path) -> None:
        state = tmp_path / "state"
        state.mkdir(parents=True)
        (state / "elasticsearch-ca.crt").write_text("pem", encoding="utf-8")
        config = RuntimeConfig(state_dir=state).resolved()
        assert config.elasticsearch_ca_certs == state / "elasticsearch-ca.crt"

    def test_an_explicit_value_is_never_overridden(self, tmp_path: Path) -> None:
        state = tmp_path / "state"
        (state / "tokenizer").mkdir(parents=True)
        (state / "elasticsearch-ca.crt").write_text("pem", encoding="utf-8")
        chosen_dir = tmp_path / "elsewhere"
        chosen_ca = tmp_path / "other-ca.crt"
        config = RuntimeConfig(
            state_dir=state,
            tokenizer_dir=chosen_dir,
            elasticsearch_ca_certs=chosen_ca,
        ).resolved()
        assert config.tokenizer_dir == chosen_dir
        assert config.elasticsearch_ca_certs == chosen_ca

    def test_resolving_twice_is_stable(self, tmp_path: Path) -> None:
        state = tmp_path / "state"
        (state / "tokenizer").mkdir(parents=True)
        once = RuntimeConfig(state_dir=state).resolved()
        assert once.resolved() == once


class TestEnvironment:
    def test_an_empty_environment_yields_the_defaults(self, tmp_path: Path) -> None:
        # An isolated state directory keeps this independent of whether this machine
        # happens to have been provisioned.
        env = {f"{ENV_PREFIX}STATE_DIR": str(tmp_path / "state")}
        assert RuntimeConfig.from_environment(env) == RuntimeConfig(
            state_dir=tmp_path / "state"
        )

    def test_every_documented_variable_is_honored(self, tmp_path: Path) -> None:
        config = RuntimeConfig.from_environment(
            {
                f"{ENV_PREFIX}STATE_DIR": str(tmp_path / "state"),
                f"{ENV_PREFIX}LOG_DIR": str(tmp_path / "logs"),
                f"{ENV_PREFIX}API_HOST": "::1",
                f"{ENV_PREFIX}API_PORT": "9999",
                f"{ENV_PREFIX}ES_URL": "https://localhost:9201",
                f"{ENV_PREFIX}ES_USERNAME": "someone",
                f"{ENV_PREFIX}ES_CA_CERTS": str(tmp_path / "ca.crt"),
                f"{ENV_PREFIX}OLLAMA_URL": "http://127.0.0.1:12345",
                f"{ENV_PREFIX}TOKENIZER_DIR": str(tmp_path / "tokenizer"),
            }
        )
        assert config.state_dir == tmp_path / "state"
        assert config.log_dir == tmp_path / "logs"
        assert config.api_host == "::1"
        assert config.api_port == 9999
        assert config.elasticsearch_url == "https://localhost:9201"
        assert config.elasticsearch_username == "someone"
        assert config.elasticsearch_ca_certs == tmp_path / "ca.crt"
        assert config.ollama_url == "http://127.0.0.1:12345"
        assert config.tokenizer_dir == tmp_path / "tokenizer"

    def test_blank_values_fall_back_to_the_defaults(self, tmp_path: Path) -> None:
        config = RuntimeConfig.from_environment(
            {
                f"{ENV_PREFIX}STATE_DIR": str(tmp_path / "state"),
                f"{ENV_PREFIX}API_HOST": "   ",
                f"{ENV_PREFIX}OLLAMA_URL": "",
            }
        )
        assert config == RuntimeConfig(state_dir=tmp_path / "state")

    def test_a_tilde_in_a_path_is_expanded(self, tmp_path: Path) -> None:
        config = RuntimeConfig.from_environment(
            {
                f"{ENV_PREFIX}STATE_DIR": str(tmp_path / "state"),
                f"{ENV_PREFIX}TOKENIZER_DIR": "~/tokenizer-assets",
            }
        )
        assert config.tokenizer_dir == Path.home() / "tokenizer-assets"

    def test_an_unrelated_variable_is_ignored(self, tmp_path: Path) -> None:
        config = RuntimeConfig.from_environment(
            {"API_HOST": "0.0.0.0", f"{ENV_PREFIX}STATE_DIR": str(tmp_path / "state")}
        )
        assert config == RuntimeConfig(state_dir=tmp_path / "state")


class TestVersionFingerprint:
    def test_the_default_prefix_is_stable(self) -> None:
        assert IndexNaming().prefix == "local-knowledge-chunks"

    def test_a_custom_prefix_flows_through_every_name(self) -> None:
        naming = IndexNaming(prefix="custom-chunks")
        assert naming.read_alias == "custom-chunks"
        assert naming.write_alias == "custom-chunks-write"
        assert naming.physical_index.startswith("custom-chunks-")

    def test_naming_is_deterministic(self) -> None:
        assert IndexNaming().physical_index == IndexNaming().physical_index
