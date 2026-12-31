# 电商文案合规与主图质检仪（EcomAudit）

> 面向服装电商上架前审核的离线双维合规引擎：广告法文案审稿、Span 级水洗标豁免、主图六维评分与 EXIF 隐私检出，仅依赖 `Pillow` 与 `NumPy`。

[![CI](https://github.com/3090568928-hub/EcomAudit/actions/workflows/ci.yml/badge.svg)](https://github.com/3090568928-hub/EcomAudit/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/release-v1.0.0-2563eb)](CHANGELOG.md)
[![Runtime](https://img.shields.io/badge/python-3.12%2B%20%7C%20Pillow%20%2B%20NumPy-0f766e)](requirements.txt)
[![License: MIT](https://img.shields.io/badge/license-MIT-475569)](LICENSE)

商品上架前若混入绝对化用语、缺乏佐证的功能性描述，或主图存在尺寸不符、白底发灰、边距裁切及残留 GPS 隐私标签，往往触发平台审核驳回甚至合规处罚。EcomAudit 在纯离线、零大模型、零 OpenCV 的条件下，使用加固的纯标准库 OOXML 解析器与轻量 `Pillow + NumPy` 数值评分器，将文案风控与视觉质检收敛为一份可溯源的结构化 JSON 与离线深蓝灰 SVG 报告。

## 目录导航

- [双维审查流水线](#双维审查流水线)
- [核心规则与视觉评分体系](#核心规则与视觉评分体系)
- [安装与完整 CLI 速查](#安装与完整-cli-速查)
- [设计原则与安全边界](#设计原则与安全边界)
- [项目目录结构](#项目目录结构)
- [离线测试与验证](#离线测试与验证)
- [常见问题与排障](#常见问题与排障)
- [开源协议与英文摘要](#开源协议与英文摘要)

---

## 双维审查流水线

```mermaid
flowchart LR
    A["文案文档 (.txt/.md/.json/.csv/.xlsx/.docx)"] --> B["加固解析器 (Zip-Bomb / XXE / 大小上限拦截)"]
    B --> C["17 组文案规则引擎 + Span 级上下文豁免"]
    D["商品图像 (.jpg/.png/.webp/.bmp)"] --> E["6 维视觉评分器 (Pillow + NumPy, 7 套平台档位)"]
    E --> F["EXIF 隐私与规格门禁 (GPS / 设备 / 个人标签)"]
    C --> G["统一上架前体检报告 (JSON / 离线深蓝灰 SVG HTML)"]
    F --> G
```

---

## 核心规则与视觉评分体系

### 1. 内置 17 组文案合规规则（`copy_rules.py`）

支持扫描 `.txt`、`.md`、`.json`、`.csv`、`.xlsx`、`.docx` 及命令行 `--text`，并支持通过 `--rules custom_rules.json` 载入自定义规则、白名单与 `disable_ids`：

| 风险级别 | 规则编号 | 类别 | 典型检出表达 |
| :---: | :--- | :--- | :--- |
| `HIGH` | `AD-HIGH-001`..`003`, `008` | 绝对化用语 | 国家级、最高级、最佳、第一品牌、销量冠军、极致、顶级、独一无二 |
| `HIGH` | `AD-HIGH-004`..`006` | 虚假绝对承诺 | 永久/永不起球、100%不褪色、零缩水、假一赔万 |
| `HIGH` | `AD-HIGH-007` | 医疗/功效暗示 | 治过敏、医疗级、防辐射、瘦身燃脂、杀菌率100% |
| `HIGH` | `AD-HIGH-009` | 权威/特供背书 | 国家免检、特供、专供、驰名商标、央视推荐 |
| `MEDIUM` | `AD-MED-001`..`002` | 纤维含量与产地佐证 | 纯棉/100%棉、新疆长绒棉、澳洲美利奴羊毛、匹马棉 |
| `MEDIUM` | `AD-MED-003`..`004` | 国标检测与安全类别 | UPF50+、凉感、5A抗菌、A类婴幼儿标准、母婴级 |
| `MEDIUM` | `AD-MED-005`..`006` | IP 与专利披露 | 明星同款、大牌平替、专利设计/发明专利 |
| `MEDIUM` | `AD-MED-007`..`008` | 价格促销与认证 | 限时最后一天、全网最低价、原价虚标、有机棉、OEKO-TEX |

- **Span 级精准豁免**：通过 `DEFAULT_GLOBAL_WHITELIST_PATTERNS` 自动豁免水洗标温度说明（如「最佳洗涤温度 30°C」）、包装层级（「第一层打包」）、步骤序数与 `GB/T` / `FZ/T` 标准编号，仅豁免命中的合法片段，不掩盖同行出现的真实违规词。

### 2. 主图六维客观评分（`visual_scorer.py`）

| 评分维度 | 客观指标信号 |
| :--- | :--- |
| `sharpness` | 拉普拉斯方差 + 前景 Tenengrad P90 梯度 |
| `exposure` | 动态范围（`P95-P5`）、死白（`>=254`）与死黑（`<=2`）占比（自动排除白底抠图背景） |
| `composition` | 前景包围盒占空比（黄金区间 `45%–82%`）+ 四周安全边距与贴边检测 |
| `white_bg` | 四角与边缘 `RGB>=250` 白底纯度（在 `pdd_white_1x1` / `tmall_white_1x1` 或 `--require-white-bg` 下严格考核） |
| `color_naturalness` | 过饱和截断风险与冷暖/绿品白平衡偏色检测 |
| `spec_compliance` | 分辨率、长宽比、文件体积上限及残留 EXIF 隐私/设备标签检查 |

### 3. 七套电商平台规格档位（`PLATFORM_PROFILES`）

| 档位名 | 标签说明 | 最小尺寸 / 固定宽 | 比例 | 体积上限 | 安全边距 | 纯白底考核 |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| `taobao_main_1x1` | 淘宝/天猫主图 1:1 | `>= 800×800` | `1:1` | `500 KB` | `5.0%` | 否 |
| `taobao_main_3x4` | 淘宝/天猫竖版主图 3:4 | `>= 750×1000` | `3:4` | `1500 KB` | `5.0%` | 否 |
| `pdd_white_1x1` | 拼多多白底主图 1:1 | `>= 800×800` | `1:1` | `500 KB` | `6.0%` | 是（`RGB>=250`） |
| `tmall_white_1x1` | 天猫白底图 1:1 | `>= 800×800` | `1:1` | `500 KB` | `5.0%` | 是（`RGB>=250`） |
| `xhs_douyin_3x4` | 小红书/抖音竖图 3:4 | `>= 900×1200` | `3:4` | `1500 KB` | `4.0%` | 否 |
| `detail_790` | 详情页切片定宽 790 | 宽 `790` / 高 `300–3000` | — | `1000 KB` | `0.0%` | 否 |
| `generic` | 通用电商主图 | `>= 800×800` | — | `1500 KB` | `4.0%` | 否 |

传 `--platform auto` 时由 `detect_platform` 根据目录与文件命名自动推断档位。

### 4. EXIF 隐私与设备标记检出

- **GPS 位置信息**：标签 `34853`（经纬度等地理数据）。
- **个人身份标签**：`Artist`、`HostComputer`、`Copyright`、`UserComment`、`XPAuthor`、`CameraOwnerName`、`BodySerialNumber`。
- **设备与时间标签**：`Make`、`Model`、`Software`、`DateTime`、`DateTimeOriginal`。

---

## 安装与完整 CLI 速查

### 安装

需要 Python `3.12+`，仅依赖 `Pillow>=10.0` 与 `numpy>=1.26`：

```bash
git clone https://github.com/3090568928-hub/EcomAudit.git
cd EcomAudit
python -m pip install -r requirements.txt
python -B ecom_audit.py --version
```

可选注册命令别名 `ecom-audit`：

```bash
python -m pip install --no-build-isolation --no-deps -e .
ecom-audit --help
```

### 全部子命令与参数表

| 子命令 | 参数 | 默认值 / 选项 | 说明 |
| :--- | :--- | :--- | :--- |
| 全局 | `--version` / `--help` | — | 查看版本号（`1.0.0`）或帮助信息 |
| `copy-check` | `[targets...]` / `--text <str>` | 可组合 | 待扫描文案文件/目录或内联文本 |
| `copy-check` | `--rules <json>` | 无 | 自定义扩展规则/白名单 JSON 文件路径 |
| `copy-check` | `--json` / `--json-out` / `--html` / `--title` | 可选 | JSON stdout/文件与离线深蓝灰 HTML 报告 |
| `copy-check` | `--strict` / `--no-fail` | 关闭 | `--strict` 将黄线纳入退出码 `2`；`--no-fail` 强制返回 `0` |
| `visual-score` | `<targets...>` | 必填 | 待评估图片文件或目录 |
| `visual-score` | `--platform <name>` | `auto` | `auto` 或上表 7 套平台规格档位 |
| `visual-score` | `--require-white-bg` / `--min-score` | 关 / `60.0` | 强制启用纯白底考核与综合及格分门槛 |
| `visual-score` | `--json` / `--json-out` / `--html` / `--title` | 可选 | JSON 与离线深蓝灰 HTML 报告 |
| `visual-score` | `--strict` / `--no-fail` | 关闭 | `--strict` 将 `warn` 纳入退出码 `2`；`--no-fail` 返回 `0` |
| `audit` | `--images <path>` / `--copy <path>` | 可重复传参 | 合并待检商品图与文案文件/目录 |
| `audit` | `--text` / `--rules` / `--platform` | 可选 / `auto` | 附加内联文案、扩展规则与平台档位 |
| `audit` | `--require-white-bg` / `--min-score` | 关 / `60.0` | 白底考核与及格分数线 |
| `audit` | `--html` / `--json` / `--json-out` / `--title` | 可选 | 单页合并体检报告与 JSON 输出 |
| `audit` | `--strict` / `--no-fail` | 关闭 | 严格门禁或忽略告警退出码 |

### 典型实战命令

```bash
# 1. 批量审稿（支持 docx / xlsx / csv / md / txt / json）
python -B ecom_audit.py copy-check listing.docx sheet.xlsx notes.md \
  --html copy_report.html --json-out copy_report.json

# 2. 验证 Span 级豁免与同行违规共存
python -B ecom_audit.py copy-check --text "最佳洗涤温度 30°C，本款全网第一！" --json

# 3. 拼多多白底主图六维评分
python -B ecom_audit.py visual-score ./images --platform pdd_white_1x1 \
  --require-white-bg --min-score 60.0 --html visual_report.html --json

# 4. 一键合并文案与主图输出上架前体检报告
python -B ecom_audit.py audit --images ./images --copy ./docs \
  --html audit_report.html --json-out audit_report.json
```

### 退出码语义

| 退出码 | 含义 |
| :---: | :--- |
| `0` | 全部通过（无 `HIGH` 文案风险 / 无失败图片；`--strict` 下亦无 `MEDIUM`/`warn`；或指定 `--no-fail`） |
| `2` | 检出合规风险或未达标图片 |
| `1` | 输入、运行时或文档安全异常（如 `DocumentSecurityError`） |

---

## 设计原则与安全边界

- **OOXML Zip-Bomb 与 XXE 加固**：限制压缩包最多 `500` 个条目（`MAX_ZIP_ENTRIES`）、单成员 `10 MB`（`MAX_ZIP_SINGLE_UNCOMPRESSED`）、总解压 `25 MB`（`MAX_ZIP_TOTAL_UNCOMPRESSED`）及 `100×` 压缩比（`MAX_ZIP_COMPRESSION_RATIO`），普通文本文件上限 `15 MB`（`MAX_TEXT_FILE_BYTES`）；拒绝路径穿越并硬拦截 `<!ENTITY` 与 `<!DOCTYPE`（`XXE_FORBIDDEN_RE`）。
- **离线报告卫生与脱敏**：`report_html.py` 输出深蓝灰（`#0f172a` / `#162033`）内联 SVG 图表报告，零外网 CDN、零 `#000000`、零 `setInterval`，全量 HTML 转义并对邮箱与本机绝对路径执行脱敏（`redact_path_display` / `redact_sensitive_text`）。
- **辅助筛查定位**：基于确定性规则与客观图像信号完成上架前风险筛查，不替代人工复核或专业法务意见。

---

## 项目目录结构

```text
EcomAudit/
├── .github/workflows/ci.yml      # ubuntu-latest + windows-latest Python 3.12 CI
├── .gitignore
├── CHANGELOG.md                  # v1.0.0 变更记录
├── LICENSE                       # MIT 许可证
├── README.md                     # 项目首页文档
├── copy_rules.py                 # 17 组文案规则、Span 豁免与加固 OOXML 解析器
├── ecom_audit.py                 # copy-check / visual-score / audit CLI 入口
├── pyproject.toml                # 包元数据与 ecom-audit 入口
├── report_html.py                # 深蓝灰自包含 SVG 报告渲染器
├── requirements.txt              # 运行时依赖（Pillow>=10.0, numpy>=1.26）
├── visual_scorer.py              # 6 维客观视觉评分、7 档位与 EXIF 隐私检测
└── tests/
    ├── test_ecom_audit.py        # 23 项规则、豁免、OOXML 安全与评分离线单测
    └── test_privacy.py           # 4 项结构化隐私与二进制卫生门禁
```

---

## 离线测试与验证

CI 在 `ubuntu-latest` 与 `windows-latest`（Python `3.12`）下运行字节编译、全部 **27** 项离线单测与 CLI 冒烟校验：

```bash
python -B -m compileall -q ecom_audit.py copy_rules.py visual_scorer.py report_html.py tests
python -B -m unittest discover -s tests -v
python -B ecom_audit.py --version
python -B ecom_audit.py --help
```

---

## 常见问题与排障

| 现象 | 排查与解决方法 |
| :--- | :--- |
| 报错退出码 `1` 并触发 `DocumentSecurityError` | `.docx`/`.xlsx` 超过条目/体积/压缩比上限，或包含 `<!DOCTYPE`/`<!ENTITY` 声明；请确认文档来源安全或拆分超大表格。 |
| 仅提示黄线/警告却返回退出码 `0` | 默认仅 `HIGH` 或 `fail` 图片返回 `2`；在 CI 严格卡点时追加 `--strict`。 |
| 同一行既有「最佳洗涤温度」又有违禁词 | Span 级豁免仅放行温度说明片段，同行真实绝对化用语仍会被精准检出。 |
| 检测到残留 GPS 或设备 EXIF 标签 | 可先使用离线清理工具剥离元数据（保留 ICC 与方向）后再重新执行 `visual-score` 复检。 |

---

## 开源协议与英文摘要

本项目采用 [MIT License](LICENSE) 开源发布。

<details>
<summary>English Documentation</summary>

# EcomAudit v1.0.0

Cross-platform **e-commerce apparel pre-listing dual compliance audit engine** powered by `Pillow>=10.0`, `numpy>=1.26`, and Python `3.12+` standard library (zero OpenCV, zero ML models, zero network calls).

Repository: [https://github.com/3090568928-hub/EcomAudit](https://github.com/3090568928-hub/EcomAudit)

## Capabilities

- **`copy-check`**: 17 built-in rules (9 `HIGH` Advertising Law red lines + 8 `MEDIUM` proof/platform rules) across `.txt`, `.md`, `.json`, `.csv`, `.xlsx`, and `.docx`, Span-level care-label/standard-code exemptions, and `--rules` JSON customization.
- **`visual-score`**: 6-dimensional scoring (`sharpness`, `exposure`, `composition`, `white_bg`, `color_naturalness`, `spec_compliance`), 7 platform profiles (`taobao_main_1x1`, `taobao_main_3x4`, `pdd_white_1x1`, `tmall_white_1x1`, `xhs_douyin_3x4`, `detail_790`, `generic`, plus `auto`), and EXIF GPS/personal/device tag detection.
- **`audit`**: Unified JSON and offline dark slate-blue (`#0f172a`/`#162033`) SVG HTML report with zero CDNs and path/email redaction.

## Security, CLI & Testing

```bash
pip install -r requirements.txt
python -B ecom_audit.py copy-check listing.docx sheet.xlsx --html copy.html --json-out copy.json
python -B ecom_audit.py visual-score ./images --platform pdd_white_1x1 --require-white-bg --json
python -B ecom_audit.py audit --images ./images --copy ./docs --html audit.html --json-out audit.json
python -B -m unittest discover -s tests -v
```

Hardened OOXML limits: `500` entries, `10 MB` single member, `25 MB` total, `100×` ratio, `15 MB` plain text, XXE blocking (`<!ENTITY`/`<!DOCTYPE`). Exit codes: `0` pass, `2` findings, `1` runtime/security error. Licensed under [MIT](LICENSE).

</details>
