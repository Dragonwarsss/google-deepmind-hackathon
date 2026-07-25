"""Build `embeddinggemma` tokenizer assets from the model Ollama already holds.

Chunk sizes must be measured in the same tokens the embedding model consumes, so a
tokenizer is mandatory. The obvious source, the Hugging Face repository, is gated
behind licence acceptance and needs credentials.

Ollama has already downloaded the model, and its GGUF blob embeds the complete
SentencePiece vocabulary with scores and token types. Reading the tokenizer from
that blob is not a workaround but the stronger option: the tokenizer and the
vectors then provably come from one artefact, so they cannot drift apart the way a
separately downloaded copy can. It also keeps provisioning entirely offline.

`gguf` is an optional dependency, needed only for this one-off provisioning step.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from local_knowledge.application.logging import get_logger, log_event
from local_knowledge.domain.errors import DependencyUnavailableError

_LOGGER = get_logger("tokenizer.gguf")

OLLAMA_MODEL_MEDIA_TYPE: Final = "application/vnd.ollama.image.model"
DEFAULT_OLLAMA_ROOT: Final = Path.home() / ".ollama" / "models"
TOKENIZER_FILENAME: Final = "tokenizer.json"

# SentencePiece piece types as encoded in GGUF metadata.
_TYPE_UNKNOWN: Final = 2
_TYPE_CONTROL: Final = 3
_TYPE_USER_DEFINED: Final = 4

# The word-boundary marker SentencePiece substitutes for a space.
_SPACE_MARKER: Final = "▁"


@dataclass(frozen=True, slots=True)
class TokenizerSource:
    """Where the vocabulary came from, recorded so a rebuild is auditable."""

    gguf_path: Path
    architecture: str
    vocabulary_size: int


def locate_ollama_model_blob(
    model: str = "embeddinggemma",
    *,
    models_root: Path | None = None,
    registry: str = "registry.ollama.ai",
    namespace: str = "library",
) -> Path:
    """Resolve a model name to its GGUF blob by reading Ollama's manifest.

    The manifest is parsed rather than shelling out to the `ollama` binary, so this
    works without Ollama on the PATH and stays testable against a fixture tree.
    """
    root = models_root or DEFAULT_OLLAMA_ROOT
    name, _, tag = model.partition(":")
    manifest_path = root / "manifests" / registry / namespace / name / (tag or "latest")
    if not manifest_path.is_file():
        raise DependencyUnavailableError(
            f"Ollama has no manifest for {model}. Run: ollama pull {name}"
        )
    try:
        manifest: Any = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise DependencyUnavailableError(
            f"The Ollama manifest for {model} could not be read"
        ) from error

    layers = manifest.get("layers", []) if isinstance(manifest, dict) else []
    digests = [
        str(layer.get("digest", ""))
        for layer in layers
        if isinstance(layer, dict) and layer.get("mediaType") == OLLAMA_MODEL_MEDIA_TYPE
    ]
    if not digests:
        raise DependencyUnavailableError(
            f"The Ollama manifest for {model} declares no model layer"
        )
    blob = root / "blobs" / digests[0].replace(":", "-")
    if not blob.is_file():
        raise DependencyUnavailableError(
            f"The Ollama model blob for {model} is missing. Run: ollama pull {name}"
        )
    return blob


def _scalar(fields: dict[str, Any], key: str) -> Any | None:
    field = fields.get(key)
    if field is None:
        return None
    return field.parts[field.data[0]]


def build_tokenizer_assets(gguf_path: Path, destination: Path) -> TokenizerSource:
    """Write a `tokenizer.json` reconstructed from `gguf_path` into `destination`.

    The result is a SentencePiece Unigram tokenizer with byte fallback, which is
    what Gemma uses. Determinism matters here beyond correctness: token counts feed
    chunk boundaries, and chunk boundaries feed chunk identifiers.
    """
    try:
        from gguf import GGUFReader
    except ImportError as error:
        raise DependencyUnavailableError(
            "Reading tokenizer assets needs the optional 'gguf' package. "
            'Install it with: uv pip install -e ".[tokenizer]"'
        ) from error
    try:
        from tokenizers import Tokenizer, decoders, normalizers
        from tokenizers.models import Unigram
    except ImportError as error:  # pragma: no cover - shipped with transformers
        raise DependencyUnavailableError(
            "Reading tokenizer assets needs the 'tokenizers' package"
        ) from error

    if not gguf_path.is_file():
        raise DependencyUnavailableError("The model file does not exist")

    reader = GGUFReader(gguf_path)
    fields = reader.fields

    for required in (
        "tokenizer.ggml.tokens",
        "tokenizer.ggml.scores",
        "tokenizer.ggml.token_type",
    ):
        if required not in fields:
            raise DependencyUnavailableError(
                "This model file carries no embedded tokenizer vocabulary"
            )

    token_field = fields["tokenizer.ggml.tokens"]
    score_field = fields["tokenizer.ggml.scores"]
    type_field = fields["tokenizer.ggml.token_type"]

    tokens = [
        bytes(token_field.parts[index]).decode("utf-8", "replace")
        for index in token_field.data
    ]
    scores = [float(score_field.parts[index][0]) for index in score_field.data]
    types = [int(type_field.parts[index][0]) for index in type_field.data]
    if not (len(tokens) == len(scores) == len(types)):
        raise DependencyUnavailableError(
            "The embedded tokenizer vocabulary is inconsistent"
        )

    unknown_id = _scalar(fields, "tokenizer.ggml.unknown_token_id")
    unknown_index = int(unknown_id[0]) if unknown_id is not None else _TYPE_UNKNOWN
    prepend_space_raw = _scalar(fields, "tokenizer.ggml.add_space_prefix")
    prepend_space = (
        bool(prepend_space_raw[0]) if prepend_space_raw is not None else False
    )

    tokenizer = Tokenizer(
        Unigram(
            list(zip(tokens, scores, strict=True)),
            unk_id=unknown_index,
            byte_fallback=True,
        )
    )
    # SentencePiece encodes word boundaries as a marker rather than a space. Whether
    # a leading marker is added is model-specific and is read from the file.
    normalizer_steps: list[Any] = []
    if prepend_space:
        normalizer_steps.append(normalizers.Prepend(_SPACE_MARKER))
    normalizer_steps.append(normalizers.Replace(" ", _SPACE_MARKER))
    tokenizer.normalizer = normalizers.Sequence(normalizer_steps)
    tokenizer.decoder = decoders.Sequence(
        [
            decoders.Replace(_SPACE_MARKER, " "),
            decoders.ByteFallback(),
            decoders.Fuse(),
        ]
    )
    special = [
        tokens[index]
        for index, kind in enumerate(types)
        if kind in {_TYPE_CONTROL, _TYPE_USER_DEFINED}
    ]
    if special:
        tokenizer.add_special_tokens(special)

    architecture_raw = _scalar(fields, "general.architecture")
    architecture = (
        bytes(architecture_raw).decode("utf-8", "replace")
        if architecture_raw is not None
        else "unknown"
    )

    destination.mkdir(parents=True, exist_ok=True)
    tokenizer.save(str(destination / TOKENIZER_FILENAME))
    # A plain tokenizer_config.json lets AutoTokenizer load the directory without
    # reaching for a model repository.
    (destination / "tokenizer_config.json").write_text(
        json.dumps(
            {
                "tokenizer_class": "PreTrainedTokenizerFast",
                "model_max_length": 2048,
                "clean_up_tokenization_spaces": False,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    log_event(
        _LOGGER,
        20,
        "tokenizer_assets_written",
        version=architecture,
        token_count=len(tokens),
    )
    return TokenizerSource(
        gguf_path=gguf_path,
        architecture=architecture,
        vocabulary_size=len(tokens),
    )
