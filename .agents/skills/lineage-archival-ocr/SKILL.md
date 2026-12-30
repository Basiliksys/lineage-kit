---
name: lineage-archival-ocr
description: Guides preprocessing, local Cyrillic HTR/OCR transcription (Polyscriptor CRNN-CTC, Kraken, Docling), and uncertainty-tagged extraction for 18th-20th century Ukrainian, Russian, and Polish archival scans. Use when transcribing metric books, revision lists, or archival PDFs.
compatibility: Windows 11, Python 3.11+
---

# Lineage Archival OCR & HTR Protocol

## 1. Split Pipeline by Document Type

- **Handwritten 18th-20th c. metric books / revision lists (cursive / скоропис):** Do NOT rely on generic printed OCR or page-level VLMs alone. Use local line-level HTR (`Polyscriptor` with `CRNN-CTC` Ukrainian/Church Slavonic/Russian models on CPU, or `TrOCR` on GPU) paired with `scripts/preprocess_scan.py` for spread splitting and contrast cleanup.
- **Printed inventories (`описи`), catalogs, and typed 20th c. tables:** Use `Docling` or `PP-OCRv6` ONNX (`RapidOCR`) on CPU.

## 2. Strict Transcription Hygiene

1. Treat `scans/` as read-only source inputs; write transcriptions and triage JSON to separate output files.
2. Preserve original orthography verbatim (`ѣ`, `і`, `ъ`, `ѳ`) before adding normalized modern Ukrainian/Russian spellings.
3. Tag damaged, faded, or ambiguous glyphs as `[?]` or `[нерозбірливо]` — never auto-complete a surname or patronymic from context alone.
4. Quarantine outputs from untrusted vision models (`[UNTRUSTED]`) and re-verify candidate hits locally with `qwen3.5:4b` or `scripts/gemini_vision_verify.py`.
5. Record every verified archival transcription using `sources/templates/metric_record.md` and log it via `scripts/research_engine.py add-evidence`.
