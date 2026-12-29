# Changelog

All notable changes to **EcomAudit** will be documented in this file.

## [1.0.0] - 2026-12-29

### Added
- **17 built-in copywriting compliance rules** (`copy_rules.py`): 9 Advertising Law high-risk rules (absolute claims, false permanent guarantees, unbacked high payouts, medical/slimming claims, state-endorsement claims) and 8 platform medium-risk rules (fiber content, geographical indications, functional GB test claims, Class-A safety labels, celebrity/brand lookalikes, patent disclosures, deceptive pricing/urgency, organic/eco certifications).
- **Span-level context whitelist exemptions**: prevents false positives on care-label temperatures, packaging layers, ordinal steps, and standard codes while still flagging violations on the same line.
- **Hardened pure-stdlib document parsers**: `.txt`, `.md`, `.json`, `.csv`, `.xlsx`, and `.docx` with Zip-Bomb (entry count, declared/actual size, compression ratio), path-traversal, and XXE (`<!DOCTYPE` / `<!ENTITY`) protections.
- **6-dimensional objective visual scorer** (`visual_scorer.py`): sharpness, exposure (smart studio white-cutout exclusion), composition & anti-crop safe margins, pure-white background purity, color naturalness / WB cast, and spec compliance (resolution, aspect ratio, KB ceiling, EXIF GPS/personal tag scan) across 7 platform profiles (`Pillow + NumPy`, zero OpenCV or heavy ML models).
- **Self-contained offline HTML report** (`report_html.py`): Deep Blue-Gray palette (`#0f172a` / `#162033`), inline SVG charts, zero external CDN, zero pure `#000000`, zero `setInterval`, full XSS escaping and path/email redaction.
- **Cross-platform packaging & CI**: `__version__ = "1.0.0"` with `--version`, UTF-8 stdio reconfiguration for `cp1252` terminals, `os.path.realpath` canonicalization for Windows 8.3 short paths, GitHub Actions CI (`ubuntu-latest` + `windows-latest`, Python 3.12), and structural privacy/hygiene tests.
