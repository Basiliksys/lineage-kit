#!/usr/bin/env python3
"""Archival scan preprocessor for 18th-19th century Cyrillic metric books & confession lists.

Runs 100% locally on CPU ($0 tokens) before OmniRoute (Tier 1) or Gemini Vision API (Tier 2):
  1. Blank / low-information page detector (skips empty spreads before AI calls).
  2. Automatic double-page book-spread splitter (locates binding gutter in central band
     and splits with configurable overlap so edge letters are never clipped).
  3. Conservative dark-border crop (removes scanner bed without clipping marginalia).
  4. Clamped deskew (+/-10 deg max via horizontal projection profile — immune to 90 deg
     mis-rotations from vertical table rulings in metric books).
  5. Gentle LAB-space CLAHE contrast enhancement (keeps grayscale/color; NEVER 1-bit B&W,
     preserving faint brown iron-gall ink and bleed-through distinction).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

try:
    import cv2  # type: ignore[import-not-found]
except ImportError:
    cv2 = None  # type: ignore[assignment]
try:
    import numpy as np  # type: ignore[import-not-found]
except ImportError:
    np = None  # type: ignore[assignment]

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}


def imread_unicode(path: Path) -> np.ndarray:
    """Windows-safe image reader supporting Cyrillic file paths, EXIF orientation, RGBA/CMYK & 16-bit grayscale."""
    try:
        from PIL import Image, ImageOps

        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode in ("I;16", "I;16L", "I;16B", "I"):
                arr16 = np.array(im, dtype=np.float32)
                peak = float(arr16.max()) if arr16.size else 1.0
                scale = 65535.0 if peak > 255.0 else max(1.0, peak)
                arr8 = np.clip((arr16 / scale) * 255.0, 0, 255).astype(np.uint8)
                if cv2 is None:
                    return np.stack([arr8, arr8, arr8], axis=-1)
                return cv2.cvtColor(arr8, cv2.COLOR_GRAY2BGR)
            if im.mode == "RGBA":
                bg = Image.new("RGB", im.size, (255, 255, 255))
                bg.paste(im, mask=im.split()[3])
                im = bg
            elif im.mode != "RGB":
                im = im.convert("RGB")
            rgb = np.array(im, dtype=np.uint8)
            if cv2 is None:
                return rgb[:, :, ::-1].copy()
            return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    except Exception:
        if cv2 is None:
            raise RuntimeError(f"OpenCV (cv2) is required to decode image: {path}")
        data = np.fromfile(str(path), dtype=np.uint8)
        img = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError(f"Failed to decode image: {path}")
        return img


def imwrite_unicode_atomic(path: Path, img: np.ndarray, jpeg_quality: int = 90, chroma_444: bool = True) -> int:
    """Windows-safe atomic image writer supporting Cyrillic paths and 4:4:4 JPEG for iron-gall ink."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ext = path.suffix.lower() or ".jpg"
    if cv2 is None:
        from PIL import Image
        import io
        arr = img[:, :, ::-1] if img.ndim == 3 else img
        pil_im = Image.fromarray(arr)
        buf_io = io.BytesIO()
        save_kwargs: dict[str, Any] = {}
        fmt = "JPEG" if ext in (".jpg", ".jpeg") else ext.lstrip(".").upper()
        if fmt == "JPEG":
            save_kwargs["quality"] = int(jpeg_quality)
            if chroma_444:
                save_kwargs["subsampling"] = 0
        pil_im.save(buf_io, format=fmt, **save_kwargs)
        raw = buf_io.getvalue()
    else:
        params: list[int] = []
        if ext in (".jpg", ".jpeg"):
            params = [int(cv2.IMWRITE_JPEG_QUALITY), int(jpeg_quality)]
            if chroma_444 and hasattr(cv2, "IMWRITE_JPEG_SAMPLING_FACTOR") and hasattr(cv2, "IMWRITE_JPEG_SAMPLING_FACTOR_444"):
                params.extend([int(cv2.IMWRITE_JPEG_SAMPLING_FACTOR), int(cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444)])
        ok, buf = cv2.imencode(ext, img, params)
        if not ok:
            raise RuntimeError(f"Failed to encode image: {path}")
        raw = buf.tobytes()
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return len(raw)


