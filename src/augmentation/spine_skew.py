"""Book-spine skew: the page curves into the binding. Text lines bend near the spine,
get horizontally compressed there, and a shadow darkens the gutter. A small rotation is
added because books are rarely placed square on a flatbed."""
from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

from .common import to_float, to_image

CONDITION = "spine_skew"


def apply(img: Image.Image, rng: np.random.Generator, severity: float = 0.6) -> tuple[Image.Image, dict]:
    arr = to_float(img)
    h, w = arr.shape[:2]
    side = "left" if rng.random() < 0.5 else "right"
    curl_width = (0.18 + 0.17 * severity) * w           # region affected by curvature
    bend = (6 + 22 * severity) * rng.uniform(0.8, 1.2)    # max vertical bend in px
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    d = xx if side == "left" else (w - 1 - xx)            # distance from the spine
    t = np.clip(1.0 - d / curl_width, 0.0, 1.0)           # 1 at spine, 0 outside curl
    # vertical bend: lines droop toward the spine, more at the top/bottom than the middle
    ycen = (yy - h / 2) / (h / 2)
    map_y = yy - bend * (t ** 2) * (0.4 + 0.6 * np.abs(ycen))
    # horizontal compression near the spine (foreshortening)
    comp = 0.25 * severity * t ** 2 * curl_width
    map_x = xx + (comp if side == "left" else -comp)
    warped = cv2.remap(arr, map_x, map_y, interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT,
                       borderValue=(1.0, 1.0, 1.0))
    shadow_strength = 0.25 + 0.45 * severity
    shadow = 1.0 - shadow_strength * (t ** 3)
    warped *= shadow[..., None]
    angle = float(rng.uniform(1.0, 2.5 + 2.0 * severity) * (1 if rng.random() < 0.5 else -1))
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    rotated = cv2.warpAffine(warped, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=(1.0, 1.0, 1.0))
    return to_image(rotated, img), {"spine_side": side, "curl_width_px": curl_width, "bend_px": bend,
                                    "shadow_strength": shadow_strength, "rotation_deg": angle}
