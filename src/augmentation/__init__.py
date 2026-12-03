"""Deterministic scan-degradation augmentations.

``AUGMENTATIONS`` maps a condition name to its function. All functions share the
signature ``fn(image, rng, severity) -> (image, params)``.
"""
from . import faded_print, rotation, show_through, spine_skew, standard, wrinkle
from .common import AugmentationResult, derive_seed, make_preview, run_augmentation, save_result

# Conditions this project adds on top of the dataset (spec: wrinkled, show-through,
# book-spine skew, faded print; plus a larger-angle rotation).
PROJECT_AUGMENTATIONS = {
    wrinkle.CONDITION: wrinkle.apply,
    show_through.CONDITION: show_through.apply,
    spine_skew.CONDITION: spine_skew.apply,
    faded_print.CONDITION: faded_print.apply,
    rotation.CONDITION: rotation.apply,
}

# Dataset-style conditions re-implemented for synthetic masters.
STANDARD_AUGMENTATIONS = {
    "blur": standard.blur,
    "skew": standard.skew,
    "photocopy": standard.photocopy,
    "low_light": standard.low_light,
    "fax": standard.fax,
}

AUGMENTATIONS = {**STANDARD_AUGMENTATIONS, **PROJECT_AUGMENTATIONS}

DEFAULT_SEVERITY = {
    "wrinkled": 0.65, "show_through": 0.6, "spine_skew": 0.6, "faded_print": 0.6, "rotation": 0.6,
    "blur": 0.6, "skew": 0.6, "photocopy": 0.6, "low_light": 0.6, "fax": 0.6,
}

__all__ = [
    "AUGMENTATIONS", "PROJECT_AUGMENTATIONS", "STANDARD_AUGMENTATIONS", "DEFAULT_SEVERITY",
    "AugmentationResult", "derive_seed", "make_preview", "run_augmentation", "save_result",
]
