## Summary

## Pre-Merge Privacy & Quality Checklist
- [ ] Contains **zero** real family data, living relatives' PII, archival scans, personal emails, or hardcoded local paths.
- [ ] `python lineage.py quality` passes with `0` findings.
- [ ] `python lineage.py leak-scan --mode all --cutoff-years 105` passes with `0` violations.
- [ ] `python lineage.py test` passes 100% on synthetic `sample_data/`.
