# 电商文案合规与主图质检仪（EcomAudit）

> 基于 Pillow 与 NumPy 的广告法文案审稿、水洗标豁免与主图六维评分工具。

[![CI](https://github.com/3090568928-hub/EcomAudit/actions/workflows/ci.yml/badge.svg)](https://github.com/3090568928-hub/EcomAudit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-475569)](LICENSE)

## 核心能力

- **17 组文案合规规则（`copy-check`）**：扫描 `.txt`、`.md`、`.json`、`.csv`、`.xlsx`、`.docx`，识别绝对化用语、虚假承诺、医疗暗示与特供背书等红线词（HIGH），提示材质/产地/国标/认证等需佐证表达（MEDIUM），支持 `--rules custom_rules.json` 扩展。
- **Span 级精准豁免**：自动豁免水洗标说明（如「最佳洗涤温度 30°C」）、包装层级与 `GB/T` / `FZ/T` 标准编号，不掩盖同行真实违规命中。
- **主图六维客观评分（`visual-score`）**：覆盖 `sharpness`（锐度）、`exposure`（曝光）、`composition`（构图留白）、`white_bg`（白底纯度）、`color_naturalness`（色彩自然度）与 `spec_compliance`（规格与 EXIF 隐私），内置 7 套电商平台规格档位。
- **统一离线报告（`audit`）**：合并输出 JSON 与深蓝灰自包含 HTML 报告（内联 SVG 图表，零外网 CDN）。

## 快速开始

仅依赖 `Pillow` 与 `NumPy`，无需 OpenCV 或大模型：

```bash
pip install -r requirements.txt

# 1. 文案合规审稿（支持文档批量扫描或直接传 --text）
python -B ecom_audit.py copy-check listing.docx sheet.xlsx notes.md \
  --html copy_report.html --json-out copy_report.json
python -B ecom_audit.py copy-check --text "最佳洗涤温度 30°C，本款全网第一！" --json

# 2. 商品主图六维评分（如拼多多白底档位）
python -B ecom_audit.py visual-score ./images --platform pdd_white_1x1 \
  --require-white-bg --html visual_report.html --json

# 3. 合并文案与主图的上架前审查（0 通过 / 2 检出问题 / 1 输入或运行错误）
python -B ecom_audit.py audit --images ./images --copy ./docs \
  --html audit_report.html --json-out audit_report.json
```

## 设计原则与安全边界

- **OOXML 解析加固**：限制最多 `500` 个条目、单成员 `10 MB`、总解压 `25 MB` 与 `100x` 压缩比，拒绝路径穿越并硬拦截 `<!ENTITY` 与 `<!DOCTYPE` XXE。
- **EXIF 隐私检出**：自动识别残留的 GPS 经纬度、`Artist`、`HostComputer`、`CameraOwnerName` 及相机/软件标记。
- **离线自包含报告**：HTML 采用 `#0f172a` / `#162033` 主题，零 CDN、零 `#000000`、零 `setInterval`，完整 XSS 转义并脱敏邮箱与本机绝对路径。

---

<details>
<summary>English Documentation</summary>

# EcomAudit

Cross-platform **e-commerce apparel pre-listing dual compliance audit engine** powered by lightweight `Pillow + NumPy` and pure Python 3.12 standard library (zero OpenCV, zero heavy ML models, zero network calls).

Repository: [https://github.com/3090568928-hub/EcomAudit](https://github.com/3090568928-hub/EcomAudit)

## Dual Audit Pipeline

```mermaid
flowchart LR
    A["Copy Docs (.txt/.md/.json/.csv/.xlsx/.docx)"] --> B["Hardened Stdlib Parser (Zip-Bomb + XXE Guard)"]
    B --> C["17-Rule Scanner + Span-Level Exemptions"]
    D["Product Images (.jpg/.png/.webp/.bmp)"] --> E["6-Dim Scorer (Pillow + NumPy, 7 Profiles)"]
    E --> F["EXIF GPS & Spec Gate"]
    C --> G["Unified Pre-Listing Report (JSON / Deep Blue-Gray Offline HTML)"]
    F --> G
```

## Built-in Copywriting Rules (17)

| Level | Rule ID | Category | Examples |
| :--- | :--- | :--- | :--- |
| HIGH | `AD-HIGH-001`..`003`, `008` | Absolute claims | 国家级、最高级、最佳、第一品牌、销量冠军、极致、顶级、独一无二 |
| HIGH | `AD-HIGH-004`..`006` | False absolute guarantees | 永久/永不起球、100%不褪色、零缩水、假一赔万 |
| HIGH | `AD-HIGH-007` | Medical/slimming claims | 治过敏、医疗级、防辐射、瘦身燃脂、杀菌率100% |
| HIGH | `AD-HIGH-009` | Authority endorsement | 国家免检、特供、专供、驰名商标、央视推荐 |
| MEDIUM | `AD-MED-001`..`002` | Fiber & origin proof | 纯棉/100%棉、新疆长绒棉、澳洲美利奴羊毛、匹马棉 |
| MEDIUM | `AD-MED-003`..`004` | GB test & safety class | UPF50+、凉感、5A抗菌、A类婴幼儿标准、母婴级 |
| MEDIUM | `AD-MED-005`..`006` | IP & patent disclosure | 明星同款、大牌平替、专利设计/发明专利 |
| MEDIUM | `AD-MED-007`..`008` | Pricing & certification | 限时最后一天、全网最低价、原价虚标、有机棉、OEKO-TEX |

- **Span-Level Exemptions**: Automatically exempts care-label instructions (`最佳洗涤温度 30°C`), packaging layers (`第一层打包`), ordinal steps, and `GB/T` / `FZ/T` standard codes without masking real violations on the same line.
- **Custom Rules**: Load shop-specific rules, whitelists, or `disable_ids` via `--rules custom_rules.json`.

## 6-Dimensional Visual Scoring & 7 Platform Profiles

| Dimension | Objective Signals |
| :--- | :--- |
| `sharpness` | Laplacian variance + foreground Tenengrad P90 gradient |
| `exposure` | Dynamic range (`P95-P5`), dead-white (`>=254`) & dead-black (`<=2`) with white-bg cutout exclusion |
| `composition` | Foreground bbox ratio (golden `45%~82%`) + safe border margins & anti-edge-touch check |
| `white_bg` | Corner & border `RGB>=250` purity (strict for `pdd_white_1x1` / `tmall_white_1x1` or `--require-white-bg`) |
| `color_naturalness` | Oversaturation clipping & white-balance cast (`warm/cool`, `green/magenta`) |
| `spec_compliance` | Resolution, aspect ratio, KB ceiling, and EXIF GPS/author/device tag residual detection |

Supported profiles: `taobao_main_1x1`, `taobao_main_3x4`, `pdd_white_1x1`, `tmall_white_1x1`, `xhs_douyin_3x4`, `detail_790`, `generic` (`--platform auto` infers from folder/file naming).

## Quick Start

```bash
pip install -r requirements.txt
python -B ecom_audit.py --version
python -B ecom_audit.py copy-check listing.docx sheet.xlsx notes.md --html copy_report.html --json-out copy_report.json
python -B ecom_audit.py visual-score ./images --platform pdd_white_1x1 --require-white-bg --html visual_report.html --json
python -B ecom_audit.py audit --images ./images --copy ./docs --html audit_report.html --json-out audit_report.json
```

Exit codes: `0` pass (no high-risk findings / failed images; with `--strict` also no medium/warn), `2` compliance findings detected, `1` runtime/input/security error.

## Testing

```bash
python -B -m compileall -q ecom_audit.py copy_rules.py visual_scorer.py report_html.py tests
python -B -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)

</details>
