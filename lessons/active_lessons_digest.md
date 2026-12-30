## VERIFIED_RULES (sha:8f10a4a7 | count:8)
- R03 [date_verify] Use UNR cutover 1918-02-16 O.S.->1918-03-01 N.S. for Right-Bank/Podillia/Kyiv; never hardcode +13d for 1800s.
- R04 [date_verify] When inferred birth year comes from age ending in 0 or 5, widen linkage window to +-5y as ABT/BET.
- R07 [gedcom_export] In GEDCOM 7.0 use UTF-8 only, JULIAN keyword (not @#DJULIAN@), ordered BET/AND, and SNOTE/pointer SOUR.
- R05 [slavic_linkage] Never auto-merge village namesakes (тезки) with conflicting house_number, spouse, or godparents; keep WARN.
- R06 [slavic_linkage] Stem -ський/-ська, -ов/-ова, -ін/-іна for blocking while preserving maiden TYPE BIRTH vs TYPE MARRIED.
- R01 [ocr_text] Keep raw pre-1918 text immutable; fold ѣ->е, ѳ->ф, ѵ->и, trailing ъ only in norm_key.
- R02 [ocr_text] Normalize Latin homoglyphs (A,B,C,E,H,K,M,O,P,T,X,i) inside Cyrillic tokens before indexing.
- R08 [lineage_mcp] Never invent unverified dates/parents or run bulk apply_edits on data/*.ged|jsonl; cite fond/opys/sprava.
