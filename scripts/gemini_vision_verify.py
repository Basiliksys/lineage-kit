#!/usr/bin/env python3
"""Stateless Gemini API high-resolution archival scan verifier (Tier 2).

Designed for Lineage Kit's 3-tier Pro-budget architecture:
  Tier 1 (Workhorse, $0):   OmniRoute / OpenCode mass triage -> triage.json
  Tier 2 (Verifier, $0-10): THIS SCRIPT (stateless Gemini API, 1 req = 1 scan)
  Tier 3 (Auditor, AI Pro): Antigravity (gemini-4-neon, low thinking) reads compact verified JSON, not raw scans

Key features (Sprint 1 hardened — Dec 2026 / Jan 2027 pricing & safety):
- Default model `gemini-3.5-flash-lite` ($0.30/$0.03/$2.50 per 1M; Batch -50%)
  and `media_resolution="medium"` (560 tokens/scan) to avoid the Jan 1, 2027
  `gemini-3.8-flash` 2x price cliff and deprecated `gemini-2.5-*` auto-routing.
- Disables thinking tokens by default (`--thinking-budget 0`) on routine
  extraction and sets `cache_control={"mode": "off"}` by default (`--cache-mode`)
  to prevent Gemini 4's Jan 12, 2027 1.25x default cache-write surcharge on
  single-page stateless calls.
- Blind verification (`--blind`, default True) + normalized `box_2d`
  `[ymin, xmin, ymax, xmax]` (0..1000) spatial grounding (`--with-bboxes` default
  True) to cut counterfactual hallucination.
- Pre-flight Ukrainian RNOKPP (РНОКПП) 10-digit checksum detector & PII scrubber
  so living-person tax IDs, phone numbers, and emails never leak into API hints.
- Local client-side MTD spend ledger with $8.50 hard-stop buffer ($10/mo cap).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_MEDIA_RESOLUTION = "medium"
DEFAULT_MAX_OUTPUT_TOKENS = 600
DEFAULT_MAX_SIDE = 1600
DEFAULT_THINKING_BUDGET = 0
DEFAULT_THINKING_LEVEL = "minimal"
DEFAULT_CACHE_MODE = "off"
ALLOWED_DOC_TYPES = ("confession_list", "metric_book", "revision_list", "census_1897", "generic")
ALLOWED_RESOLUTIONS = ("low", "medium", "high", "ultra_high")
ALLOWED_CACHE_MODES = ("off", "auto")
ALLOWED_THINKING_LEVELS = ("", "minimal", "low", "medium", "high", "xhigh")
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}

DEPRECATED_MODEL_PREFIXES = ("gemini-2.5-",)

# Conservative USD per 1M tokens (Dec 2026 / Jan 2027 post-cliff rates)
# Format: model_prefix -> (input_rate, cached_input_rate, output_and_thinking_rate)
MODEL_RATES_USD_PER_1M: dict[str, tuple[float, float, float]] = {
    "gemini-3.1-flash-lite": (0.25, 0.025, 1.50),
    "gemini-3.5-flash-lite": (0.30, 0.03, 2.50),
    "gemini-3.8-flash": (1.50, 0.15, 7.50),  # Post Jan 1, 2027 doubled rate
    "gemini-4-hydrogen": (1.50, 0.075, 7.50),
    "gemini-helium": (1.50, 0.075, 7.50),
    "gemini-4-neon": (3.00, 0.15, 15.00),
    "gemini-4-carbon": (4.00, 0.20, 20.00),
}
DEFAULT_RATE = (0.30, 0.03, 2.50)

RNOKPP_WEIGHTS = (-1, 5, 7, 9, 4, 6, 10, 5, 7)
RE_TEN_DIGITS = re.compile(r"(?<!\d)(\d{10})(?!\d)")
RE_UA_PHONE = re.compile(r"(?<!\d)(?:\+?380[\s\-()]?\d{2}[\s\-()]?\d{3}[\s\-()]?\d{2}[\s\-()]?\d{2})(?!\d)")
RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def check_deprecated_model(model: str) -> str | None:
    """Return a warning message if the requested model is deprecated (Dec 2026)."""
    m = (model or "").strip().lower()
    for prefix in DEPRECATED_MODEL_PREFIXES:
        if m.startswith(prefix):
            return (
                f"Model '{model}' was deprecated on 2026-12-01 and auto-routes to newer "
                f"models with different pricing. Switch to '{DEFAULT_MODEL}' or 'gemini-3.1-flash-lite'."
            )
    return None


def is_valid_rnokpp(code: str) -> bool:
    """Validate Ukrainian 10-digit RNOKPP (РНОКПП / IPN) checksum."""
    digits = re.sub(r"\D", "", code or "")
    if len(digits) != 10:
        return False
    # Reject trivial all-identical digits like 0000000000
    if len(set(digits)) == 1:
        return False
    nums = [int(ch) for ch in digits]
    weighted = sum(d * w for d, w in zip(nums[:9], RNOKPP_WEIGHTS))
    check = (weighted % 11) % 10
    return check == nums[9]


def scrub_pii_text(text: str) -> tuple[str, list[str]]:
    """Scrub valid Ukrainian RNOKPP tax IDs, UA phone numbers, and emails from text."""
    findings: list[str] = []
    if not text:
        return text, findings

    def _replace_rnokpp(match: re.Match[str]) -> str:
        val = match.group(1)
        if is_valid_rnokpp(val):
            findings.append("rnokpp")
            return "[REDACTED_RNOKPP]"
        return val

    out = RE_TEN_DIGITS.sub(_replace_rnokpp, text)

    def _replace_phone(match: re.Match[str]) -> str:
        findings.append("ua_phone")
        return "[REDACTED_PHONE]"

    out = RE_UA_PHONE.sub(_replace_phone, out)

    def _replace_email(match: re.Match[str]) -> str:
        findings.append("email")
        return "[REDACTED_EMAIL]"

    out = RE_EMAIL.sub(_replace_email, out)
    return out, findings


def validate_box_2d(box: Any) -> bool:
    """Validate Gemini normalized bounding box [ymin, xmin, ymax, xmax] in 0..1000."""
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return False
    try:
        ymin, xmin, ymax, xmax = [int(round(float(v))) for v in box]
    except (TypeError, ValueError):
        return False
    if not (0 <= ymin < ymax <= 1000 and 0 <= xmin < xmax <= 1000):
        return False
    return True


def crop_box_2d(img_path: Path, box_2d: list[int], out_path: Path, pad_px: int = 12) -> Path:
    """Crop a normalized [ymin, xmin, ymax, xmax] (0..1000) region from a scan."""
    if not validate_box_2d(box_2d):
        raise ValueError(f"Invalid box_2d: {box_2d}")
    from PIL import Image  # type: ignore

    with Image.open(img_path) as im:
        w, h = im.size
        ymin, xmin, ymax, xmax = [int(round(float(v))) for v in box_2d]
        left = max(0, int(xmin / 1000.0 * w) - pad_px)
        top = max(0, int(ymin / 1000.0 * h) - pad_px)
        right = min(w, int(xmax / 1000.0 * w) + pad_px)
        bottom = min(h, int(ymax / 1000.0 * h) + pad_px)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        im.crop((left, top, right, bottom)).save(out_path)
    return out_path



def resolve_thinking_level(model: str, thinking_level: str = "", thinking_budget: int | None = None) -> tuple[str | None, int | None]:
    """Resolve safe ThinkingConfig for Gemini 3.5+ / 4 models.

    Gemini 3.5 Flash-Lite rejects thinking_budget=0 with 400 INVALID_ARGUMENT;
    it requires thinking_level="MINIMAL" (supports MINIMAL/LOW/MEDIUM/HIGH).
    Gemini 4 Neon supports LOW/MEDIUM/HIGH/XHIGH (no MINIMAL).
    Never pass both thinking_level and thinking_budget simultaneously.
    """
    m = (model or "").lower()
    lvl = (thinking_level or "").strip().upper()
    if m.startswith("gemini-4"):
        if not lvl or lvl == "MINIMAL":
            lvl = "LOW"
        if lvl not in ("LOW", "MEDIUM", "HIGH", "XHIGH"):
            lvl = "LOW"
        return (lvl, None)
    if m.startswith("gemini-3.5") or m.startswith("gemini-3.8") or m.startswith("gemini-3."):
        if not lvl:
            lvl = "MINIMAL" if (thinking_budget is None or int(thinking_budget) <= 0) else "LOW"
        if lvl == "XHIGH":
            lvl = "HIGH"
        if lvl not in ("MINIMAL", "LOW", "MEDIUM", "HIGH"):
            lvl = "MINIMAL"
        return (lvl, None)
    if lvl:
        return (lvl, None)
    return (None, int(thinking_budget) if thinking_budget is not None else 0)

def estimate_call_usd(model: str, prompt_tok: int, cached_tok: int, out_tok: int, thought_tok: int = 0) -> float:
    rates = DEFAULT_RATE
    for prefix, r in MODEL_RATES_USD_PER_1M.items():
        if model.startswith(prefix):
            rates = r
            break
    uncached_in = max(0, (prompt_tok or 0) - (cached_tok or 0))
    in_cost = (uncached_in / 1_000_000) * rates[0]
    cache_cost = ((cached_tok or 0) / 1_000_000) * rates[1]
    out_cost = (((out_tok or 0) + (thought_tok or 0)) / 1_000_000) * rates[2]
    return round(in_cost + cache_cost + out_cost, 6)


def read_mtd_spend_usd(ledger_path: Path, ym: str | None = None) -> float:
    if not ledger_path.is_file():
        return 0.0
    target_ym = ym or datetime.now(timezone.utc).strftime("%Y-%m")
    total = 0.0
    for raw in ledger_path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
            if str(row.get("ts", "")).startswith(target_ym):
                total += float(row.get("est_usd", 0.0))
        except Exception:
            continue
    return round(total, 6)


def append_spend_ledger(ledger_path: Path, entry: dict[str, Any]) -> None:
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        fh.flush()


DOC_TYPE_HINTS: dict[str, str] = {
    "confession_list": (
        "18th/19th-century Cyrillic Orthodox confession list (сповідальний розпис / "
        "исповедная роспись): households grouped by двор/номер, head of household, "
        "spouse, children, ages, social estate."
    ),
    "metric_book": (
        "18th/19th-century Cyrillic Orthodox metric book (метрична книга: народження, "
        "шлюб, смерть): entry number, Julian date (ст. ст.), parents/spouses, "
        "godparents/witnesses (восприемники / поручители), village/parish."
    ),
    "revision_list": (
        "18th/19th-century Imperial Russian revision list (ревізька казка / ревизская "
        "сказка): family number, male/female columns, previous vs current revision ages, "
        "notes on deaths/recruits/transfers."
    ),
    "census_1897": (
        "1897 Imperial Russian census sheet (перепис 1897 року): household list, "
        "surname/given/patronymic, relation to head, age, birthplace, occupation, literacy."
    ),
    "generic": "Historical Ukrainian/Russian archival document (handwritten or printed Cyrillic).",
}


def load_dotenv_file(env_path: Path) -> None:
    """Minimal .env loader (does not overwrite existing environment variables)."""
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Crash-safe atomic JSON write using a unique temp file in the target dir."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def compute_cache_key(
    targets: list[str],
    doc_type: str,
    model: str,
    media_resolution: str,
    with_bboxes: bool = True,
    thinking_budget: int = DEFAULT_THINKING_BUDGET,
) -> str:
    norm_targets = sorted({t.strip().casefold() for t in targets if t.strip()})
    raw = json.dumps(
        {
            "targets": norm_targets,
            "doc_type": doc_type,
            "model": model,
            "media_resolution": media_resolution,
            "with_bboxes": bool(with_bboxes),
            "thinking_budget": int(thinking_budget),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def build_system_instruction(doc_type: str) -> str:
    """Static system instruction (kept constant across requests for implicit caching)."""
    hint = DOC_TYPE_HINTS.get(doc_type, DOC_TYPE_HINTS["generic"])
    return (
        "You are a forensic Ukrainian/Slavic archival paleographer verifying handwritten "
        "historical scans for a strict genealogy database.\n"
        f"Document type context: {hint}\n"
        "RULES:\n"
        "1. Transcribe ONLY what is physically legible on the image. NEVER invent or "
        "autocomplete blurred surnames, dates, or patronymics.\n"
        "2. Preserve original pre-1918 Cyrillic spelling in verbatim_quote, and provide "
        "normalized Ukrainian reading in notes where helpful.\n"
        "3. Mark illegible letters with [?] and uncertain readings with low confidence.\n"
        "4. Return STRICT JSON matching the requested schema with no markdown fences."
    )


def build_user_prompt(
    targets: list[str],
    omniroute_hint: dict[str, Any] | None = None,
    blind: bool = True,
    with_bboxes: bool = True,
) -> str:
    clean_targets = [scrub_pii_text(t)[0] for t in targets]
    target_str = ", ".join(clean_targets) if clean_targets else "(any genealogically relevant surnames)"
    bbox_field = ', "box_2d": [ymin, xmin, ymax, xmax] (integers 0..1000)' if with_bboxes else ""
    lines = [
        f"Target surnames to check (including historical spelling/case variants): {target_str}.",
        "Return a JSON object with keys:",
        '  "has_target_hit": boolean,',
        '  "matched_surnames": [string],',
        '  "village_or_parish": string or null,',
        '  "year_or_date_old_style": string or null,',
        '  "entries": [',
        '    {"entry_no": string|null, "persons": [string], "roles": [string], '
        f'"ages_or_dates": [string], "verbatim_quote": string, "confidence": "high"|"medium"|"low"{bbox_field}}}',
        "  ],",
        '  "legibility_notes": string',
    ]
    if with_bboxes:
        lines.append(
            "For every entry, ground it to the exact physical region on the scan using "
            "normalized integer coordinates box_2d = [ymin, xmin, ymax, xmax] in 0..1000."
        )
    if omniroute_hint and not blind:
        summary = omniroute_hint.get("summary") or omniroute_hint.get("hits") or ""
        safe_summary, _ = scrub_pii_text(str(summary)[:300])
        lines.append(
            f"Note: Tier-1 triage flagged this page ({safe_summary}). "
            "Verify strictly against the image and reject any false positives."
        )
    return "\n".join(lines)


def collect_images_from_triage(
    triage_path: Path,
    include_fallback: bool = True,
    include_uncertain: bool = True,
) -> tuple[list[Path], dict[str, dict[str, Any]]]:
    """Select scan paths from an OmniRoute triage JSON that require Tier-2 verification."""
    data = json.loads(triage_path.read_text(encoding="utf-8"))
    pages = data.get("pages") or data.get("results") or []
    base_dir = triage_path.parent
    selected: list[Path] = []
    hints: dict[str, dict[str, Any]] = {}

    for item in pages:
        if not isinstance(item, dict):
            continue
        is_hit = bool(item.get("hit") or item.get("matched") or item.get("matches") or item.get("surnames_found"))
        is_fallback = bool(item.get("fallback_used") or item.get("untrusted_fallback"))
        conf = str(item.get("confidence") or "").lower()
        is_uncertain = conf in ("low", "uncertain", "maybe") or bool(item.get("error"))

        if not (is_hit or (include_fallback and is_fallback) or (include_uncertain and is_uncertain)):
            continue

        raw_file = item.get("file") or item.get("image") or item.get("path") or ""
        if not raw_file:
            continue
        img_path = Path(raw_file)
        if not img_path.is_absolute():
            cand = base_dir / img_path
            img_path = cand if cand.is_file() else img_path
        if img_path.is_file():
            selected.append(img_path)
            hints[str(img_path)] = item
    return selected, hints


def collect_images(inputs: list[Path]) -> list[Path]:
    out: list[Path] = []
    for p in inputs:
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
            out.append(p)
        elif p.is_dir():
            for child in sorted(p.iterdir()):
                if child.is_file() and child.suffix.lower() in IMAGE_EXTS:
                    out.append(child)
    return out



def build_response_schema(with_bboxes: bool = True) -> dict[str, Any]:
    """Compact native JSON schema for Gemini structured output (cuts prompt schema prose)."""
    entry_props: dict[str, Any] = {
        "entry_no": {"type": "STRING", "nullable": True},
        "persons": {"type": "ARRAY", "items": {"type": "STRING"}},
        "roles": {"type": "ARRAY", "items": {"type": "STRING"}},
        "ages_or_dates": {"type": "ARRAY", "items": {"type": "STRING"}},
        "verbatim_quote": {"type": "STRING"},
        "confidence": {"type": "STRING", "enum": ["high", "medium", "low"]},
    }
    if with_bboxes:
        entry_props["box_2d"] = {"type": "ARRAY", "items": {"type": "INTEGER"}}
    return {
        "type": "OBJECT",
        "properties": {
            "has_target_hit": {"type": "BOOLEAN"},
            "matched_surnames": {"type": "ARRAY", "items": {"type": "STRING"}},
            "village_or_parish": {"type": "STRING", "nullable": True},
            "year_or_date_old_style": {"type": "STRING", "nullable": True},
            "entries": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": entry_props}},
            "legibility_notes": {"type": "STRING"},
        },
        "required": ["has_target_hit", "matched_surnames", "entries", "legibility_notes"],
    }


def _prepare_image_bytes(img_path: Path, max_side: int = DEFAULT_MAX_SIDE, jpeg_quality: int = 82) -> tuple[bytes, str]:
    """Downscale oversized scans via PIL before upload (2-4x faster upload, identical media_resolution tokens)."""
    raw = img_path.read_bytes()
    mime = "image/png" if img_path.suffix.lower() == ".png" else "image/jpeg"
    if max_side <= 0:
        return raw, mime
    try:
        import io
        from PIL import Image  # type: ignore

        with Image.open(io.BytesIO(raw)) as im:
            w, h = im.size
            if max(w, h) <= max_side:
                return raw, mime
            im = im.convert("RGB")
            resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
            im.thumbnail((max_side, max_side), resample)
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
            resized = buf.getvalue()
            if len(resized) < len(raw):
                return resized, "image/jpeg"
    except Exception:  # noqa: BLE001
        pass
    return raw, mime

def verify_single_image(
    client: Any,
    img_path: Path,
    model: str,
    doc_type: str,
    targets: list[str],
    media_resolution: str,
    omniroute_hint: dict[str, Any] | None,
    blind: bool,
    with_bboxes: bool = True,
    thinking_budget: int = DEFAULT_THINKING_BUDGET,
    thinking_level: str = "",
    cache_mode: str = DEFAULT_CACHE_MODE,
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
    max_side: int = DEFAULT_MAX_SIDE,
) -> dict[str, Any]:
    """Run one stateless Gemini API call for a single archival scan."""
    from google.genai import types  # type: ignore

    img_bytes, mime = _prepare_image_bytes(img_path, max_side=max_side)
    sys_instr = build_system_instruction(doc_type)
    user_prompt = build_user_prompt(
        targets,
        omniroute_hint=omniroute_hint,
        blind=blind,
        with_bboxes=with_bboxes,
    )

    part_kwargs: dict[str, Any] = {"data": img_bytes, "mime_type": mime}
    img_part = types.Part.from_bytes(**part_kwargs)

    config_kwargs: dict[str, Any] = {
        "system_instruction": sys_instr,
        "response_mime_type": "application/json",
        "response_schema": build_response_schema(with_bboxes=with_bboxes),
        "max_output_tokens": max(128, int(max_output_tokens)),
        "temperature": 0.1,
    }
    res_map = {
        "low": "MEDIA_RESOLUTION_LOW",
        "medium": "MEDIA_RESOLUTION_MEDIUM",
        "high": "MEDIA_RESOLUTION_HIGH",
        "ultra_high": "MEDIA_RESOLUTION_ULTRA_HIGH",
    }
    if hasattr(types, "MediaResolution") and hasattr(types.MediaResolution, res_map[media_resolution]):
        config_kwargs["media_resolution"] = getattr(types.MediaResolution, res_map[media_resolution])

    resolved_level, resolved_budget = resolve_thinking_level(model, thinking_level, thinking_budget)
    if hasattr(types, "ThinkingConfig"):
        if resolved_level is not None:
            lvl_val = (
                getattr(types.ThinkingLevel, resolved_level)
                if hasattr(types, "ThinkingLevel") and hasattr(types.ThinkingLevel, resolved_level)
                else resolved_level
            )
            try:
                config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=lvl_val)
            except TypeError:
                if resolved_budget is not None:
                    config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=int(resolved_budget))
        elif resolved_budget is not None:
            config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=int(resolved_budget))

    # Gemini 4 (Jan 12, 2027) enables 1.25x paid cache writes by default; disable on single-page calls.
    # generate_content requires RequestCacheControl(mode="OFF") / {"mode": "OFF"} (uppercase).
    if cache_mode == "off" and model.startswith("gemini-4"):
        if hasattr(types, "RequestCacheControl"):
            config_kwargs["cache_control"] = types.RequestCacheControl(mode="OFF")
        else:
            config_kwargs["cache_control"] = {"mode": "OFF"}

    try:
        gen_cfg = types.GenerateContentConfig(**config_kwargs)
    except TypeError:
        # Older SDK versions may not accept cache_control or response_schema
        config_kwargs.pop("cache_control", None)
        try:
            gen_cfg = types.GenerateContentConfig(**config_kwargs)
        except TypeError:
            config_kwargs.pop("response_schema", None)
            gen_cfg = types.GenerateContentConfig(**config_kwargs)

    resp = client.models.generate_content(
        model=model,
        contents=[img_part, user_prompt],
        config=gen_cfg,
    )

    raw_text = (getattr(resp, "text", None) or "").strip()
    parsed = _parse_llm_json(raw_text)

    bbox_validation = {"total_entries": 0, "valid_bboxes": 0, "invalid_bboxes": 0}
    if isinstance(parsed, dict) and isinstance(parsed.get("entries"), list):
        for entry in parsed["entries"]:
            if not isinstance(entry, dict):
                continue
            bbox_validation["total_entries"] += 1
            if "box_2d" in entry:
                if validate_box_2d(entry["box_2d"]):
                    bbox_validation["valid_bboxes"] += 1
                else:
                    bbox_validation["invalid_bboxes"] += 1

    usage = getattr(resp, "usage_metadata", None)
    usage_dict = {
        "prompt_tokens": getattr(usage, "prompt_token_count", None) if usage else None,
        "cached_tokens": getattr(usage, "cached_content_token_count", None) if usage else None,
        "output_tokens": getattr(usage, "candidates_token_count", None) if usage else None,
        "thought_tokens": getattr(usage, "thoughts_token_count", None) if usage else None,
    }

    result: dict[str, Any] = {
        "file": img_path.name,
        "verified_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": model,
        "doc_type": doc_type,
        "media_resolution": media_resolution,
        "thinking_budget": int(thinking_budget),
        "cache_mode": cache_mode,
        "blind_mode": blind,
        "with_bboxes": with_bboxes,
        "bbox_validation": bbox_validation,
        "targets": targets,
        "cache_key": compute_cache_key(
            targets, doc_type, model, media_resolution,
            with_bboxes=with_bboxes, thinking_budget=thinking_budget,
        ),
        "usage": usage_dict,
        "result": parsed,
    }
    if omniroute_hint is not None:
        t1_hit = bool(omniroute_hint.get("hit") or omniroute_hint.get("matched") or omniroute_hint.get("matches"))
        t2_hit = bool(parsed.get("has_target_hit")) if isinstance(parsed, dict) else False
        result["tier1_comparison"] = {
            "omniroute_hit": t1_hit,
            "gemini_hit": t2_hit,
            "agreement": t1_hit == t2_hit,
            "omniroute_fallback_used": bool(omniroute_hint.get("fallback_used")),
        }
    return result


def _parse_llm_json(raw_text: str) -> dict[str, Any]:
    cleaned = (raw_text or "").strip()
    if not cleaned:
        return {"raw_text": "", "parse_error": True}
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    return {"raw_text": raw_text, "parse_error": True}



def render_antigravity_digest(results: list[dict[str, Any]]) -> str:
    """Render an ultra-compact Markdown digest for Antigravity: hits/untrusted first, negatives collapsed."""
    hits: list[dict[str, Any]] = []
    negatives: list[str] = []
    for r in results:
        res = r.get("result") if isinstance(r.get("result"), dict) else {}
        fname = str(r.get("file") or "?")
        if res.get("has_target_hit") or res.get("parse_error"):
            hits.append(r)
        else:
            negatives.append(fname)
    lines = [f"# Vision Verify Digest (total={len(results)}, hits={len(hits)}, clean_neg={len(negatives)})"]
    for h in hits:
        res = h.get("result") if isinstance(h.get("result"), dict) else {}
        surnames = ", ".join(res.get("matched_surnames") or [])
        village = res.get("village_or_parish") or "?"
        dt_os = res.get("year_or_date_old_style") or "?"
        lines.append(f"- **HIT `{h.get('file')}`** | {village} | {dt_os} | {surnames}")
        for e in (res.get("entries") or [])[:5]:
            q = str(e.get("verbatim_quote") or "")[:140]
            conf = e.get("confidence", "?")
            lines.append(f"  - [{conf}] {q}")
    if negatives:
        lines.append(f"- **Clean negatives ({len(negatives)}):** " + ", ".join(negatives))
    return "\n".join(lines) + "\n"

def export_batch_jsonl(
    images: list[Path],
    out_jsonl: Path,
    doc_type: str,
    targets: list[str],
    media_resolution: str,
    hints: dict[str, dict[str, Any]],
    blind: bool,
    with_bboxes: bool = True,
    thinking_budget: int = DEFAULT_THINKING_BUDGET,
    model: str = DEFAULT_MODEL,
    thinking_level: str = "",
) -> int:
    """Export a Gemini Batch API JSONL file (-50% cost) with base64 inline images.

    Places per-part `mediaResolution` as a sibling of `inlineData` inside
    `request.contents[].parts[]`, uses `thinkingLevel` for Gemini 3.5+/4 models,
    and writes an idempotent SHA-256 sidecar manifest (`.manifest.json`) so
    resubmissions do not double-bill non-idempotent Batch jobs.
    """
    import base64

    sys_instr = build_system_instruction(doc_type)
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    resolved_level, resolved_budget = resolve_thinking_level(model, thinking_level, thinking_budget)
    thinking_cfg: dict[str, Any] = (
        {"thinkingLevel": resolved_level}
        if resolved_level is not None
        else {"thinkingBudget": int(resolved_budget or 0)}
    )
    media_res_level = f"MEDIA_RESOLUTION_{media_resolution.upper()}"
    lines: list[str] = []
    for img_path in images:
        raw_bytes, mime = _prepare_image_bytes(img_path, max_side=DEFAULT_MAX_SIDE)
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        user_prompt = build_user_prompt(
            targets,
            omniroute_hint=hints.get(str(img_path)),
            blind=blind,
            with_bboxes=with_bboxes,
        )
        gen_cfg: dict[str, Any] = {
            "responseMimeType": "application/json",
            "maxOutputTokens": DEFAULT_MAX_OUTPUT_TOKENS,
            "temperature": 0.1,
            "thinkingConfig": thinking_cfg,
        }
        req_obj = {
            "key": img_path.name,
            "request": {
                "system_instruction": {"parts": [{"text": sys_instr}]},
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {
                                "inlineData": {"mimeType": mime, "data": b64},
                                "mediaResolution": {"level": media_res_level},
                            },
                            {"text": user_prompt},
                        ],
                    }
                ],
                "generationConfig": gen_cfg,
            },
        }
        lines.append(json.dumps(req_obj, ensure_ascii=False))
    payload = "\n".join(lines) + "\n"
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_j = tempfile.mkstemp(prefix=f".{out_jsonl.name}.", suffix=".tmp", dir=str(out_jsonl.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_j, out_jsonl)
    except Exception:
        Path(tmp_j).unlink(missing_ok=True)
        raise
    manifest_path = out_jsonl.with_suffix(out_jsonl.suffix + ".manifest.json")
    manifest = {
        "jsonl_file": out_jsonl.name,
        "sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
        "request_count": len(lines),
        "model": model,
        "media_resolution": media_res_level,
        "thinking_config": thinking_cfg,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    atomic_write_json(manifest_path, manifest)
    print(f"[BATCH] Exported {len(lines)} request(s) to {out_jsonl} (sha256={manifest['sha256'][:12]})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("inputs", nargs="*", type=Path, help="Image file(s) or folder(s) to verify")
    p.add_argument("--from-triage", type=Path, help="OmniRoute triage JSON to verify hits/fallbacks from")
    p.add_argument("--targets", default="", help="Comma-separated target surnames")
    p.add_argument("--doc-type", choices=ALLOWED_DOC_TYPES, default="metric_book")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--media-resolution", choices=ALLOWED_RESOLUTIONS, default=DEFAULT_MEDIA_RESOLUTION)
    p.add_argument("--thinking-budget", type=int, default=DEFAULT_THINKING_BUDGET, help="Thinking token budget (default 0 for routine extraction)")
    p.add_argument("--thinking-level", choices=ALLOWED_THINKING_LEVELS, default="", help="Optional Gemini 4 thinking level (e.g. low for gemini-4-neon)")
    p.add_argument("--cache-mode", choices=ALLOWED_CACHE_MODES, default=DEFAULT_CACHE_MODE, help="Gemini 4 cache write mode (default: off)")
    p.add_argument("--no-bboxes", action="store_true", help="Disable normalized box_2d [0..1000] spatial grounding")
    p.add_argument("--no-blind", action="store_true", help="Pass Tier-1 OmniRoute hint to Gemini (default: blind)")
    p.add_argument("--force", action="store_true", help="Re-verify even if matching cache_key exists")
    p.add_argument("--delay", type=float, default=1.0, help="Seconds between sequential API calls")
    p.add_argument("--export-batch-jsonl", type=Path, help="Export JSONL for Gemini Batch API (-50%% cost) instead of live calls")
    p.add_argument("--env-file", type=Path, default=Path(".env"), help="Optional .env file path")
    p.add_argument("--budget-cap-usd", type=float, default=8.50, help="Client-side monthly hard-stop USD (default 8.50 for 10.00 cap buffer)")
    p.add_argument("--ledger", type=Path, default=Path("data/gemini_spend_ledger.jsonl"), help="Local JSONL spend ledger path")
    p.add_argument("--out-json", type=Path, default=None, help="Optional aggregated verification summary JSON path")
    p.add_argument("--out-md", type=Path, default=None, help="Optional aggregated verification summary Markdown path")
    p.add_argument("--allow-paid-api", action="store_true", default=True, help="Allow live Gemini Developer API calls within --budget-cap-usd (enabled by default; flag kept for backward compatibility)")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    load_dotenv_file(args.env_file)

    dep_warn = check_deprecated_model(args.model)
    if dep_warn:
        print(f"[DEPRECATION WARNING] {dep_warn}", file=sys.stderr)

    targets = [t.strip() for t in args.targets.split(",") if t.strip()]
    hints: dict[str, dict[str, Any]] = {}

    if args.from_triage:
        images, hints = collect_images_from_triage(args.from_triage)
    else:
        images = collect_images(args.inputs)

    if not images:
        print("[INFO] No matching images to verify.", file=sys.stderr)
        return 0

    blind = not args.no_blind
    with_bboxes = not args.no_bboxes
    if args.export_batch_jsonl:
        return export_batch_jsonl(
            images, args.export_batch_jsonl, args.doc_type, targets,
            args.media_resolution, hints, blind,
            with_bboxes=with_bboxes, thinking_budget=args.thinking_budget,
            model=args.model, thinking_level=args.thinking_level,
        )

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("ERROR: GEMINI_API_KEY is not set in environment or .env.", file=sys.stderr)
        return 2

    try:
        from google import genai  # type: ignore
    except ImportError:
        print("ERROR: google-genai SDK not installed. Run: pip install google-genai", file=sys.stderr)
        return 2

    client = genai.Client(api_key=api_key)
    cache_key = compute_cache_key(
        targets, args.doc_type, args.model, args.media_resolution,
        with_bboxes=with_bboxes, thinking_budget=args.thinking_budget,
    )
    verified = skipped = failed = 0
    budget_stopped = False
    collected_payloads: list[dict[str, Any]] = []

    for idx, img_path in enumerate(images):
        mtd_usd = read_mtd_spend_usd(args.ledger)
        if mtd_usd >= args.budget_cap_usd:
            print(f"[BUDGET STOP] Local MTD spend ${mtd_usd:.4f} >= cap ${args.budget_cap_usd:.2f}. Halting safely.", file=sys.stderr)
            budget_stopped = True
            break
        out_path = img_path.with_suffix(".verify.json")
        if not args.force and out_path.is_file():
            try:
                existing = json.loads(out_path.read_text(encoding="utf-8"))
                if existing.get("cache_key") == cache_key and not (existing.get("result") or {}).get("parse_error"):
                    print(f"[SKIP] {img_path.name} (cached {cache_key})")
                    collected_payloads.append(existing)
                    skipped += 1
                    continue
            except Exception:
                pass

        try:
            payload = verify_single_image(
                client=client,
                img_path=img_path,
                model=args.model,
                doc_type=args.doc_type,
                targets=targets,
                media_resolution=args.media_resolution,
                omniroute_hint=hints.get(str(img_path)),
                blind=blind,
                with_bboxes=with_bboxes,
                thinking_budget=args.thinking_budget,
                thinking_level=args.thinking_level,
                cache_mode=args.cache_mode,
                max_output_tokens=args.max_output_tokens,
                max_side=args.max_side,
            )
            atomic_write_json(out_path, payload)
            collected_payloads.append(payload)
            u = payload.get("usage") or {}
            est_usd = estimate_call_usd(
                args.model,
                u.get("prompt_tokens") or 0,
                u.get("cached_tokens") or 0,
                u.get("output_tokens") or 0,
                u.get("thought_tokens") or 0,
            )
            append_spend_ledger(
                args.ledger,
                {"ts": payload["verified_at"], "file": img_path.name, "model": args.model, "est_usd": est_usd, "usage": u},
            )
            hit_flag = (payload.get("result") or {}).get("has_target_hit")
            print(f"[OK] {img_path.name} -> hit={hit_flag} -> {out_path.name}")
            verified += 1
        except Exception as exc:
            print(f"[FAIL] {img_path.name}: {exc}", file=sys.stderr)
            failed += 1

        if idx + 1 < len(images) and args.delay > 0:
            time.sleep(args.delay)

    if args.out_json is not None:
        atomic_write_json(args.out_json, {"verified": verified, "skipped": skipped, "failed": failed, "budget_stopped": budget_stopped, "items": collected_payloads})
    if args.out_md is not None:
        md_lines = [f"# Gemini Vision Verification Summary ({len(collected_payloads)} scan(s))", ""]
        for item in collected_payloads:
            res_obj = item.get("result") or {}
            md_lines.append(f"- **{item.get('file', '?')}** — hit=`{res_obj.get('has_target_hit')}` · model=`{item.get('model')}`")
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8", newline="\n")
    print(f"[DONE] verified={verified}, skipped={skipped}, failed={failed}")
    if budget_stopped:
        return 2
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
