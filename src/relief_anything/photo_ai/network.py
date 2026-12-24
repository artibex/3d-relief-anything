"""The ready-made BiRefNet-lite network: session, input tensor and raw mask.

Usage: ``mask = predict_mask(open_session(model_path, threads), rgb)``. Pre- and
post-processing follow the official BiRefNet inference: bilinear (PIL) resize to
1024 x 1024, values / 255, ImageNet statistics, sigmoid of the output.
onnxruntime is imported only inside open_session.
"""
from __future__ import annotations

from pathlib import Path  # model file

import numpy as np  # tensors
from PIL import Image  # the resize filter the network was trained with

from relief_anything.contracts import ReliefError  # expected failures

NETWORK_PX = 1024  # square input of the general lite model
IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], np.float32)  # per channel
IMAGENET_STD = np.array([0.229, 0.224, 0.225], np.float32)  # per channel
# Texts of onnxruntime and the C++ runtime when an allocation fails.
ALLOCATION_TEXTS = ("bad_alloc", "bad allocation", "failed to allocate")


def run_failure(error: Exception) -> Exception:
    """Translate an exception of onnxruntime.

    Args:
        error: Exception of a load or a run.

    Returns:
        ReliefError("not_enough_memory") for failed allocations, else the error.
    """
    text = str(error).lower()
    if isinstance(error, MemoryError) or any(part in text for part in ALLOCATION_TEXTS):
        return ReliefError("not_enough_memory", "the model run could not allocate")
    # Everything else keeps its type and is handled by the caller.
    return error


def open_session(model_path: Path, threads: int):
    """Load the model for the CPU.

    Args:
        model_path: ONNX file.
        threads: Cores of one operator, 0 lets the runtime choose.

    Returns:
        onnxruntime inference session.

    Raises:
        ReliefError: ai_unavailable or not_enough_memory.
    """
    try:
        import onnxruntime  # optional extra, only needed for a real run
    except ImportError as error:
        raise ReliefError("ai_unavailable", "onnxruntime is not installed") from error
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1  # one graph at a time
    # The arena would keep gigabytes reserved after the run.
    options.enable_cpu_mem_arena = False
    # Measured on this model, same mask and no slower: the run peaks at 6.0 GB
    # like this and at 6.8 GB with the graph optimisation of the defaults.
    options.graph_optimization_level = (
        onnxruntime.GraphOptimizationLevel.ORT_DISABLE_ALL
    )
    options.enable_mem_pattern = False
    try:
        return onnxruntime.InferenceSession(
            str(model_path), options, providers=["CPUExecutionProvider"]
        )
    except Exception as error:  # onnxruntime has its own exception types
        failure = run_failure(error)
        if isinstance(failure, ReliefError):
            raise failure from error
        # A damaged or foreign file means the feature cannot be used.
        raise ReliefError("ai_unavailable", "the model cannot be loaded") from error


def input_tensor(rgb: np.ndarray) -> np.ndarray:
    """Resize and normalise an image as the official inference does.

    Args:
        rgb: Image (H, W, 3) uint8.

    Returns:
        Float32 tensor (1, 3, 1024, 1024).
    """
    square = Image.fromarray(rgb).resize(
        (NETWORK_PX, NETWORK_PX), Image.Resampling.BILINEAR
    )
    scaled = np.asarray(square, np.float32) / 255.0
    normalised = (scaled - IMAGENET_MEAN) / IMAGENET_STD
    # The network wants channels first and a batch axis.
    return np.ascontiguousarray(normalised.transpose(2, 0, 1)[None], np.float32)


def predict_mask(session, rgb: np.ndarray) -> np.ndarray:
    """Run the network and bring its mask back to the size of the image.

    Args:
        session: Result of open_session (or a test double).
        rgb: Image (H, W, 3) uint8.

    Returns:
        Float32 (H, W) 0..1, 1 is subject.

    Raises:
        ReliefError: not_enough_memory.
    """
    feed = {session.get_inputs()[0].name: input_tensor(rgb)}
    try:
        logits = session.run(None, feed)[0][0, 0]
    except Exception as error:  # onnxruntime has its own exception types
        raise run_failure(error) from error
    # The network delivers logits; large values are clipped before exp.
    mask = 1.0 / (1.0 + np.exp(-np.clip(logits, -50.0, 50.0)))
    size = (rgb.shape[1], rgb.shape[0])
    full = Image.fromarray(mask.astype(np.float32)).resize(
        size, Image.Resampling.BICUBIC
    )
    # The cubic filter may overshoot slightly.
    return np.clip(np.asarray(full, np.float32), 0.0, 1.0)