def measure_text_activity(gray: np.ndarray) -> dict[str, float]:
    """Measure global & localized ink activity so sparse village title pages are NEVER dropped."""
    h, w = gray.shape
    roi = gray[int(h * 0.08) : int(h * 0.92), int(w * 0.08) : int(w * 0.92)]
    scale = min(1.0, 900.0 / max(roi.shape))
    small = cv2.resize(roi, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1.0 else roi
    lap_var = float(cv2.Laplacian(small, cv2.CV_64F).var())
    edges = cv2.Canny(small, 50, 140)
    edge_density = float(np.count_nonzero(edges)) / float(edges.size)
    # Local ink-stroke detector: dark strokes >=35 levels darker than local 51x51 background
    bg = cv2.GaussianBlur(small, (51, 51), 0)
    diff = bg.astype(np.int16) - small.astype(np.int16)
    ink_pixels = int(np.count_nonzero(diff > 35))
    ink_ratio = float(ink_pixels) / float(small.size)
    # Peak edge density across 4x4 tiles catches single-line village title pages (e.g. "№ 14 м. Миргородъ")
    sh, sw = edges.shape
    tile_max_edge = 0.0
    for r in range(4):
        for c in range(4):
            tile = edges[r * sh // 4 : (r + 1) * sh // 4, c * sw // 4 : (c + 1) * sw // 4]
            if tile.size:
                tile_max_edge = max(tile_max_edge, float(np.count_nonzero(tile)) / float(tile.size))
    return {
        "laplacian_var": round(lap_var, 2),
        "edge_density": round(edge_density, 5),
        "ink_ratio": round(ink_ratio, 5),
        "tile_max_edge": round(tile_max_edge, 5),
    }


def classify_page(metrics: dict[str, float]) -> str:
    """Zero-loss 3-class page classifier: dense_text | title_or_sparse | truly_blank."""
    if metrics["edge_density"] >= 0.025:
        return "dense_text"
    # Even a 2-word village title page has localized ink_ratio >= 0.0015 or tile_max_edge >= 0.015
    if metrics["ink_ratio"] >= 0.0015 or metrics["tile_max_edge"] >= 0.015:
        return "title_or_sparse"
    return "truly_blank"


def is_blank_page(metrics: dict[str, float]) -> bool:
    return classify_page(metrics) == "truly_blank"


def crop_dark_borders(img: np.ndarray, dark_thresh: int = 32, pad_px: int = 12) -> tuple[np.ndarray, list[int]]:
    """Trim uniform black scanner borders without cutting into document margins."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    row_means = gray.mean(axis=1)
    col_means = gray.mean(axis=0)

    ys = np.where(row_means > dark_thresh)[0]
    xs = np.where(col_means > dark_thresh)[0]
    if len(ys) < h * 0.4 or len(xs) < w * 0.4:
        return img, [0, 0, w, h]

    y0 = max(0, int(ys[0]) - pad_px)
    y1 = min(h, int(ys[-1]) + 1 + pad_px)
    x0 = max(0, int(xs[0]) - pad_px)
    x1 = min(w, int(xs[-1]) + 1 + pad_px)
    return img[y0:y1, x0:x1], [x0, y0, x1, y1]


def detect_spread_split_x(img: np.ndarray, min_aspect: float = 1.18) -> int | None:
    """Detect vertical binding gutter X on double-page spreads without getting fooled by dark text lines."""
    h, w = img.shape[:2]
    if (w / float(max(1, h))) < min_aspect:
        return None

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    x_lo, x_hi = int(w * 0.36), int(w * 0.64)
    y_lo, y_hi = int(h * 0.12), int(h * 0.88)
    band = gray[y_lo:y_hi, x_lo:x_hi].astype(np.float32)

    # 1. Vertical gradient |dI/dx| is strong along the binding fold/edge
    gx = np.abs(cv2.Sobel(band, cv2.CV_32F, 1, 0, ksize=3)).mean(axis=0)
    # 2. Horizontal gradient |dI/dy| is strong on horizontal printed/written lines (penalize!)
    gy = np.abs(cv2.Sobel(band, cv2.CV_32F, 0, 1, ksize=3)).mean(axis=0)
    # 3. Column darkness (normalized 0..1, higher = darker)
    col_mean = band.mean(axis=0)
    darkness = (col_mean.max() - col_mean) / (col_mean.max() - col_mean.min() + 1e-5)

    def _norm(v: np.ndarray) -> np.ndarray:
        return (v - v.min()) / (v.max() - v.min() + 1e-5)

    # Smooth profiles (narrow window ~1.2% of width)
    k = max(5, int(w * 0.012) | 1)
    kernel = np.ones(k, dtype=np.float32) / float(k)
    gx_s = np.convolve(_norm(gx), kernel, mode="same")
    gy_s = np.convolve(_norm(gy), kernel, mode="same")
    dk_s = np.convolve(darkness, kernel, mode="same")

    # Gentle center preference so extreme band edges don't win ties
    xs = np.linspace(-1.0, 1.0, len(col_mean), dtype=np.float32)
    center_bonus = 1.0 - 0.35 * (xs ** 2)

    # Binding spine = strong vertical edge + dark shadow - horizontal text lines
    gutter_score = (0.55 * gx_s + 0.45 * dk_s - 0.60 * gy_s) * center_bonus
    return x_lo + int(np.argmax(gutter_score))


def estimate_skew_angle(gray: np.ndarray, max_angle: float = 8.0, step: float = 0.5) -> float:
    """Estimate slight page skew (+/-max_angle) via horizontal projection variance."""
    h, w = gray.shape
    scale = min(1.0, 600.0 / max(h, w))
    small = cv2.resize(gray, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    # Invert adaptive threshold so ink = 1, paper = 0
    inv = cv2.adaptiveThreshold(small, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 25, 12)
    ch, cw = inv.shape
    center = (cw / 2.0, ch / 2.0)

    best_angle = 0.0
    best_score = -1.0
    angles = np.arange(-max_angle, max_angle + 1e-6, step)
    for ang in angles:
        mat = cv2.getRotationMatrix2D(center, float(ang), 1.0)
        rot = cv2.warpAffine(inv, mat, (cw, ch), flags=cv2.INTER_NEAREST, borderValue=0)
        proj = rot.sum(axis=1, dtype=np.float64)
        score = float(np.var(proj))
        if score > best_score:
            best_score = score
            best_angle = float(ang)
    return round(best_angle, 2)


def rotate_bound_preserve(img: np.ndarray, angle: float) -> np.ndarray:
    if abs(angle) < 0.4:
        return img
    h, w = img.shape[:2]
    mat = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 1.0)
    return cv2.warpAffine(img, mat, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def enhance_contrast_clahe(img: np.ndarray, clip_limit: float = 1.8, tile_grid: int = 8) -> np.ndarray:
    """Gentle LAB-space CLAHE that boosts faded archival ink while keeping color/grayscale."""
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=clip_limit, tileGridSize=(tile_grid, tile_grid))
    l_enh = clahe.apply(l_ch)
    merged = cv2.merge((l_enh, a_ch, b_ch))
    return cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)


def process_scan(
    src_path: Path,
    out_dir: Path,
    split_spreads: bool = True,
    deskew: bool = True,
    clahe_clip: float = 1.8,
    overlap_ratio: float = 0.02,
    jpeg_quality: int = 88,
    min_aspect: float = 1.18,
) -> dict[str, Any]:
    img = imread_unicode(src_path)
    orig_h, orig_w = img.shape[:2]
    cropped, crop_box = crop_dark_borders(img)
    gray_full = cv2.cvtColor(cropped, cv2.COLOR_BGR2GRAY)
    metrics = measure_text_activity(gray_full)
    page_class = classify_page(metrics)
    blank = (page_class == "truly_blank")

    record: dict[str, Any] = {
        "source": src_path.name,
        "orig_size": [orig_w, orig_h],
        "crop_box": crop_box,
        "metrics": metrics,
        "page_class": page_class,
        "is_blank": blank,
        "split_x": None,
        "outputs": [],
    }

    split_x = detect_spread_split_x(cropped, min_aspect=min_aspect) if split_spreads else None
    record["split_x"] = split_x

    parts: list[tuple[str, np.ndarray]] = []
    if split_x is not None:
        cw = cropped.shape[1]
        ov = max(8, int(cw * overlap_ratio))
        left = cropped[:, : min(cw, split_x + ov)]
        right = cropped[:, max(0, split_x - ov) :]
        parts.append((f"{src_path.stem}_L.jpg", left))
        parts.append((f"{src_path.stem}_R.jpg", right))
    else:
        parts.append((f"{src_path.stem}_clean.jpg", cropped))

    for out_name, part in parts:
        p_gray = cv2.cvtColor(part, cv2.COLOR_BGR2GRAY)
        p_metrics = measure_text_activity(p_gray)
        angle = estimate_skew_angle(p_gray) if deskew else 0.0
        deskewed = rotate_bound_preserve(part, angle) if deskew else part
        enhanced = enhance_contrast_clahe(deskewed, clip_limit=clahe_clip) if clahe_clip > 0 else deskewed
        out_path = out_dir / out_name
        nbytes = imwrite_unicode_atomic(out_path, enhanced, jpeg_quality=jpeg_quality)
        eh, ew = enhanced.shape[:2]
        record["outputs"].append(
            {
                "file": out_name,
                "size": [ew, eh],
                "bytes": nbytes,
                "skew_deg": angle,
                "metrics": p_metrics,
                "page_class": classify_page(p_metrics),
                "is_blank_half": is_blank_page(p_metrics),
            }
        )
    return record




def sauvola_binarize(
    gray: np.ndarray,
    window_size: int | None = None,
    k: float = 0.34,
    r_val: float = 128.0,
    normalize_illumination: bool = True,
    min_speck_area: int = 15,
) -> np.ndarray:
    """Scale-normalized dual-channel Sauvola binarization with illumination division & speck removal.

    For layout/gutter/line geometry only — NEVER send 1-bit B&W directly to HTR.
    """
    h, w_img = gray.shape[:2]
    if window_size is None or window_size <= 0:
        win = int(max(31, min(101, int(0.025 * min(h, w_img)))))
    else:
        win = int(window_size)
    win = max(3, win | 1)

    g = gray.astype(np.float32)
    if normalize_illumination:
        bg_k = max(31, (win * 2) | 1)
        bg = cv2.GaussianBlur(g, (bg_k, bg_k), 0)
        g = np.clip((g / np.maximum(bg, 1.0)) * 220.0, 0.0, 255.0)

    mean = cv2.boxFilter(g, cv2.CV_32F, (win, win), borderType=cv2.BORDER_REPLICATE)
    sq_mean = cv2.boxFilter(g * g, cv2.CV_32F, (win, win), borderType=cv2.BORDER_REPLICATE)
    var = np.maximum(0.0, sq_mean - mean * mean)
    std = np.sqrt(var)
    thresh = mean * (1.0 + k * ((std / r_val) - 1.0))
    binary = np.where(g > thresh, 255, 0).astype(np.uint8)

    if min_speck_area > 0:
        ink = (binary == 0).astype(np.uint8)
        n_labels, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
        if n_labels > 1:
            small = np.where(stats[1:, cv2.CC_STAT_AREA] < min_speck_area)[0] + 1
            if small.size > 0:
                mask = np.isin(labels, small)
                binary[mask] = 255
    return binary


def find_gutter_dp_seam(img: np.ndarray, band_ratio: float = 0.24) -> int:
    """Find minimum-cost vertical gutter seam via dynamic programming on Sauvola ink mask."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    h, w = gray.shape[:2]
    x0 = max(0, int(w * (0.5 - band_ratio / 2.0)))
    x1 = min(w, int(w * (0.5 + band_ratio / 2.0)))
    band = gray[:, x0:x1]
    bw = band.shape[1]
    if bw < 8 or h < 8:
        return w // 2
    # Downsample vertically for fast DP while keeping horizontal precision
    step = max(1, h // 240)
    sub = band[::step, :]
    bin_mask = sauvola_binarize(sub, k=0.25, normalize_illumination=False, min_speck_area=0)
    ink_cost = (bin_mask == 0).astype(np.float32) * 10.0 + (255.0 - sub.astype(np.float32)) * 0.01
    # Gentle center bias
    xs = np.linspace(-1.0, 1.0, bw, dtype=np.float32)
    ink_cost += (xs * xs) * 0.5
    dp = ink_cost.copy()
    for r in range(1, dp.shape[0]):
        prev = dp[r - 1]
        left = np.concatenate(([1e9], prev[:-1]))
        right = np.concatenate((prev[1:], [1e9]))
        dp[r] += np.minimum(prev, np.minimum(left, right))
    best_col = int(np.argmin(dp[-1]))
    return x0 + best_col


def crop_header_strip(img: np.ndarray, top_ratio: float = 0.28) -> np.ndarray:
    """Crop top parish/village header strip (default 28%, retry 40% on blank/boilerplate)."""
    h, w = img.shape[:2]
    crop_h = max(64, int(h * float(top_ratio)))
    return img[0:min(h, crop_h), 0:w].copy()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("inputs", nargs="+", type=Path, help="Scan image file(s) or folder(s)")
    p.add_argument("--out", type=Path, required=True, help="Output directory for preprocessed scans")
    p.add_argument("--no-split", action="store_true", help="Disable double-page spread splitting")
    p.add_argument("--no-deskew", action="store_true", help="Disable skew correction")
    p.add_argument("--clahe-clip", type=float, default=1.8, help="LAB CLAHE clip limit (0 to disable)")
    p.add_argument("--min-aspect", type=float, default=1.18, help="Min width/height aspect ratio to trigger spread split")
    p.add_argument("--quality", type=int, default=88, help="Output JPEG quality (default 88)")
    p.add_argument("--emit-headers", action="store_true", help="Also emit top-22%% header crops for cheap triage")
    p.add_argument("--manifest", type=Path, help="Optional JSON report path")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    files: list[Path] = []
    for inp in args.inputs:
        if inp.is_file() and inp.suffix.lower() in IMAGE_EXTS:
            files.append(inp)
        elif inp.is_dir():
            files.extend(sorted(c for c in inp.iterdir() if c.is_file() and c.suffix.lower() in IMAGE_EXTS))

    results: list[dict[str, Any]] = []
    for f in files:
        rec = process_scan(
            f,
            args.out,
            split_spreads=not args.no_split,
            deskew=not args.no_deskew,
            clahe_clip=args.clahe_clip,
            jpeg_quality=args.quality,
            min_aspect=args.min_aspect,
        )
        results.append(rec)
        print(
            f"[OK] {f.name}: {rec['orig_size'][0]}x{rec['orig_size'][1]} -> "
            f"blank={rec['is_blank']} split_x={rec['split_x']} outputs={len(rec['outputs'])}"
        )

    if args.manifest:
        args.manifest.parent.mkdir(parents=True, exist_ok=True)
        mf_body = json.dumps(results, ensure_ascii=False, indent=2) + "\n"
        fd, tmp_mf = tempfile.mkstemp(prefix=f".{args.manifest.name}.", suffix=".tmp", dir=str(args.manifest.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(mf_body)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_mf, args.manifest)
        except Exception:
            Path(tmp_mf).unlink(missing_ok=True)
            raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
