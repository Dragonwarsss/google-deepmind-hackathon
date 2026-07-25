"""Provisioning tokenizer assets from a GGUF model blob.

Blob resolution and the reconstruction logic are covered offline against a
synthetic GGUF file written by the test itself. A second class, marked
`integration`, verifies the result against the real local `embeddinggemma` blob.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from local_knowledge.adapters.tokenizer.gemma import GemmaTokenCounter
from local_knowledge.adapters.tokenizer.gguf_assets import (
    OLLAMA_MODEL_MEDIA_TYPE,
    TOKENIZER_FILENAME,
    build_tokenizer_assets,
    locate_ollama_model_blob,
)
from local_knowledge.domain.errors import DependencyUnavailableError

DIGEST = "sha256:" + "ab" * 32


def write_manifest(
    root: Path,
    *,
    model: str = "embeddinggemma",
    tag: str = "latest",
    layers: list[dict[str, object]] | None = None,
) -> Path:
    manifest_dir = root / "manifests" / "registry.ollama.ai" / "library" / model
    manifest_dir.mkdir(parents=True, exist_ok=True)
    path = manifest_dir / tag
    path.write_text(
        json.dumps(
            {
                "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
                "layers": layers
                if layers is not None
                else [{"mediaType": OLLAMA_MODEL_MEDIA_TYPE, "digest": DIGEST}],
            }
        ),
        encoding="utf-8",
    )
    return path


def write_blob(root: Path, digest: str = DIGEST) -> Path:
    blobs = root / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    blob = blobs / digest.replace(":", "-")
    blob.write_bytes(b"placeholder")
    return blob


class TestBlobResolution:
    def test_a_model_resolves_to_its_blob(self, tmp_path: Path) -> None:
        write_manifest(tmp_path)
        blob = write_blob(tmp_path)
        assert locate_ollama_model_blob(models_root=tmp_path) == blob

    def test_an_explicit_tag_is_honored(self, tmp_path: Path) -> None:
        write_manifest(tmp_path, tag="v2")
        write_blob(tmp_path)
        assert locate_ollama_model_blob("embeddinggemma:v2", models_root=tmp_path)

    def test_a_missing_manifest_names_the_pull_command(self, tmp_path: Path) -> None:
        with pytest.raises(DependencyUnavailableError) as caught:
            locate_ollama_model_blob(models_root=tmp_path)
        assert "ollama pull embeddinggemma" in caught.value.public_message

    def test_a_manifest_without_a_model_layer_is_reported(self, tmp_path: Path) -> None:
        write_manifest(
            tmp_path,
            layers=[
                {"mediaType": "application/vnd.ollama.image.license", "digest": "x"}
            ],
        )
        with pytest.raises(DependencyUnavailableError, match="no model layer"):
            locate_ollama_model_blob(models_root=tmp_path)

    def test_a_missing_blob_is_reported(self, tmp_path: Path) -> None:
        write_manifest(tmp_path)
        with pytest.raises(DependencyUnavailableError, match=r"blob .* missing"):
            locate_ollama_model_blob(models_root=tmp_path)

    def test_unreadable_manifest_json_is_reported(self, tmp_path: Path) -> None:
        path = write_manifest(tmp_path)
        path.write_text("{ not json", encoding="utf-8")
        with pytest.raises(DependencyUnavailableError, match="could not be read"):
            locate_ollama_model_blob(models_root=tmp_path)


def build_synthetic_gguf(path: Path, *, with_tokenizer: bool = True) -> Path:
    """Write a minimal GGUF carrying a tiny SentencePiece vocabulary."""
    from gguf import GGUFWriter

    writer = GGUFWriter(str(path), "gemma3")
    if with_tokenizer:
        tokens = ["<pad>", "<eos>", "<bos>", "<unk>", "▁hello", "▁world", "s"]
        writer.add_token_list(tokens)
        writer.add_token_scores([0.0, 0.0, 0.0, 0.0, -1.0, -2.0, -3.0])
        # 3 = CONTROL for the reserved pieces, 1 = NORMAL for real pieces.
        writer.add_token_types([3, 3, 3, 2, 1, 1, 1])
        writer.add_tokenizer_model("llama")
        writer.add_unk_token_id(3)
        writer.add_add_space_prefix(False)
    writer.write_header_to_file()
    writer.write_kv_data_to_file()
    writer.close()
    return path


class TestReconstruction:
    def test_a_synthetic_vocabulary_produces_a_loadable_tokenizer(
        self, tmp_path: Path
    ) -> None:
        blob = build_synthetic_gguf(tmp_path / "tiny.gguf")
        destination = tmp_path / "assets"
        source = build_tokenizer_assets(blob, destination)

        assert source.architecture == "gemma3"
        assert source.vocabulary_size == 7
        assert (destination / TOKENIZER_FILENAME).is_file()
        assert (destination / "tokenizer_config.json").is_file()

        counter = GemmaTokenCounter.from_directory(destination)
        assert counter.count("hello world") == 2

    def test_the_written_tokenizer_is_byte_identical_across_runs(
        self, tmp_path: Path
    ) -> None:
        blob = build_synthetic_gguf(tmp_path / "tiny.gguf")
        first = tmp_path / "a"
        second = tmp_path / "b"
        build_tokenizer_assets(blob, first)
        build_tokenizer_assets(blob, second)
        # Chunk identifiers depend on token counts, so the assets must be stable.
        assert (first / TOKENIZER_FILENAME).read_bytes() == (
            second / TOKENIZER_FILENAME
        ).read_bytes()

    def test_a_model_without_a_vocabulary_is_reported(self, tmp_path: Path) -> None:
        blob = build_synthetic_gguf(tmp_path / "bare.gguf", with_tokenizer=False)
        with pytest.raises(DependencyUnavailableError, match="no embedded tokenizer"):
            build_tokenizer_assets(blob, tmp_path / "assets")

    def test_a_missing_file_is_reported(self, tmp_path: Path) -> None:
        with pytest.raises(DependencyUnavailableError, match="does not exist"):
            build_tokenizer_assets(tmp_path / "absent.gguf", tmp_path / "assets")


@pytest.mark.integration
class TestAgainstTheRealModel:
    """Requires `ollama pull embeddinggemma`. Reads only local files."""

    @pytest.fixture
    def assets(self, tmp_path: Path) -> Path:
        blob = locate_ollama_model_blob()
        build_tokenizer_assets(blob, tmp_path / "assets")
        return tmp_path / "assets"

    def test_the_real_vocabulary_is_the_expected_size(self, tmp_path: Path) -> None:
        source = build_tokenizer_assets(locate_ollama_model_blob(), tmp_path / "assets")
        assert source.architecture == "gemma3"
        # Gemma 3 ships a 262 144-piece vocabulary.
        assert source.vocabulary_size == 262_144

    @pytest.mark.parametrize(
        "text",
        [
            "hello world",
            "Le café était fermé.",
            "日本語のテキストもインデックスされます。",
            "Kubernetes ingress controller rollout",
            "🌍🔍",
            "invoice_reconciliation.PDF",
        ],
    )
    def test_encoding_round_trips(self, assets: Path, text: str) -> None:
        from transformers import AutoTokenizer

        tokenizer = AutoTokenizer.from_pretrained(  # type: ignore[no-untyped-call]
            str(assets), local_files_only=True
        )
        decoded = tokenizer.decode(
            tokenizer.encode(text, add_special_tokens=False),
            skip_special_tokens=True,
        )
        assert decoded.strip() == text.strip()

    def test_counts_are_plausible_and_deterministic(self, assets: Path) -> None:
        counter = GemmaTokenCounter.from_directory(assets)
        text = "The quick brown fox jumps over the lazy dog."
        count = counter.count(text)
        # Subword tokenization sits between word count and character count.
        assert len(text.split()) <= count <= len(text)
        assert counter.count(text) == count

    def test_an_empty_string_costs_nothing(self, assets: Path) -> None:
        assert GemmaTokenCounter.from_directory(assets).count("") == 0

    def test_splitting_respects_the_budget(self, assets: Path) -> None:
        counter = GemmaTokenCounter.from_directory(assets)
        paragraphs = "\n\n".join(
            f"Paragraph {index} with a reasonable amount of prose in it."
            for index in range(40)
        )
        pieces = counter.split(paragraphs, 64)
        assert len(pieces) > 1
        assert all(counter.count(piece) <= 64 for piece in pieces)
