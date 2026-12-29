# EcomAudit

[![CI](https://github.com/3090568928-hub/EcomAudit/actions/workflows/ci.yml/badge.svg)](https://github.com/3090568928-hub/EcomAudit/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-38bdf8)
![Deps Pillow + NumPy](https://img.shields.io/badge/deps-Pillow%20%2B%20NumPy-10b981)
![License MIT](https://img.shields.io/badge/license-MIT-64748b)

Cross-platform **e-commerce apparel pre-listing dual compliance audit engine** powered by lightweight `Pillow + NumPy` and pure Python 3.12 standard library (zero OpenCV, zero heavy ML models, zero network calls).

跨平台**中国电商服装上架前双维合规体检引擎**：基于轻量 `Pillow + NumPy` 与纯 Python 3.12 标准库（零 OpenCV、零重型模型、零联网），一键完成 **17 组广告法与平台文案审稿** + **6 维主图视觉客观评分** + **深蓝灰离线交互报告导出**。

Repository / 仓库地址: [https://github.com/3090568928-hub/EcomAudit](https://github.com/3090568928-hub/EcomAudit)

---

## Dual Audit Pipeline / 双维体检流水线

```mermaid
flowchart LR
    A["Copy Docs (.txt/.md/.json/.csv/.xlsx/.docx)"] --> B["Hardened Stdlib Parser (Zip-Bomb + XXE Guard)"]
    B --> C["17-Rule Scanner + Span-Level Exemptions"]
    D["Product Images (.jpg/.png/.webp/.bmp)"] --> E["6-Dim Scorer (Pillow + NumPy, 7 Profiles)"]
    E --> F["EXIF GPS & Spec Gate"]
    C --> G["Unified Pre-Listing Report (JSON / Deep Blue-Gray Offline HTML)"]
    F --> G
```

---

## Built-in Copywriting Rules (17) / 内置 17 组文案合规规则

| Level / 级别 | Rule ID | Category / 类别 | Examples / 典型检出词 |
| :--- | :--- | :--- | :--- |
| HIGH (红线) | `AD-HIGH-001`..`003`, `008` | Absolute claims / 广告法绝对化用语 | 国家级、最高级、最佳、第一品牌、销量冠军、极致、顶级、独一无二 |
| HIGH (红线) | `AD-HIGH-004`..`006` | False absolute guarantees / 虚假绝对承诺 | 永久/永不起球、100%不褪色、零缩水、假一赔万 |
| HIGH (红线) | `AD-HIGH-007` | Medical/slimming claims / 医疗保健暗示 | 治过敏、医疗级、防辐射、瘦身燃脂、杀菌率100% |
| HIGH (红线) | `AD-HIGH-009` | Authority endorsement / 权威特供背书 | 国家免检、特供、专供、驰名商标、央视推荐 |
| MEDIUM (黄线) | `AD-MED-001`..`002` | Fiber & origin proof / 材质与产地佐证 | 纯棉/100%棉、新疆长绒棉、澳洲美利奴羊毛、匹马棉 |
| MEDIUM (黄线) | `AD-MED-003`..`004` | GB test & safety class / 国标功效与安全等级 | UPF50+、凉感、5A抗菌、A类婴幼儿标准、母婴级 |
| MEDIUM (黄线) | `AD-MED-005`..`006` | IP & patent disclosure / 肖像侵权与专利号 | 明星同款、大牌平替、专利设计/发明专利 |
| MEDIUM (黄线) | `AD-MED-007`..`008` | Pricing & certification / 价格促销与国际认证 | 限时最后一天、全网最低价、原价虚标、有机棉、OEKO-TEX |

- **Span-Level Exemptions / Span 级白名单豁免**: Automatically exempts care-label instructions (`最佳洗涤温度 30°C`), packaging layers (`第一层打包`), ordinal steps, and `GB/T` / `FZ/T` standard codes without masking real violations on the same line.
- **Custom Rules / 扩展规则**: Load shop-specific rules, whitelists, or `disable_ids` via `--rules custom_rules.json`.

---

## 6-Dimensional Visual Scoring & 7 Platform Profiles / 6 维主图视觉评分

| Dimension / 维度 | Objective Signals / 客观指标 |
| :--- | :--- |
| `sharpness` (清晰度/锐度) | Laplacian variance + foreground Tenengrad P90 gradient |
| `exposure` (曝光与死白死黑) | Dynamic range (`P95-P5`), dead-white (`>=254`) & dead-black (`<=2`) with white-bg cutout exclusion |
| `composition` (构图与防裁切) | Foreground bbox ratio (golden `45%~82%`) + safe border margins & anti-edge-touch check |
| `white_bg` (白底纯度/边框) | Corner & border `RGB>=250` purity (strict for `pdd_white_1x1` / `tmall_white_1x1` or `--require-white-bg`) |
| `color_naturalness` (色彩自然度) | Oversaturation clipping & white-balance cast (`warm/cool`, `green/magenta`) |
| `spec_compliance` (规格与隐私) | Resolution, aspect ratio, KB ceiling, and EXIF GPS/author/device tag residual detection |

Supported profiles: `taobao_main_1x1`, `taobao_main_3x4`, `pdd_white_1x1`, `tmall_white_1x1`, `xhs_douyin_3x4`, `detail_790`, `generic` (`--platform auto` infers from folder/file naming).

---

## Quick Start / 快速上手

```bash
pip install -r requirements.txt

# Version & help / 版本与帮助
python -B ecom_audit.py --version
python -B ecom_audit.py --help

# 1. Copywriting compliance scan / 文案合规扫描
python -B ecom_audit.py copy-check listing.docx sheet.xlsx notes.md --html copy_report.html --json-out copy_report.json
python -B ecom_audit.py copy-check --text "最佳洗涤温度 30°C，本款全网第一！" --json

# 2. 6-dim image visual score / 商品图 6 维视觉打分
python -B ecom_audit.py visual-score ./images --platform pdd_white_1x1 --require-white-bg --html visual_report.html --json

# 3. Combined pre-listing audit / 双维合并上架前体检
python -B ecom_audit.py audit --images ./images --copy ./docs --html audit_report.html --json-out audit_report.json
```

Exit codes: `0` pass (no high-risk findings / failed images; with `--strict` also no medium/warn), `2` compliance findings detected, `1` runtime/input/security error.

---

## Security Boundaries / 安全边界

- **Document Hardening**: Strict OOXML limits (`500` entries max, `10 MB`/member, `25 MB` total, `100x` compression ratio cap), path traversal rejection, and `<!ENTITY` / `<!DOCTYPE` XXE blocking.
- **Offline HTML Hygiene**: Deep Blue-Gray palette (`#0f172a` / `#162033`), pure inline SVG charts, zero CDN/external URLs, zero `#000000`, zero `setInterval`, full `html.escape` XSS escaping, and automatic redaction of emails and local absolute paths.
- **EXIF Privacy Check**: Flags residual GPS coordinates, `Artist`, `HostComputer`, `CameraOwnerName`, and camera/software tags before publishing.

## Testing / 运行测试

```bash
python -B -m compileall -q ecom_audit.py copy_rules.py visual_scorer.py report_html.py tests
python -B -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)
