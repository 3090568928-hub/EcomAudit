"""
China E-Commerce Apparel 6-Dimensional Objective Visual Scoring Engine.

Pure Pillow + NumPy (zero extra dependencies, zero network, millisecond latency).
Evaluates each product image across 6 objective dimensions (0~100):
  1. sharpness        - Laplacian variance + foreground Tenengrad high-frequency gradient
  2. exposure         - Dynamic range, >=254 dead-white overexposure & <=2 dead-black clipping
                        (smart white-bg cutout exclusion so studio white backdrops aren't penalized)
  3. composition      - Foreground bounding-box coverage ratio (golden 45%~82%) & anti-crop safe margins
  4. white_bg         - Pure-white (RGB>=250) corner & outer-border purity (strict for PDD/Tmall white-bg
                        or --require-white-bg; border cleanliness evaluation for scene images)
  5. color_naturalness- Saturation clipping + white-balance color-cast (yellow/blue/green/magenta)
  6. spec_compliance  - Platform resolution, aspect ratio, max KB ceiling & EXIF privacy residual scan
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import base64
import io
import math
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
from PIL import Image, ImageOps

from copy_rules import redact_path_display, redact_sensitive_text

SUPPORTED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

# ---------------------------------------------------------------------------
# 5-Platform Apparel Image Specification Profiles
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PlatformSpec:
    name: str
    label: str
    min_width: int
    min_height: int
    fixed_width: int | None
    aspect: tuple[int, int] | None  # None = flexible height (e.g. detail slice)
    aspect_tol: float
    max_kb: float
    safe_margin_pct: float
    require_white_bg: bool
    white_bg_min_rgb: int = 250
    max_height: int | None = None
    golden_min_ratio: float = 0.45
    golden_max_ratio: float = 0.82


PLATFORM_PROFILES: dict[str, PlatformSpec] = {
    "taobao_main_1x1": PlatformSpec(
        name="taobao_main_1x1",
        label="淘宝/天猫主图 1:1",
        min_width=800,
        min_height=800,
        fixed_width=None,
        aspect=(1, 1),
        aspect_tol=0.05,
        max_kb=500.0,
        safe_margin_pct=5.0,
        require_white_bg=False,
    ),
    "taobao_main_3x4": PlatformSpec(
        name="taobao_main_3x4",
        label="淘宝/天猫竖版主图 3:4",
        min_width=750,
        min_height=1000,
        fixed_width=None,
        aspect=(3, 4),
        aspect_tol=0.05,
        max_kb=1500.0,
        safe_margin_pct=5.0,
        require_white_bg=False,
    ),
    "pdd_white_1x1": PlatformSpec(
        name="pdd_white_1x1",
        label="拼多多白底主图 1:1",
        min_width=800,
        min_height=800,
        fixed_width=None,
        aspect=(1, 1),
        aspect_tol=0.05,
        max_kb=500.0,
        safe_margin_pct=6.0,
        require_white_bg=True,
        white_bg_min_rgb=250,
    ),
    "tmall_white_1x1": PlatformSpec(
        name="tmall_white_1x1",
        label="天猫白底图 1:1",
        min_width=800,
        min_height=800,
        fixed_width=None,
        aspect=(1, 1),
        aspect_tol=0.05,
        max_kb=500.0,
        safe_margin_pct=5.0,
        require_white_bg=True,
        white_bg_min_rgb=250,
    ),
    "xhs_douyin_3x4": PlatformSpec(
        name="xhs_douyin_3x4",
        label="小红书/抖音竖图 3:4",
        min_width=900,
        min_height=1200,
        fixed_width=None,
        aspect=(3, 4),
        aspect_tol=0.05,
        max_kb=1500.0,
        safe_margin_pct=4.0,
        require_white_bg=False,
    ),
    "detail_790": PlatformSpec(
        name="detail_790",
        label="详情页切片定宽 790",
        min_width=750,
        min_height=300,
        fixed_width=790,
        aspect=None,
        aspect_tol=0.0,
        max_kb=1000.0,
        safe_margin_pct=0.0,
        require_white_bg=False,
        max_height=3000,
        golden_min_ratio=0.30,
        golden_max_ratio=0.95,
    ),
    "generic": PlatformSpec(
        name="generic",
        label="通用电商主图",
        min_width=800,
        min_height=800,
        fixed_width=None,
        aspect=None,
        aspect_tol=0.06,
        max_kb=1500.0,
        safe_margin_pct=4.0,
        require_white_bg=False,
    ),
}

# Privacy-sensitive EXIF tag IDs
_GPS_TAG_ID = 34853
_PERSONAL_EXIF_TAGS: dict[int, str] = {
    315: "Artist",
    316: "HostComputer",
    33432: "Copyright",
    37510: "UserComment",
    40093: "XPAuthor",
    42032: "CameraOwnerName",
    42033: "BodySerialNumber",
}
_DEVICE_EXIF_TAGS: dict[int, str] = {
    271: "Make",
    272: "Model",
    305: "Software",
    306: "DateTime",
    36867: "DateTimeOriginal",
}


def detect_platform(path: Path) -> str:
    """Infer e-commerce platform profile from folder/filename conventions."""
    key = f"{path.parent.name}/{path.name}".lower()
    if "pdd" in key or "pinduoduo" in key or "白底" in key:
        return "pdd_white_1x1"
    if "tmall_white" in key:
        return "tmall_white_1x1"
    if "detail_790" in key or "detail" in key or "详情" in key:
        return "detail_790"
    if "xhs" in key or "douyin" in key or "xiaohongshu" in key or "抖音" in key or "小红书" in key:
        return "xhs_douyin_3x4"
    if "taobao" in key or "tmall" in key or "淘宝" in key or "天猫" in key:
        if "3x4" in key or "3_4" in key:
            return "taobao_main_3x4"
        return "taobao_main_1x1"
    return "generic"


def _clamp(val: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return float(max(lo, min(hi, val)))


# ---------------------------------------------------------------------------
# Foreground bounding box & studio white-background estimator (v4 calibrated)
# ---------------------------------------------------------------------------
def _estimate_foreground(im_rgb: Image.Image) -> dict[str, Any]:
    """
    Estimate foreground mask, bounding box, margins, and border white purity.
    Calibrated on both studio white-bg cutouts and sunlit gradient studio backdrops.
    """
    w0, h0 = im_rgb.size
    scale = min(1.0, 200.0 / max(w0, h0))
    sw = max(32, int(round(w0 * scale)))
    sh = max(32, int(round(h0 * scale)))
    arr = np.asarray(im_rgb.resize((sw, sh), Image.Resampling.BILINEAR), dtype=np.float32)

    bw = max(2, int(min(sw, sh) * 0.02))
    border = np.concatenate(
        [
            arr[:bw, :].reshape(-1, 3),
            arr[-bw:, :].reshape(-1, 3),
            arr[:, :bw].reshape(-1, 3),
            arr[:, -bw:].reshape(-1, 3),
        ],
        axis=0,
    )
    white_border_ratio = float(np.mean(np.all(border >= 248.0, axis=-1)))

    if white_border_ratio >= 0.85:
        bg_med = np.median(border, axis=0)
        dist = np.linalg.norm(arr - bg_med, axis=-1)
        fg = dist > 18.0
        cov_thr = 0.025
    else:
        segs = []
        for s in np.array_split(arr[:bw, :].reshape(-1, 3), 4):
            segs.append(np.median(s, axis=0))
        for s in np.array_split(arr[-bw:, :].reshape(-1, 3), 4):
            segs.append(np.median(s, axis=0))
        for s in np.array_split(arr[:, :bw].reshape(-1, 3), 4):
            segs.append(np.median(s, axis=0))
        for s in np.array_split(arr[:, -bw:].reshape(-1, 3), 4):
            segs.append(np.median(s, axis=0))
        segs_arr = np.array(segs, dtype=np.float32)

        dmat = np.linalg.norm(segs_arr[:, None, :] - segs_arr[None, :, :], axis=-1)
        k_dist = np.sort(dmat, axis=1)[:, 7]
        best_i = int(np.argmin(k_dist))
        inliers = segs_arr[np.argsort(dmat[best_i])[:9]]
        seed = np.median(inliers, axis=0)
        wall_segs = segs_arr[np.linalg.norm(segs_arr - seed, axis=-1) <= 45.0]
        if len(wall_segs) == 0:
            wall_segs = inliers

        def _to_opp(x: np.ndarray) -> np.ndarray:
            lum = 0.299 * x[..., 0] + 0.587 * x[..., 1] + 0.114 * x[..., 2]
            rg = x[..., 0] - x[..., 1]
            yb = 0.5 * (x[..., 0] + x[..., 1]) - x[..., 2]
            return np.stack([0.55 * lum, 1.8 * rg, 1.5 * yb], axis=-1)

        arr_o = _to_opp(arr)
        wall_o = _to_opp(wall_segs)
        diff = arr_o[:, :, None, :] - wall_o[None, None, :, :]
        dist = np.min(np.linalg.norm(diff, axis=-1), axis=-1)

        b_dist = np.concatenate(
            [dist[:bw, :].ravel(), dist[-bw:, :].ravel(), dist[:, :bw].ravel(), dist[:, -bw:].ravel()]
        )
        bg_noise = float(np.percentile(b_dist, 40))
        thr = min(44.0, max(24.0, bg_noise * 2.2 + 12.0))
        fg = dist > thr

        # 5x5 neighborhood density filter suppresses 1-2px rods/speckles
        pad = np.pad(fg.astype(np.float32), 2, mode="edge")
        acc = np.zeros((sh, sw), dtype=np.float32)
        for dy in range(5):
            for dx in range(5):
                acc += pad[dy : dy + sh, dx : dx + sw]
        fg = (acc / 25.0) >= 0.40

        # Guard: giant subject touching 3-4 borders can invert border cluster
        cy0, cy1 = int(sh * 0.2), int(sh * 0.8)
        cx0, cx1 = int(sw * 0.2), int(sw * 0.8)
        center_fg = float(np.mean(fg[cy0:cy1, cx0:cx1]))
        total_fg = float(np.mean(fg))
        if total_fg < 0.12 and center_fg < 0.02 and float(np.std(arr)) > 15.0 and total_fg > 0.005:
            fg = ~fg
        cov_thr = 0.045

    row_cov = np.mean(fg, axis=1)
    col_cov = np.mean(fg, axis=0)
    ys = np.where(row_cov >= cov_thr)[0]
    xs = np.where(col_cov >= cov_thr)[0]

    fg_px_ratio = float(np.mean(fg))
    if len(xs) == 0 or len(ys) == 0:
        return {
            "fg_mask_small": fg,
            "fg_px_ratio": fg_px_ratio,
            "bbox_norm": [0.0, 0.0, 0.0, 0.0],
            "bbox_area_ratio": 0.0,
            "margins_pct": {"left": 0.0, "right": 0.0, "top": 0.0, "bottom": 0.0},
            "white_border_ratio": white_border_ratio,
        }

    x0, x1 = int(xs[0]), int(xs[-1])
    y0, y1 = int(ys[0]), int(ys[-1])
    bbox_area_ratio = float(((x1 - x0 + 1) * (y1 - y0 + 1)) / (sw * sh))
    margins_pct = {
        "left": round(x0 / sw * 100.0, 1),
        "right": round((sw - 1 - x1) / sw * 100.0, 1),
        "top": round(y0 / sh * 100.0, 1),
        "bottom": round((sh - 1 - y1) / sh * 100.0, 1),
    }
    return {
        "fg_mask_small": fg,
        "fg_px_ratio": fg_px_ratio,
        "bbox_norm": [
            round(x0 / sw, 4),
            round(y0 / sh, 4),
            round((x1 + 1) / sw, 4),
            round((y1 + 1) / sh, 4),
        ],
        "bbox_area_ratio": round(bbox_area_ratio, 4),
        "margins_pct": margins_pct,
        "white_border_ratio": white_border_ratio,
    }


# ---------------------------------------------------------------------------
# 6 Individual Dimension Scorers
# ---------------------------------------------------------------------------
def _score_sharpness(arr: np.ndarray, fg_mask: np.ndarray) -> tuple[float, dict[str, Any], list[dict[str, str]]]:
    """Dimension 1: Clarity & sharpness via Laplacian variance + foreground Tenengrad gradient."""
    gray = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    lap = (
        -4.0 * gray[1:-1, 1:-1]
        + gray[:-2, 1:-1]
        + gray[2:, 1:-1]
        + gray[1:-1, :-2]
        + gray[1:-1, 2:]
    )
    gx = gray[:, 2:] - gray[:, :-2]
    gy = gray[2:, :] - gray[:-2, :]
    grad = np.sqrt(gx[1:-1, :] ** 2 + gy[:, 1:-1] ** 2)

    fg_inner = fg_mask[1:-1, 1:-1]
    fg_count = int(np.sum(fg_inner))
    if fg_count >= 500:
        lap_var_fg = float(np.var(lap[fg_inner]))
        grad_p90_fg = float(np.percentile(grad[fg_inner], 90))
        grad_mean_fg = float(np.mean(grad[fg_inner]))
    else:
        lap_var_fg = float(np.var(lap))
        grad_p90_fg = float(np.percentile(grad, 90))
        grad_mean_fg = float(np.mean(grad))

    lap_var_all = float(np.var(lap))

    # Smooth log-scaled sub-scores calibrated on commercial apparel photos:
    # Sharp commercial photos: lap_var_fg ~ 150-600, grad_p90_fg ~ 7-25
    # Blurry (blur r>=3): lap_var_fg < 25, grad_p90_fg < 3.5
    lap_score = _clamp(28.0 * math.log1p(lap_var_fg) - 55.0)
    grad_score = _clamp(42.0 * math.log1p(grad_p90_fg) - 22.0)

    # Combine with slight anchor to whole-image lap_var so flat blank images score near 0
    if lap_var_all < 3.0 and grad_p90_fg < 1.5:
        score = _clamp(lap_var_all * 5.0)
    else:
        score = _clamp(0.55 * lap_score + 0.45 * grad_score)

    issues: list[dict[str, str]] = []
    if score < 45.0:
        issues.append(
            {
                "dimension": "sharpness",
                "level": "high",
                "message": f"画面明显模糊/过度磨皮（主体拉普拉斯方差 {lap_var_fg:.1f}，P90梯度 {grad_p90_fg:.1f}），建议重新出图或核查压缩参数。",
            }
        )
    elif score < 68.0:
        issues.append(
            {
                "dimension": "sharpness",
                "level": "medium",
                "message": f"细节锐度偏软（主体拉普拉斯方差 {lap_var_fg:.1f}），建议适度强化面料纹理清晰度。",
            }
        )

    metrics = {
        "laplacian_var_all": round(lap_var_all, 2),
        "laplacian_var_fg": round(lap_var_fg, 2),
        "grad_p90_fg": round(grad_p90_fg, 2),
        "grad_mean_fg": round(grad_mean_fg, 2),
    }
    return round(score, 1), metrics, issues


def _score_exposure(
    arr: np.ndarray,
    fg_mask: np.ndarray,
    white_border_ratio: float,
) -> tuple[float, dict[str, Any], list[dict[str, str]]]:
    """Dimension 2: Exposure, dynamic range, dead-white (>=254) and dead-black (<=2) clipping."""
    gray = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    fg_ratio = float(np.mean(fg_mask))

    # Exclude studio pure-white cutout background when evaluating subject overexposure,
    # while still catching globally washed-out overexposed images!
    is_white_cutout = False
    if white_border_ratio >= 0.85 and fg_ratio >= 0.08:
        fg_gray = gray[fg_mask]
        fg_dr = float(np.percentile(fg_gray, 95) - np.percentile(fg_gray, 5))
        if fg_dr >= 25.0:
            is_white_cutout = True

    if is_white_cutout:
        eval_rgb = arr[fg_mask]
        eval_gray = gray[fg_mask]
    else:
        eval_rgb = arr.reshape(-1, 3)
        eval_gray = gray.ravel()

    over_pct = float(np.mean(np.all(eval_rgb >= 254.0, axis=-1)) * 100.0)
    under_pct = float(np.mean(np.all(eval_rgb <= 2.0, axis=-1)) * 100.0)
    p5, p50, p95 = [float(x) for x in np.percentile(eval_gray, [5, 50, 95])]
    dynamic_range = p95 - p5
    mean_luma = float(np.mean(eval_gray))

    score = 100.0
    if over_pct > 1.5:
        score -= min(65.0, (over_pct - 1.5) * 3.2)
    if under_pct > 2.0:
        score -= min(55.0, (under_pct - 2.0) * 2.8)
    dr_target = 50.0 if is_white_cutout else 80.0
    if dynamic_range < dr_target:
        score -= min(35.0, (dr_target - dynamic_range) * 0.55)
    if mean_luma > 225.0:
        score -= min(30.0, (mean_luma - 225.0) * 1.4)
    elif mean_luma < 45.0:
        score -= min(28.0, (45.0 - mean_luma) * 1.0)

    score = _clamp(score)
    issues: list[dict[str, str]] = []
    if over_pct >= 12.0:
        issues.append(
            {
                "dimension": "exposure",
                "level": "high",
                "message": f"高光死白过曝比例达 {over_pct:.1f}%（RGB>=254），浅色面料质感丢失严重。",
            }
        )
    elif over_pct >= 5.0:
        issues.append(
            {
                "dimension": "exposure",
                "level": "medium",
                "message": f"存在局部过曝死白（{over_pct:.1f}%），建议回拉高光保留纹理。",
            }
        )

    if under_pct >= 12.0:
        issues.append(
            {
                "dimension": "exposure",
                "level": "high",
                "message": f"暗部死黑欠曝比例达 {under_pct:.1f}%（RGB<=2），暗部褶皱细节丢失。",
            }
        )
    elif under_pct >= 5.0:
        issues.append(
            {
                "dimension": "exposure",
                "level": "medium",
                "message": f"暗部偏暗存在死黑（{under_pct:.1f}%），建议适当提亮阴影。",
            }
        )

    if dynamic_range < 45.0:
        issues.append(
            {
                "dimension": "exposure",
                "level": "medium",
                "message": f"画面动态范围偏窄（P95-P5 = {dynamic_range:.1f}），整体发灰缺乏层次。",
            }
        )

    metrics = {
        "evaluated_region": "foreground_cutout" if is_white_cutout else "full_frame",
        "overexposed_pct": round(over_pct, 2),
        "underexposed_pct": round(under_pct, 2),
        "dynamic_range": round(dynamic_range, 1),
        "mean_luma": round(mean_luma, 1),
        "p5_p50_p95": [round(p5, 1), round(p50, 1), round(p95, 1)],
    }
    return round(score, 1), metrics, issues


def _score_composition(
    fg_info: dict[str, Any],
    spec: PlatformSpec,
) -> tuple[float, dict[str, Any], list[dict[str, str]]]:
    """Dimension 3: Foreground bounding-box ratio (golden 45%~82%) & anti-crop safe margins."""
    area_ratio = float(fg_info["bbox_area_ratio"])
    margins = fg_info["margins_pct"]
    gmin = spec.golden_min_ratio
    gmax = spec.golden_max_ratio
    req_margin = spec.safe_margin_pct

    # Area ratio sub-score
    if area_ratio <= 0.01:
        area_score = 10.0
    elif gmin <= area_ratio <= gmax:
        area_score = 100.0
    elif area_ratio < gmin:
        # Smooth drop from 100 at gmin down to 15 at 0.05
        deficit = (gmin - area_ratio) / max(0.01, gmin)
        area_score = _clamp(100.0 - deficit * 95.0, 10.0, 100.0)
    else:
        excess = (area_ratio - gmax) / max(0.01, 1.0 - gmax)
        area_score = _clamp(100.0 - excess * 80.0, 15.0, 100.0)

    # Safe margin sub-score
    touching_sides: list[str] = []
    tight_sides: list[str] = []
    side_cn = {"left": "左侧", "right": "右侧", "top": "顶部", "bottom": "底部"}
    margin_score = 100.0

    if req_margin > 0.0:
        for side, pct in margins.items():
            if pct < 1.2:
                touching_sides.append(side_cn[side])
                margin_score -= 22.0
            elif pct < req_margin:
                tight_sides.append(side_cn[side])
                shortfall = (req_margin - pct) / req_margin
                margin_score -= 12.0 * shortfall
        margin_score = _clamp(margin_score, 10.0, 100.0)
    else:
        margin_score = 95.0

    # Mild horizontal centering penalty if severely off-center (>30% asymmetry)
    horiz_asym = abs(margins["left"] - margins["right"])
    if req_margin > 0.0 and horiz_asym > 30.0:
        margin_score = _clamp(margin_score - min(15.0, (horiz_asym - 30.0) * 0.45), 10.0, 100.0)

    score = 0.55 * area_score + 0.45 * margin_score
    if req_margin > 0.0 and len(touching_sides) >= 1:
        score = min(score, 58.0 if len(touching_sides) == 1 else 42.0)
    if area_ratio < 0.12:
        score = min(score, 38.0)

    score = _clamp(score)
    issues: list[dict[str, str]] = []
    if area_ratio < 0.25:
        issues.append(
            {
                "dimension": "composition",
                "level": "high",
                "message": f"主体构图占比过小（{area_ratio*100:.1f}%，服装主图黄金区 {gmin*100:.0f}%~{gmax*100:.0f}%），移动端缩略图点击率吃亏。",
            }
        )
    elif area_ratio < gmin:
        issues.append(
            {
                "dimension": "composition",
                "level": "medium",
                "message": f"主体占比偏小（{area_ratio*100:.1f}%，建议 {gmin*100:.0f}%~{gmax*100:.0f}%）。",
            }
        )
    elif area_ratio > 0.92 and req_margin > 0.0:
        issues.append(
            {
                "dimension": "composition",
                "level": "high",
                "message": f"主体过于拥挤（占比 {area_ratio*100:.1f}%），缺乏呼吸留白。",
            }
        )
    elif area_ratio > gmax:
        issues.append(
            {
                "dimension": "composition",
                "level": "medium",
                "message": f"主体占比偏满（{area_ratio*100:.1f}%，黄金区 {gmin*100:.0f}%~{gmax*100:.0f}%）。",
            }
        )

    if touching_sides:
        issues.append(
            {
                "dimension": "composition",
                "level": "high",
                "message": f"主体{'/'.join(touching_sides)}贴边（安全边距要求 >={req_margin:.0f}%），存在平台圆角/卡片裁切风险。",
            }
        )
    elif tight_sides:
        issues.append(
            {
                "dimension": "composition",
                "level": "medium",
                "message": f"主体{'/'.join(tight_sides)}边距偏紧（低于平台建议 {req_margin:.0f}%）。",
            }
        )

    metrics = {
        "bbox_norm": fg_info["bbox_norm"],
        "bbox_area_pct": round(area_ratio * 100.0, 1),
        "golden_zone_pct": [round(gmin * 100.0, 0), round(gmax * 100.0, 0)],
        "margins_pct": margins,
        "required_margin_pct": req_margin,
        "touching_sides": touching_sides,
    }
    return round(score, 1), metrics, issues


def _score_white_bg(
    arr: np.ndarray,
    spec: PlatformSpec,
    force_white_bg: bool,
) -> tuple[float, dict[str, Any], list[dict[str, str]]]:
    """Dimension 4: Pure-white corner & outer-border purity (RGB>=250)."""
    h, w, _ = arr.shape
    cw = max(6, int(w * 0.05))
    ch = max(6, int(h * 0.05))
    bw = max(4, int(min(h, w) * 0.03))
    min_rgb = float(spec.white_bg_min_rgb)

    corners = np.concatenate(
        [
            arr[:ch, :cw].reshape(-1, 3),
            arr[:ch, -cw:].reshape(-1, 3),
            arr[-ch:, :cw].reshape(-1, 3),
            arr[-ch:, -cw:].reshape(-1, 3),
        ],
        axis=0,
    )
    border = np.concatenate(
        [
            arr[:bw, :].reshape(-1, 3),
            arr[-bw:, :].reshape(-1, 3),
            arr[:, :bw].reshape(-1, 3),
            arr[:, -bw:].reshape(-1, 3),
        ],
        axis=0,
    )

    corner_white_pct = float(np.mean(np.all(corners >= min_rgb, axis=-1)) * 100.0)
    border_white_pct = float(np.mean(np.all(border >= min_rgb, axis=-1)) * 100.0)
    corner_mean_rgb = [round(float(x), 1) for x in np.mean(corners, axis=0)]
    border_mean_rgb = [round(float(x), 1) for x in np.mean(border, axis=0)]
    border_black_pct = float(np.mean(np.all(border <= 15.0, axis=-1)) * 100.0)

    strict_white = bool(spec.require_white_bg or force_white_bg)
    issues: list[dict[str, str]] = []

    if strict_white:
        purity = 0.55 * corner_white_pct + 0.45 * border_white_pct
        # Also penalize gray tint even if near 245
        min_corner_ch = min(corner_mean_rgb)
        tint_penalty = max(0.0, (250.0 - min_corner_ch) * 0.5)
        score = _clamp(purity - tint_penalty)
        if purity < 85.0:
            score = min(score, 48.0)
            issues.append(
                {
                    "dimension": "white_bg",
                    "level": "high",
                    "message": (
                        f"白底纯度不达标：四角纯白 {corner_white_pct:.1f}%、外圈纯白 {border_white_pct:.1f}%"
                        f"（均要求 RGB>={int(min_rgb)}，当前四角均值 RGB {corner_mean_rgb}），易被拼多多/天猫白底图驳回。"
                    ),
                }
            )
        elif purity < 96.0:
            issues.append(
                {
                    "dimension": "white_bg",
                    "level": "medium",
                    "message": f"白底边缘存在轻微泛灰/阴影残留（四角 {corner_white_pct:.1f}%，外圈 {border_white_pct:.1f}%），建议净化至 #FFFFFF。",
                }
            )
    else:
        # Scene / lifestyle image: white background is not mandatory; score border cleanliness
        if corner_white_pct >= 92.0 and border_white_pct >= 90.0:
            score = 98.0
        else:
            # Check for unsightly black letterboxing bars or extreme noisy borders
            border_std = float(np.mean(np.std(border, axis=0)))
            score = 90.0
            if border_black_pct > 15.0:
                score -= min(40.0, border_black_pct * 0.7)
                issues.append(
                    {
                        "dimension": "white_bg",
                        "level": "medium",
                        "message": f"画面外圈存在黑边残留（{border_black_pct:.1f}%），建议裁剪去除黑边。",
                    }
                )
            elif border_std > 48.0:
                score -= min(18.0, (border_std - 48.0) * 0.4)
            score = _clamp(score)

    metrics = {
        "strict_white_bg": strict_white,
        "threshold_rgb": int(min_rgb),
        "corner_white_pct": round(corner_white_pct, 1),
        "border_white_pct": round(border_white_pct, 1),
        "corner_mean_rgb": corner_mean_rgb,
        "border_mean_rgb": border_mean_rgb,
        "border_black_pct": round(border_black_pct, 1),
    }
    return round(score, 1), metrics, issues


def _score_color_naturalness(
    arr: np.ndarray,
    fg_mask: np.ndarray,
    white_border_ratio: float,
) -> tuple[float, dict[str, Any], list[dict[str, str]]]:
    """Dimension 5: Color naturalness (oversaturation overflow + white-balance color cast)."""
    # Exclude pure white cutout background from color cast stats
    if white_border_ratio >= 0.85 and np.sum(fg_mask) >= 500:
        pixels = arr[fg_mask]
    else:
        pixels = arr.reshape(-1, 3)

    mx = np.max(pixels, axis=-1)
    mn = np.min(pixels, axis=-1)
    sat = np.where(mx > 1.0, (mx - mn) / np.maximum(mx, 1e-6), 0.0)

    # Oversaturation & neon clipping (only consider non-dark pixels mx > 45)
    oversat_pct = float(np.mean((sat > 0.85) & (mx > 80.0)) * 100.0)
    neon_clip_pct = float(np.mean((mx >= 252.0) & (mn <= 35.0)) * 100.0)

    # White-balance cast on bright & low-to-mid saturation pixels (highlights & neutral tones)
    # Using bright neutral pixels distinguishes true WB cast from a single colorful garment!
    luma = 0.299 * pixels[:, 0] + 0.587 * pixels[:, 1] + 0.114 * pixels[:, 2]
    # Exclude dead white >= 253 and dead black <= 15
    valid = (luma > 25.0) & (luma < 252.0)
    if np.sum(valid) >= 200:
        vp = pixels[valid]
        vl = luma[valid]
        vs = sat[valid]
        # Prefer top-35% bright pixels OR low-saturation pixels (sat < 0.45) to gauge illuminant WB
        bright_cut = float(np.percentile(vl, 65))
        wb_sel = (vl >= bright_cut) | (vs < 0.35)
        wb_px = vp[wb_sel] if np.sum(wb_sel) >= 100 else vp
        r_m, g_m, b_m = [float(np.mean(wb_px[:, i])) for i in range(3)]
    else:
        r_m, g_m, b_m = [float(np.mean(pixels[:, i])) for i in range(3)]

    warm_cool = 0.5 * (r_m + g_m) - b_m   # >0 yellow/warm, <0 blue/cool
    green_mag = g_m - 0.5 * (r_m + b_m)   # >0 green, <0 magenta
    cast_mag = math.hypot(warm_cool, green_mag * 1.35)

    score = 100.0
    # Oversaturation deductions (grace up to 6%)
    if oversat_pct > 6.0:
        score -= min(45.0, (oversat_pct - 6.0) * 1.4)
    if neon_clip_pct > 3.0:
        score -= min(25.0, (neon_clip_pct - 3.0) * 1.6)

    # Color-cast deductions (grace up to 22 for warm studio sunlight, steeper above 28)
    if cast_mag > 22.0:
        score -= min(55.0, (cast_mag - 22.0) * 1.45)

    score = _clamp(score)
    issues: list[dict[str, str]] = []

    cast_label = "自然均衡"
    if abs(warm_cool) >= abs(green_mag) * 1.2:
        if warm_cool > 28.0:
            cast_label = "偏黄/过暖"
        elif warm_cool < -28.0:
            cast_label = "偏蓝/过冷"
    else:
        if green_mag > 20.0:
            cast_label = "偏绿"
        elif green_mag < -20.0:
            cast_label = "偏品红"

    if cast_mag > 42.0:
        issues.append(
            {
                "dimension": "color_naturalness",
                "level": "high",
                "message": f"白平衡明显{cast_label}（色偏强度 {cast_mag:.1f}，暖冷偏移 {warm_cool:+.1f}），易导致服装色差退货。",
            }
        )
    elif cast_mag > 28.0:
        issues.append(
            {
                "dimension": "color_naturalness",
                "level": "medium",
                "message": f"画面存在轻度{cast_label}色偏（色偏强度 {cast_mag:.1f}），建议按色卡校白平衡。",
            }
        )

    if oversat_pct > 25.0 or neon_clip_pct > 15.0:
        issues.append(
            {
                "dimension": "color_naturalness",
                "level": "high",
                "message": f"色彩过饱和溢出严重（高饱和像素 {oversat_pct:.1f}%，通道溢出 {neon_clip_pct:.1f}%），实物色差风险高。",
            }
        )
    elif oversat_pct > 12.0:
        issues.append(
            {
                "dimension": "color_naturalness",
                "level": "medium",
                "message": f"局部饱和度偏高（{oversat_pct:.1f}%），建议适当降低饱和度还原真实面料色泽。",
            }
        )

    metrics = {
        "oversat_pct": round(oversat_pct, 2),
        "neon_clip_pct": round(neon_clip_pct, 2),
        "warm_cool_bias": round(warm_cool, 1),
        "green_magenta_bias": round(green_mag, 1),
        "cast_magnitude": round(cast_mag, 1),
        "cast_label": cast_label,
    }
    return round(score, 1), metrics, issues


def _inspect_exif_privacy(im: Image.Image) -> dict[str, Any]:
    """Scan EXIF / metadata for GPS coordinates, personal author info, or device traces."""
    exif = im.getexif()
    total_tags = len(exif)
    has_gps = False
    personal_tags: list[str] = []
    device_tags: list[str] = []

    for tag_id in exif.keys():
        if tag_id == _GPS_TAG_ID:
            has_gps = True
        elif tag_id in _PERSONAL_EXIF_TAGS:
            personal_tags.append(_PERSONAL_EXIF_TAGS[tag_id])
        elif tag_id in _DEVICE_EXIF_TAGS:
            device_tags.append(_DEVICE_EXIF_TAGS[tag_id])

    # Check GPS IFD directly if accessible
    try:
        gps_ifd = exif.get_ifd(_GPS_TAG_ID)
        if gps_ifd:
            has_gps = True
    except Exception:
        pass

    # Check raw info keys for XMP/Comment traces
    info_flags: list[str] = []
    for k in ("xmp", "XML:com.adobe.xmp", "comment"):
        if k in im.info and im.info[k]:
            info_flags.append(k)

    return {
        "exif_tag_count": total_tags,
        "has_gps": has_gps,
        "personal_tags": sorted(set(personal_tags)),
        "device_tags": sorted(set(device_tags)),
        "extra_metadata_keys": info_flags,
        "clean": (total_tags == 0 and not has_gps and not info_flags),
    }


def _score_spec_compliance(
    im: Image.Image,
    size_bytes: int,
    spec: PlatformSpec,
) -> tuple[float, dict[str, Any], list[dict[str, str]]]:
    """Dimension 6: Resolution, aspect ratio, file KB ceiling & EXIF privacy residual check."""
    w, h = im.size
    size_kb = size_bytes / 1024.0
    fmt = (im.format or "").upper()
    exif_info = _inspect_exif_privacy(im)

    score = 100.0
    issues: list[dict[str, str]] = []

    # 1. Resolution check
    res_ok = True
    if spec.fixed_width is not None:
        if abs(w - spec.fixed_width) > 2:
            res_ok = False
            score -= 30.0
            issues.append(
                {
                    "dimension": "spec_compliance",
                    "level": "high",
                    "message": f"详情页切片宽度不符合定宽要求：当前 {w}px，应为 {spec.fixed_width}px。",
                }
            )
        if spec.max_height is not None and h > spec.max_height:
            score -= 15.0
            issues.append(
                {
                    "dimension": "spec_compliance",
                    "level": "medium",
                    "message": f"详情切片高度偏长（{h}px > {spec.max_height}px），建议拆片避免移动端加载卡顿。",
                }
            )
    else:
        if w < spec.min_width or h < spec.min_height:
            res_ok = False
            deficit = max(spec.min_width / max(1, w), spec.min_height / max(1, h))
            score -= min(45.0, 22.0 * deficit)
            issues.append(
                {
                    "dimension": "spec_compliance",
                    "level": "high",
                    "message": f"分辨率不足：{w}x{h} 低于「{spec.label}」最低要求 {spec.min_width}x{spec.min_height}。",
                }
            )

    # 2. Aspect ratio check
    actual_ratio = w / max(1, h)
    aspect_ok = True
    if spec.aspect is not None:
        target_ratio = spec.aspect[0] / spec.aspect[1]
        rel_err = abs(actual_ratio - target_ratio) / target_ratio
        if rel_err > spec.aspect_tol:
            aspect_ok = False
            score -= min(30.0, 18.0 + rel_err * 40.0)
            issues.append(
                {
                    "dimension": "spec_compliance",
                    "level": "high",
                    "message": f"长宽比不合规：当前 {w}:{h}（{actual_ratio:.2f}），「{spec.label}」要求 {spec.aspect[0]}:{spec.aspect[1]}。",
                }
            )

    # 3. File size KB check
    kb_ok = size_kb <= spec.max_kb
    if not kb_ok:
        over_ratio = (size_kb - spec.max_kb) / max(1.0, spec.max_kb)
        score -= min(30.0, 15.0 + over_ratio * 25.0)
        issues.append(
            {
                "dimension": "spec_compliance",
                "level": "high" if size_kb > spec.max_kb * 1.5 else "medium",
                "message": f"单图体积超限：{size_kb:.1f} KB 超过「{spec.label}」上限 {spec.max_kb:.0f} KB。",
            }
        )
    elif w >= 750 and size_kb < 15.0:
        score -= 10.0
        issues.append(
            {
                "dimension": "spec_compliance",
                "level": "medium",
                "message": f"单图体积异常偏小（{size_kb:.1f} KB），可能存在过度有损压缩。",
            }
        )

    # 4. EXIF privacy residual check
    if exif_info["has_gps"]:
        score -= 25.0
        issues.append(
            {
                "dimension": "spec_compliance",
                "level": "high",
                "message": "EXIF 含 GPS 拍摄定位隐私残留！上架前必须剥离全部 EXIF 元数据。",
            }
        )
    elif exif_info["personal_tags"]:
        score -= 12.0
        issues.append(
            {
                "dimension": "spec_compliance",
                "level": "medium",
                "message": f"EXIF 残留作者/主机隐私标签（{', '.join(exif_info['personal_tags'])}），建议上架前清除。",
            }
        )
    elif exif_info["exif_tag_count"] > 0:
        score -= 6.0
        issues.append(
            {
                "dimension": "spec_compliance",
                "level": "medium",
                "message": f"残留 {exif_info['exif_tag_count']} 项相机/软件 EXIF 元数据，建议清零瘦身。",
            }
        )

    score = _clamp(score)
    metrics = {
        "width": w,
        "height": h,
        "format": fmt or "UNKNOWN",
        "size_kb": round(size_kb, 1),
        "max_kb": spec.max_kb,
        "aspect_ratio": round(actual_ratio, 3),
        "resolution_ok": res_ok,
        "aspect_ok": aspect_ok,
        "size_ok": kb_ok,
        "exif": exif_info,
    }
    return round(score, 1), metrics, issues


def _make_thumbnail_data_uri(im_rgb: Image.Image, max_side: int = 240) -> str:
    thumb = im_rgb.copy()
    thumb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    thumb.save(buf, format="JPEG", quality=80, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


# ---------------------------------------------------------------------------
# Public Single-Image & Batch Visual Scoring API
# ---------------------------------------------------------------------------
def score_image(
    path: str | Path,
    *,
    platform: str = "auto",
    require_white_bg: bool = False,
    min_score: float = 60.0,
    include_thumbnail: bool = False,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Compute 6-dimensional visual compliance score (0~100) for a single image."""
    t0 = time.perf_counter()
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Image file not found: {path}")

    plat_name = detect_platform(p) if platform == "auto" else platform
    if plat_name not in PLATFORM_PROFILES:
        raise ValueError(f"Unknown platform profile: {plat_name!r}. Valid: {sorted(PLATFORM_PROFILES)}")
    spec = PLATFORM_PROFILES[plat_name]

    size_bytes = p.stat().st_size
    with Image.open(p) as raw_im:
        orig_format = raw_im.format
        # Read EXIF before exif_transpose/convert (preserve raw exif inspection)
        spec_score, spec_metrics, spec_issues = _score_spec_compliance(raw_im, size_bytes, spec)
        im_oriented = ImageOps.exif_transpose(raw_im)
        # Composite RGBA on white if transparent PNG
        if im_oriented.mode in ("RGBA", "LA") or (im_oriented.mode == "P" and "transparency" in im_oriented.info):
            rgba = im_oriented.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            im_rgb = Image.alpha_composite(bg, rgba).convert("RGB")
        else:
            im_rgb = im_oriented.convert("RGB")
        spec_metrics["format"] = (orig_format or p.suffix.lstrip(".")).upper()

    # Cap analysis working copy to 1600px max side for millisecond latency while preserving sharpness fidelity
    w0, h0 = im_rgb.size
    if max(w0, h0) > 1600:
        s = 1600.0 / max(w0, h0)
        work_im = im_rgb.resize((int(round(w0 * s)), int(round(h0 * s))), Image.Resampling.LANCZOS)
    else:
        work_im = im_rgb
    arr = np.asarray(work_im, dtype=np.float32)

    fg_info = _estimate_foreground(im_rgb)
    # Resize small foreground mask to working array dimensions
    fg_small_img = Image.fromarray((fg_info["fg_mask_small"].astype(np.uint8) * 255))
    fg_work = np.asarray(fg_small_img.resize((arr.shape[1], arr.shape[0]), Image.Resampling.NEAREST)) > 127

    sharp_score, sharp_m, sharp_issues = _score_sharpness(arr, fg_work)
    exp_score, exp_m, exp_issues = _score_exposure(arr, fg_work, fg_info["white_border_ratio"])
    comp_score, comp_m, comp_issues = _score_composition(fg_info, spec)
    wb_score, wb_m, wb_issues = _score_white_bg(arr, spec, require_white_bg)
    color_score, color_m, color_issues = _score_color_naturalness(arr, fg_work, fg_info["white_border_ratio"])

    strict_white = bool(spec.require_white_bg or require_white_bg)
    if strict_white:
        weights = {
            "sharpness": 0.19,
            "exposure": 0.16,
            "composition": 0.16,
            "white_bg": 0.22,
            "color_naturalness": 0.12,
            "spec_compliance": 0.15,
        }
    else:
        weights = {
            "sharpness": 0.22,
            "exposure": 0.18,
            "composition": 0.18,
            "white_bg": 0.10,
            "color_naturalness": 0.14,
            "spec_compliance": 0.18,
        }

    dim_scores = {
        "sharpness": sharp_score,
        "exposure": exp_score,
        "composition": comp_score,
        "white_bg": wb_score,
        "color_naturalness": color_score,
        "spec_compliance": spec_score,
    }
    weighted_score = sum(dim_scores[k] * weights[k] for k in weights)
    min_dim_score = min(dim_scores.values())

    issues = sharp_issues + exp_issues + comp_issues + wb_issues + color_issues + spec_issues
    high_issues = [i for i in issues if i["level"] == "high"]
    med_issues = [i for i in issues if i["level"] == "medium"]

    # Bottleneck pull (木桶短板效应): a fatal single-dimension failure must reflect in total score
    if high_issues:
        cap = min(68.0, min_dim_score + 34.0)
        total_score = round(min(weighted_score, cap), 1)
    elif min_dim_score < 60.0:
        total_score = round(min(weighted_score, min_dim_score + 26.0), 1)
    else:
        total_score = round(weighted_score, 1)

    if total_score >= 85.0 and not high_issues:
        grade = "A"
    elif total_score >= 70.0 and not high_issues:
        grade = "B"
    elif total_score >= 55.0:
        grade = "C"
    else:
        grade = "D"

    if high_issues or total_score < min_score:
        status = "fail"
    elif med_issues or total_score < 75.0:
        status = "warn"
    else:
        status = "pass"

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    result: dict[str, Any] = {
        "file": redact_path_display(str(p), base_dir=base_dir),
        "filename": p.name,
        "platform": spec.name,
        "platform_label": spec.label,
        "strict_white_bg": strict_white,
        "total_score": total_score,
        "grade": grade,
        "status": status,
        "elapsed_ms": elapsed_ms,
        "weights": weights,
        "scores": dim_scores,
        "metrics": {
            "sharpness": sharp_m,
            "exposure": exp_m,
            "composition": comp_m,
            "white_bg": wb_m,
            "color_naturalness": color_m,
            "spec_compliance": spec_metrics,
        },
        "issues": issues,
        "high_issue_count": len(high_issues),
        "medium_issue_count": len(med_issues),
    }
    if include_thumbnail:
        result["thumbnail_data_uri"] = _make_thumbnail_data_uri(im_rgb)
    return result


