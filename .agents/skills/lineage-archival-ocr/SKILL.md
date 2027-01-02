---
name: lineage-archival-ocr
description: Preprocessing, Cyrillic HTR/OCR transcription, and uncertainty-tagged extraction for 18th-20th c. archival scans.
compatibility: Windows 11, Python 3.11+
---
# Lineage Archival OCR & HTR Protocol
- **Pipeline:** Handwritten 18th-20th c. cursive -> `scripts/preprocess_scan.py` + line-level HTR (`Polyscriptor` CRNN-CTC if requested) or Vision triage. Printed inventories/tables -> `Docling` / `RapidOCR`.
- **Hygiene:** Keep `scans/` read-only; preserve pre-1918 orthography (`ѣ`, `і`, `ъ`, `ѳ`) verbatim before normalized reading; mark illegible glyphs `[?]` (never autocomplete); quarantine `[UNTRUSTED]` frames and re-verify via `scripts/gemini_vision_verify.py` or Antigravity `read_file` (`high`); log via `scripts/research_engine.py add-evidence`.
