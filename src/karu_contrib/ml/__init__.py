"""karu-ml: bounded model serving, micro-batching, and safe artifact staging for Karu."""

from __future__ import annotations

from karu_contrib.ml.artifacts import (
    DEFAULT_MAX_ARTIFACT_BYTES,
    StagedArtifact,
    stage_artifact,
    verify_onnx_external_data_paths,
)
from karu_contrib.ml.batcher import MicroBatcher
from karu_contrib.ml.errors import (
    ArtifactVerificationError,
    InferenceOutputMismatchError,
    MLError,
    ModelNotFoundError,
    ModelNotReadyError,
    ModelOverloadedError,
)
from karu_contrib.ml.package import MLPackage
from karu_contrib.ml.pool import InferencePool
from karu_contrib.ml.registry import (
    LoadMode,
    MLModels,
    ModelLease,
    ModelRegistry,
    ModelSpec,
    ModelStatus,
    ReadinessStatus,
)
from karu_contrib.ml.testing import MLFake, RecordedPrediction, fake_ml

__version__ = "0.0.11"

__all__ = [
    "DEFAULT_MAX_ARTIFACT_BYTES",
    "ArtifactVerificationError",
    "InferenceOutputMismatchError",
    "InferencePool",
    "LoadMode",
    "MLError",
    "MLFake",
    "MLModels",
    "MLPackage",
    "MicroBatcher",
    "ModelLease",
    "ModelNotFoundError",
    "ModelNotReadyError",
    "ModelOverloadedError",
    "ModelRegistry",
    "ModelSpec",
    "ModelStatus",
    "ReadinessStatus",
    "RecordedPrediction",
    "StagedArtifact",
    "__version__",
    "fake_ml",
    "stage_artifact",
    "verify_onnx_external_data_paths",
]