def discover_image_files(targets: Iterable[str | Path]) -> list[Path]:
    files: list[Path] = []
    seen: set[Path] = set()
    for t in targets:
        p = Path(t)
        if not p.exists():
            raise FileNotFoundError(f"Image target does not exist: {t}")
        if p.is_file():
            rp = Path(os.path.realpath(p))
            if rp not in seen:
                seen.add(rp)
                files.append(p)
        elif p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file() and child.suffix.lower() in SUPPORTED_IMAGE_EXTS:
                    rp = Path(os.path.realpath(child))
                    if rp not in seen:
                        seen.add(rp)
                        files.append(child)
    return files


def run_visual_score(
    targets: Sequence[str | Path],
    *,
    platform: str = "auto",
    require_white_bg: bool = False,
    min_score: float = 60.0,
    include_thumbnails: bool = False,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Run batch 6-dimensional visual scoring over image files or directories."""
    t0 = time.perf_counter()
    files = discover_image_files(targets)
    items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    for fp in files:
        try:
            items.append(
                score_image(
                    fp,
                    platform=platform,
                    require_white_bg=require_white_bg,
                    min_score=min_score,
                    include_thumbnail=include_thumbnails,
                    base_dir=base_dir,
                )
            )
        except Exception as exc:
            errors.append(
                {
                    "file": redact_path_display(str(fp), base_dir=base_dir),
                    "message": redact_sensitive_text(str(exc)),
                }
            )

    dim_keys = ("sharpness", "exposure", "composition", "white_bg", "color_naturalness", "spec_compliance")
    if items:
        avg_total = round(sum(it["total_score"] for it in items) / len(items), 1)
        avg_dims = {
            k: round(sum(it["scores"][k] for it in items) / len(items), 1)
            for k in dim_keys
        }
    else:
        avg_total = 0.0
        avg_dims = {k: 0.0 for k in dim_keys}

    pass_cnt = sum(1 for it in items if it["status"] == "pass")
    warn_cnt = sum(1 for it in items if it["status"] == "warn")
    fail_cnt = sum(1 for it in items if it["status"] == "fail")

    if errors and not items:
        overall_status = "error"
    elif fail_cnt > 0:
        overall_status = "fail"
    elif warn_cnt > 0:
        overall_status = "warn"
    else:
        overall_status = "pass"

    return {
        "status": overall_status,
        "platform_arg": platform,
        "require_white_bg": require_white_bg,
        "min_score": min_score,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "summary": {
            "total_images": len(items),
            "pass_count": pass_cnt,
            "warn_count": warn_cnt,
            "fail_count": fail_cnt,
            "error_count": len(errors),
            "avg_total_score": avg_total,
            "avg_dimensions": avg_dims,
        },
        "items": items,
        "errors": errors,
    }
