import json

import numpy as np
import pytest

from src.augmentation import AUGMENTATIONS, PROJECT_AUGMENTATIONS, derive_seed, run_augmentation, save_result
from tests.conftest import text_page


@pytest.fixture(scope="module")
def page():
    return text_page(["SAMPLE BANK LETTER", "Account Number: 1234-5678", "Closing Balance: $4,800.95",
                      "Thank you for banking with us."] * 3)


@pytest.mark.parametrize("cond", sorted(AUGMENTATIONS))
def test_deterministic_and_preserves_master(page, cond):
    before = np.asarray(page).copy()
    a = run_augmentation(AUGMENTATIONS[cond], cond, page, "BANK_001", 12345, 0.65)
    b = run_augmentation(AUGMENTATIONS[cond], cond, page, "BANK_001", 12345, 0.65)
    assert np.array_equal(np.asarray(a.image), np.asarray(b.image)), "same seed must give identical output"
    assert np.array_equal(np.asarray(page), before), "master image must not be modified"
    assert a.image.size == page.size
    assert not np.array_equal(np.asarray(a.image), before), "augmentation must change the image"


@pytest.mark.parametrize("cond", sorted(PROJECT_AUGMENTATIONS))
def test_different_seed_differs(page, cond):
    a = run_augmentation(AUGMENTATIONS[cond], cond, page, "BANK_001", 1, 0.6)
    b = run_augmentation(AUGMENTATIONS[cond], cond, page, "BANK_001", 2, 0.6)
    assert not np.array_equal(np.asarray(a.image), np.asarray(b.image))


def test_metadata_shape(page, tmp_path):
    res = run_augmentation(AUGMENTATIONS["wrinkled"], "wrinkled", page, "BANK_001", 12345, 0.65)
    assert res.metadata["source_master_id"] == "BANK_001"
    assert res.metadata["condition"] == "wrinkled"
    assert res.metadata["random_seed"] == 12345
    assert res.metadata["augmentation_parameters"]["severity"] == 0.65
    meta_path = save_result(res, tmp_path / "wrinkled.png", page, tmp_path / "preview.jpg")
    saved = json.loads(meta_path.read_text())
    assert saved["augmentation_parameters"]["n_creases"] >= 3
    assert (tmp_path / "preview.jpg").exists()


def test_severity_validated(page):
    with pytest.raises(ValueError):
        run_augmentation(AUGMENTATIONS["faded_print"], "faded_print", page, "X", 1, 1.5)


def test_faded_print_lightens_ink(page):
    res = run_augmentation(AUGMENTATIONS["faded_print"], "faded_print", page, "X", 7, 0.8)
    assert np.asarray(res.image.convert("L")).min() > np.asarray(page.convert("L")).min() + 60


def test_derive_seed_stable():
    assert derive_seed("BANK_001", "wrinkled", 12345) == derive_seed("BANK_001", "wrinkled", 12345)
    assert derive_seed("BANK_001", "wrinkled") != derive_seed("BANK_002", "wrinkled")
