# 电商文案合规审稿与主图六维质检仪（EcomAudit）

[![CI](https://github.com/3090568928-hub/EcomAudit/actions/workflows/ci.yml/badge.svg)](https://github.com/3090568928-hub/EcomAudit/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-38bdf8)
![Deps Pillow + NumPy](https://img.shields.io/badge/deps-Pillow%20%2B%20NumPy-10b981)
![License MIT](https://img.shields.io/badge/license-MIT-64748b)

**上架前替你把好两道关：揪出文案里的广告法违禁词（自动放行水洗标正常描述），再给商品主图按 6 个客观维度打分并查有没有残留隐私定位信息。**

仅依赖轻量的 `Pillow + NumPy` 与 Python 3.12 标准库——零 OpenCV、零大模型、零联网。仓库地址：[https://github.com/3090568928-hub/EcomAudit](https://github.com/3090568928-hub/EcomAudit)

---

## 它能帮你干什么

- **17 组广告法与平台违禁词自动审稿**：支持扫描 `.txt`、`.md`、`.json`、`.csv`、`.xlsx`、`.docx`，直接标红“国家级、第一品牌、永久不起球、医疗级”等红线词，黄线提示材质/产地/国标/认证等需备佐证的表达。
- **聪明放行水洗标与包装说明（Span 级豁免）**：像“最佳洗涤温度 30°C”“第一层打包”“GB/T”国标编号这类合规描述会自动豁免，同时同一句话里真违规的词照样一个不漏。
- **6 维主图客观视觉打分，覆盖 7 套电商规格**：自动评估清晰度、曝光死白死黑、构图与防裁切、白底纯度、色彩自然度与分辨率/体积/EXIF 隐私规格，支持 `--rules custom_rules.json` 扩展店铺词表。
- **一键合并导出深蓝灰离线报告**：把文案审稿和主图评分打包进单页 HTML 和 JSON 报告，零外网 CDN、零纯黑底，方便运营、美工和法务离线复核。

### 内置 17 组文案合规规则

| 级别 | 规则编号 | 风险类别 | 典型检出词 |
| :--- | :--- | :--- | :--- |
| HIGH（红线） | `AD-HIGH-001`..`003`, `008` | 广告法绝对化用语 | 国家级、最高级、最佳、第一品牌、销量冠军、极致、顶级、独一无二 |
| HIGH（红线） | `AD-HIGH-004`..`006` | 虚假绝对承诺 | 永久/永不起球、100%不褪色、零缩水、假一赔万 |
| HIGH（红线） | `AD-HIGH-007` | 医疗保健暗示 | 治过敏、医疗级、防辐射、瘦身燃脂、杀菌率100% |
| HIGH（红线） | `AD-HIGH-009` | 权威特供背书 | 国家免检、特供、专供、驰名商标、央视推荐 |
| MEDIUM（黄线） | `AD-MED-001`..`002` | 材质与产地佐证 | 纯棉/100%棉、新疆长绒棉、澳洲美利奴羊毛、匹马棉 |
| MEDIUM（黄线） | `AD-MED-003`..`004` | 国标功效与安全等级 | UPF50+、凉感、5A抗菌、A类婴幼儿标准、母婴级 |
| MEDIUM（黄线） | `AD-MED-005`..`006` | 肖像侵权与专利号 | 明星同款、大牌平替、专利设计/发明专利 |
| MEDIUM（黄线） | `AD-MED-007`..`008` | 价格促销与国际认证 | 限时最后一天、全网最低价、原价虚标、有机棉、OEKO-TEX |

### 6 维主图视觉评分与 7 套平台规格档位

| 评分维度 | 客观检测信号 |
| :--- | :--- |
| `sharpness`（清晰度/锐度） | Laplacian 方差 + 前景 Tenengrad P90 梯度 |
| `exposure`（曝光与死白死黑） | 动态范围（`P95-P5`）、死白（`>=254`）与死黑（`<=2`），自动剔除白底抠图背景 |
| `composition`（构图与防裁切） | 前景主体占比（黄金区间 `45%~82%`）+ 四周安全留白与防贴边裁切 |
| `white_bg`（白底纯度/边框） | 四角与边缘 `RGB>=250` 纯度（拼多多/天猫白底图或 `--require-white-bg` 严格卡关） |
| `color_naturalness`（色彩自然度） | 过饱和截断与白平衡偏色（暖/冷、绿/品红） |
| `spec_compliance`（规格与隐私） | 分辨率、长宽比、KB 上限与 EXIF GPS/作者/设备标签残留检测 |

支持档位：`taobao_main_1x1`、`taobao_main_3x4`、`pdd_white_1x1`、`tmall_white_1x1`、`xhs_douyin_3x4`、`detail_790`、`generic`（默认 `--platform auto` 可按目录或文件名自动推断）。

---

## 30 秒上手

```bash
# 安装轻量依赖（仅 Pillow + NumPy）
pip install -r requirements.txt

# 查看版本与帮助
python -B ecom_audit.py --version
python -B ecom_audit.py --help

# 1. 文案合规扫描（支持文档批量扫或直接测一段文本）
python -B ecom_audit.py copy-check listing.docx sheet.xlsx notes.md --html copy_report.html --json-out copy_report.json
python -B ecom_audit.py copy-check --text "最佳洗涤温度 30°C，本款全网第一！" --json

# 2. 商品主图 6 维视觉打分
python -B ecom_audit.py visual-score ./images --platform pdd_white_1x1 --require-white-bg --html visual_report.html --json

# 3. 文案 + 主图合并上架前体检
python -B ecom_audit.py audit --images ./images --copy ./docs --html audit_report.html --json-out audit_report.json

# 运行离线单元测试
python -B -m compileall -q ecom_audit.py copy_rules.py visual_scorer.py report_html.py tests
python -B -m unittest discover -s tests -v
```

**退出码语义**：`0` 体检通过（无高危命中/失败图；加 `--strict` 时也不允许黄线警告） ｜ `2` 检出合规问题 ｜ `1` 运行/输入/安全错误。

---

## 工作原理

```mermaid
flowchart LR
    A["文案资料 (TXT / MD / JSON / CSV / XLSX / DOCX)"] --> B["安全解析器 (防解压炸弹与 XXE)"]
    B --> C["17 组规则扫描与 Span 级水洗标豁免"]
    D["商品主图 (JPG / PNG / WebP / BMP)"] --> E["6 维视觉评分器 (Pillow + NumPy)"]
    E --> F["EXIF GPS 隐私与平台规格校验"]
    C --> G["统一上架前体检报告 (JSON / 深蓝灰离线 HTML)"]
    F --> G
```

---

## 安全与隐私边界

- **文档安全加固**：OOXML（`.xlsx`/`.docx`）强制限制最多 `500` 个条目、单文件 `10 MB`、总解压 `25 MB`、压缩比上限 `100x`，拒绝路径穿越，硬拦截 `<!ENTITY` 与 `<!DOCTYPE` 防 XXE。
- **EXIF 隐私检查**：上架前自动检出残留的 GPS 经纬度、`Artist`、`HostComputer`、`CameraOwnerName` 及相机/软件标记。
- **离线深蓝灰报告**：采用 `#0f172a` / `#162033` 主题与纯内联 SVG 图表，零 CDN/外链、零 `#000000`、零 `setInterval`，全量 `html.escape` 转义并自动脱敏邮箱与本机绝对路径。
- **开源协议**：[MIT License](LICENSE)。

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
python -B ecom_audit.py --help
python -B ecom_audit.py copy-check listing.docx sheet.xlsx notes.md --html copy_report.html --json-out copy_report.json
python -B ecom_audit.py copy-check --text "最佳洗涤温度 30°C，本款全网第一！" --json
python -B ecom_audit.py visual-score ./images --platform pdd_white_1x1 --require-white-bg --html visual_report.html --json
python -B ecom_audit.py audit --images ./images --copy ./docs --html audit_report.html --json-out audit_report.json
```

Exit codes: `0` pass (no high-risk findings / failed images; with `--strict` also no medium/warn), `2` compliance findings detected, `1` runtime/input/security error.

## Security Boundaries

- **Document Hardening**: Strict OOXML limits (`500` entries max, `10 MB`/member, `25 MB` total, `100x` compression ratio cap), path traversal rejection, and `<!ENTITY` / `<!DOCTYPE` XXE blocking.
- **Offline HTML Hygiene**: Deep Blue-Gray palette (`#0f172a` / `#162033`), pure inline SVG charts, zero CDN/external URLs, zero `#000000`, zero `setInterval`, full `html.escape` XSS escaping, and automatic redaction of emails and local absolute paths.
- **EXIF Privacy Check**: Flags residual GPS coordinates, `Artist`, `HostComputer`, `CameraOwnerName`, and camera/software tags before publishing.

## Testing

```bash
python -B -m compileall -q ecom_audit.py copy_rules.py visual_scorer.py report_html.py tests
python -B -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)

</details>
