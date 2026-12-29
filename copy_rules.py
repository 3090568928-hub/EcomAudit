"""
China E-Commerce Apparel Copywriting Compliance Engine.

Pure Python 3.12 standard library implementation:
- Advertising Law (广告法) high-risk prohibited terms & false absolute promises
- 5-platform (Taobao/Tmall, PDD, Douyin, Xiaohongshu, JD) medium-risk audit triggers
- Context-aware span-level whitelist exemptions (zero false positives on care labels, etc.)
- Safe rewrite suggestions for every finding
- Multi-format document parsing: text, .txt, .md, .json, .csv, .xlsx, .docx
  with Zip Bomb & XXE (<!ENTITY / <!DOCTYPE) defenses.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import csv
import io
import json
import os
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

# ---------------------------------------------------------------------------
# Security limits for OOXML (.xlsx / .docx) parsing
# ---------------------------------------------------------------------------
MAX_ZIP_ENTRIES = 500
MAX_ZIP_SINGLE_UNCOMPRESSED = 10 * 1024 * 1024   # 10 MB per member
MAX_ZIP_TOTAL_UNCOMPRESSED = 25 * 1024 * 1024    # 25 MB total
MAX_ZIP_COMPRESSION_RATIO = 100.0                # ratio check for members > 64 KB
RATIO_CHECK_MIN_BYTES = 64 * 1024
MAX_TEXT_FILE_BYTES = 15 * 1024 * 1024           # 15 MB for plain text/json/csv

XXE_FORBIDDEN_RE = re.compile(rb"<!\s*(?:ENTITY|DOCTYPE)\b", re.IGNORECASE)

SUPPORTED_COPY_EXTS = {".txt", ".md", ".markdown", ".json", ".csv", ".xlsx", ".docx"}


class DocumentSecurityError(ValueError):
    """Raised when an input document violates Zip Bomb, path traversal, or XXE protections."""


# ---------------------------------------------------------------------------
# Privacy redaction helpers (shared across modules)
# ---------------------------------------------------------------------------
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_WIN_ABS_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])([A-Za-z]:[\\/](?:[^\s\"'<>|,;)\]}]+[\\/])*([^\s\"'<>|,;)\]}]+))"
)
_POSIX_HOME_RE = re.compile(
    r"(?<![A-Za-z0-9_])(/(?:Users|home)/[^\s\"'<>|,;)\]}]+)"
)


def redact_path_display(path_str: str, base_dir: Path | None = None) -> str:
    """Convert any local path into a privacy-safe relative or basename display string."""
    if not path_str:
        return ""
    if path_str.startswith("<") and path_str.endswith(">"):
        return path_str
    try:
        p = Path(path_str)
        if base_dir is not None:
            try:
                rel = Path(os.path.realpath(p)).relative_to(Path(os.path.realpath(base_dir)))
                return rel.as_posix()
            except Exception:
                pass
        # Keep only parent/filename to avoid leaking C:\Users\<username>\...
        parts = p.parts
        if len(parts) >= 2 and (p.is_absolute() or ":" in parts[0]):
            return f"{parts[-2]}/{parts[-1]}"
        return p.name or path_str
    except Exception:
        return os.path.basename(path_str)


def redact_sensitive_text(text: str) -> str:
    """Redact emails and private absolute local filesystem paths from free text."""
    if not text:
        return text
    out = _EMAIL_RE.sub("[REDACTED_EMAIL]", text)

    def _mask_win(m: re.Match[str]) -> str:
        full = m.group(1)
        leaf = m.group(2)
        if re.search(r"[\\/](?:Users|Documents|Desktop|AppData|AI|Program)", full, re.IGNORECASE):
            return f"<local-path>/{leaf}"
        return f"<path>/{leaf}"

    def _mask_posix(m: re.Match[str]) -> str:
        leaf = posixpath.basename(m.group(1).rstrip("/"))
        return f"<home>/{leaf}" if leaf else "<home>"

    out = _WIN_ABS_PATH_RE.sub(_mask_win, out)
    out = _POSIX_HOME_RE.sub(_mask_posix, out)
    return out


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ComplianceRule:
    id: str
    level: str  # "high" | "medium"
    category: str
    term: str
    pattern: str
    reason: str
    suggestion: str
    platforms: tuple[str, ...] = ("淘宝/天猫", "拼多多", "抖音", "小红书", "京东")
    whitelist_patterns: tuple[str, ...] = ()


@dataclass
class CopyFinding:
    rule_id: str
    level: str
    category: str
    term: str
    matched_text: str
    source: str
    location: str
    snippet: str
    reason: str
    suggestion: str
    platforms: list[str]
    span: tuple[int, int] = (0, 0)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["span"] = list(self.span)
        return d


@dataclass
class WhitelistExemption:
    rule_id: str
    matched_text: str
    exempt_context: str
    source: str
    location: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TextSegment:
    source: str
    location: str
    text: str


# ---------------------------------------------------------------------------
# Global context whitelist patterns (legitimate care labels / packaging / sizing)
# ---------------------------------------------------------------------------
DEFAULT_GLOBAL_WHITELIST_PATTERNS: tuple[str, ...] = (
    # Care label & washing instructions (洗标/护理正当表述)
    r"最(?:佳|高|低)\s*(?:洗涤|水洗|漂洗|手洗|机洗|烘干|晾晒|熨烫|底板|储存|存放)?\s*温度\s*[:：]?\s*\d{1,3}\s*(?:°\s*C|℃|度)?",
    r"最(?:佳|高|低)\s*(?:水温|熨温|限温)\s*[:：]?\s*\d{1,3}\s*(?:°\s*C|℃|度)?",
    r"(?:洗涤|水洗|熨烫|烘干)\s*最(?:佳|高)\s*温度\s*[:：]?\s*\d{1,3}\s*(?:°\s*C|℃|度)?",
    r"最(?:佳|适宜)\s*(?:洗涤方式|护理方式|晾晒方式|收纳方式)",
    # Packaging / layers / ordinal steps (包装层级与穿着步骤正当表述)
    r"第[一二三123]\s*(?:层|道|重)\s*(?:打包|包装|防尘|防水|防护|保护|面料|纱线|内衬|里布|门襟|扣|袋)?",
    r"第[一1]\s*(?:步|遍|次|排|颗|粒|行|条|版|批)\s*(?:清洗|洗涤|下水|试穿|穿|纽扣|扣子|检查|质检|发货)?",
    r"第[一1]\s*时间\s*(?:发货|发出|处理|联系|售后|回复|安排|退换)",
    # Technical fabric weave / standard naming contexts
    r"GB/?T\s*\d{4,5}(?:-\d{4})?",
    r"FZ/?T\s*\d{4,5}(?:-\d{4})?",
)


# ---------------------------------------------------------------------------
# Built-in China Advertising Law + 5-Platform Apparel Compliance Ruleset
# ---------------------------------------------------------------------------
BUILTIN_RULES: tuple[ComplianceRule, ...] = (
    # ================= HIGH RISK (广告法违禁红线) =================
    ComplianceRule(
        id="AD-HIGH-001",
        level="high",
        category="广告法绝对化用语",
        term="国家级/最高级/最佳",
        pattern=r"(?:国家级|最高级|最佳|最顶尖|最顶级|最顶级工艺|最好用|最舒适|最百搭|最显瘦)",
        reason="《广告法》第九条明确禁止使用“国家级”“最高级”“最佳”等绝对化用语，易触发平台机审下架及职业打假投诉。",
        suggestion="改为客观描述或限定语，如“优选版型”“高标准工艺”“实穿百搭”“亲肤舒适体验”。",
    ),
    ComplianceRule(
        id="AD-HIGH-002",
        level="high",
        category="广告法绝对化用语",
        term="第一品牌/全网第一/销量冠军",
        pattern=r"(?:第一品牌|全网第一|销量第一|行业第一|同类第一|口碑第一|世界第一|中国第一|全球第一|销量冠军|全网销冠|销冠王|行业销冠|NO\.?\s*1|TOP\s*1)",
        reason="无权威第三方统计出处与统计周期的“第一/销量冠军/NO.1”属于典型绝对化及虚假排名宣传。",
        suggestion="删除“第一/冠军”，改为“热销人气款”“店铺回购款”或如实标注店铺自身真实月销数据。",
    ),
    ComplianceRule(
        id="AD-HIGH-003",
        level="high",
        category="广告法绝对化用语",
        term="极致/顶级/绝无仅有/独一无二",
        pattern=r"(?:极致(?:体验|品质|工艺|舒适|剪裁|手感|透气|垂感)?|顶级(?:面料|工艺|版型|配置|品质|定制)?|极品|绝无仅有|独一无二|史无前例|万能(?:百搭|穿搭)?|全网独家|世界领先)",
        reason="“极致/顶级/绝无仅有/独一无二”属于广告法高频排查的极端绝对化词汇，淘宝/抖音/小红书审核极易拦截。",
        suggestion="替换为可感知的工艺与面料细节，如“精工剪裁”“高支高密面料”“利落垂顺手感”“多场景通勤百搭”。",
    ),
    ComplianceRule(
        id="AD-HIGH-004",
        level="high",
        category="虚假绝对承诺",
        term="永久/永不起球/永不褪色/永不变形",
        pattern=r"(?:永久(?:不起球|不褪色|不掉色|不变形|抗皱|防水|有效|保新|耐穿)?|永不(?:起球|褪色|掉色|缩水|变形|脱色))",
        reason="服装经穿着与洗涤必然存在自然损耗，“永久/永不”属于无法兑现的绝对化品质承诺，违反广告法真实性原则。",
        suggestion="改为有测试基准的客观表述，如“不易起球”“固色工艺减少掉色”“经水洗不易变形”。",
    ),
    ComplianceRule(
        id="AD-HIGH-005",
        level="high",
        category="虚假绝对承诺",
        term="100%不起球/100%不褪色/零缩水",
        pattern=r"(?:(?:100%|百分百|绝对)\s*(?:不起球|不褪色|不掉色|不缩水|不变形|不粘毛|不透|不皱|防水|抗皱)|(?:零|0)\s*(?:缩水|起球|褪色|掉色|变形|甲醛|异味))",
        reason="纺织品允许国标范围内的色牢度、起球等级与水洗尺寸变化率，宣称“100%不起球/零缩水”极易构成虚假宣传。",
        suggestion="改为“抗起球处理（国标测试 3-4 级以上）”“预缩水工艺降低缩水率”“高色牢度固色工艺”。",
    ),
    ComplianceRule(
        id="AD-HIGH-006",
        level="high",
        category="虚假绝对承诺",
        term="假一赔万/无依据高额赔付",
        pattern=r"(?:假一赔(?:万|十万|百万|千|百)|假货赔(?:万|十万)|无条件赔付\d+万)",
        reason="超出平台官方“假一赔四/假一赔十”规则且无公证资金担保的“假一赔万”属于夸大承诺，易被投诉误导消费。",
        suggestion="统一采用平台合规保障话术，如“正品保障，支持平台官方售后与七天无理由退换”。",
    ),
    ComplianceRule(
        id="AD-HIGH-007",
        level="high",
        category="医疗保健功效暗示",
        term="医疗保健功效暗示（治过敏/防辐射/瘦身燃脂等）",
        pattern=r"(?:抗菌除螨治过敏|治(?:疗)?(?:过敏|湿疹|皮炎|皮肤病|风湿|关节炎)|抗过敏治疗|医疗级|医用级|药用(?:面料|护膝|内衣)?|防辐射|瘦身燃脂|燃脂(?:塑形|瘦身|裤|衣)|减肥瘦身|排毒养颜|促进血液循环|远红外理疗|磁疗保健|杀菌率\s*100%)",
        reason="《广告法》第十七条规定除医疗、药品、医疗器械广告外，禁止普通服饰涉及疾病治疗功能或使用医疗用语；“防辐射/燃脂”属高危虚假功效。",
        suggestion="删除全部医疗与减肥/防辐射暗示，改为服装物理属性描述，如“亲肤透气面料”“高腰收腹剪裁修饰腰线”“洁净干爽易打理”。",
    ),
    ComplianceRule(
        id="AD-HIGH-008",
        level="high",
        category="广告法绝对化用语",
        term="最高/第一（非正当上下文绝对化）",
        pattern=r"(?:最高(?:端|品质|标准|规格|性价比|级别|档次)|(?:全网|业界|国内|国际|店铺外)?排名第一|第一(?:选择|首选|爆款|好穿))",
        reason="无客观对比基准的“最高端/最高品质/排名第一”易被认定为绝对化广告违禁词。",
        suggestion="改为“高端精工线”“品质优选”“店铺人气主推款”。",
    ),
    ComplianceRule(
        id="AD-HIGH-009",
        level="high",
        category="广告法违禁引流与权威背书",
        term="国家级背书/特供/专供/驰名商标",
        pattern=r"(?:国家(?:免检|指定|推荐|机关专供)|特供|专供|驰名商标|央视推荐|CCTV\s*(?:推荐|认证|上榜))",
        reason="禁止使用国家机关名义、“免检”“特供/专供”及“驰名商标”字样进行商品宣传。",
        suggestion="删除权威/特供背书表述，改用可出示真实编号的第三方合规质检报告说明。",
    ),

    # ================= MEDIUM RISK (平台抽检/需资质佐证黄线) =================
    ComplianceRule(
        id="AD-MED-001",
        level="medium",
        category="材质成分需资质佐证",
        term="纯棉/100%棉/全棉",
        pattern=r"(?:100%\s*棉|纯棉|全棉|100%\s*(?:羊毛|山羊绒|羊绒|桑蚕丝|真丝|亚麻|棉纤维))",
        reason="平台对“纯棉/100%棉/100%羊绒/真丝”抽检极严，若混入氨纶（如95%棉+5%氨纶）仍写“纯棉”将被判材质不符扣分。",
        suggestion="核对水洗标与第三方纤维成分检测报告（GB/T 29862）：确为 100% 棉时同步附上检测报告；含氨纶/聚酯纤维请如实写明“高含棉面料（具体比例见吊牌）”。",
    ),
    ComplianceRule(
        id="AD-MED-002",
        level="medium",
        category="产地地理标志需佐证",
        term="新疆长绒棉/地理标志原料",
        pattern=r"(?:新疆(?:长绒)?棉|阿克苏长绒棉|埃及长绒棉|澳洲美利奴羊毛|匹马棉|苏格兰羊绒|内蒙古山羊绒)",
        reason="使用产地与地理标志原料名称需留存完整供应链采购发票、原料溯源凭证或吊牌授权，否则易被抽检下架。",
        suggestion="确认已备齐原料产地采购凭证或检测证明再保留；若暂无溯源链文件，建议改为“精选长绒棉感精梳面料”或“高支精梳棉”。",
    ),
    ComplianceRule(
        id="AD-MED-003",
        level="medium",
        category="功能性国标检测报告",
        term="防晒 UPF50+/凉感/抗菌三防",
        pattern=r"(?:防晒\s*UPF\s*\d+\+?|UPF\s*(?:40|50|50\+|100)\+?|原纱防晒|凉感(?:系数|值|面料)?|Q-?max\s*[>≥=]?\s*0\.\d+|(?:AAA|5A|7A)\s*级?抗菌|抗菌率\s*\d{2,3}%|三防面料)",
        reason="宣称 UPF50+ 防晒须具备 GB/T 18830 检测报告，凉感须具备 GB/T 35263 报告，抗菌须具备 GB/T 20944 或 FZ/T 73023 报告。",
        suggestion="保留数据时必须在详情页公示对应国标检测报告编号及测试条件；如无有效报告，请改为“轻薄遮阳出行”“冰滑爽肤触感”“清爽透气易洗”。",
    ),
    ComplianceRule(
        id="AD-MED-004",
        level="medium",
        category="安全类别标准佐证",
        term="A类婴幼儿标准/母婴级",
        pattern=r"(?:(?:国标|国家)?\s*A\s*类(?:婴幼儿)?(?:标准|面料|品质|安全)?|婴幼儿\s*A\s*类|母婴级(?:面料|标准|安全)?)",
        reason="“A 类”对应 GB 18401 / GB 31701 最高纺织品安全等级，成人服装常为 B 类，误标 A 类或无报告标称极易触发品质抽检处罚。",
        suggestion="请核验吊牌安全类别与质检报告：确属 A 类请标明执行标准与报告编号；若实际为 B 类直接接触皮肤类，改为“符合国标 B 类亲肤安全标准”。",
    ),
    ComplianceRule(
        id="AD-MED-005",
        level="medium",
        category="肖像与品牌侵权风险",
        term="明星同款/大牌同款/平替",
        pattern=r"(?:明星同款|网红同款|达人同款|专柜同款|大牌同款|奢牌同款|同厂同源|大牌平替|某(?:星|牌)同款)",
        reason="“明星同款/大牌同款/平替”涉及肖像权、商标侵权及攀附商誉不正当竞争风险，抖音/小红书/天猫均列为重点风控词。",
        suggestion="删除“明星/大牌同款”字样，改为风格化表达，如“老钱风极简通勤款”“简约都会休闲版型”“秀场灵感剪裁”。",
    ),
    ComplianceRule(
        id="AD-MED-006",
        level="medium",
        category="专利宣称合规要求",
        term="专利设计/专利面料",
        pattern=r"(?:专利(?:设计|版型|面料|技术|工艺|剪裁)|发明专利|实用新型专利|外观专利)",
        reason="《广告法》第十二条规定，广告中涉及专利产品或者专利方法的，应当标明专利号和专利种类；未获授权禁止宣称专利。",
        suggestion="若持有有效专利，请紧随其后注明“专利种类 + 专利号（如外观设计专利 ZLxxxxxxxx.x）”；否则改为“原创立体剪裁”或“自研特色版型”。",
    ),
    ComplianceRule(
        id="AD-MED-007",
        level="medium",
        category="价格欺诈与虚假促销风险",
        term="限时最后一天/全网最低价/原价虚标",
        pattern=r"(?:限时最后一天|最后一天(?:特惠|抢购|清仓|折)?|今日最后(?:一天|几小时)?|倒计时最后|全网最低价?|历史最低价?|全年最低价?|亏本清仓|跳楼价|破价清仓|(?<![折现活动])原价\s*[:：]?\s*[¥￥]?\s*\d+)",
        reason="《明码标价和禁止价格欺诈规定》严查虚假“最后一天”“全网最低价”及无 7 日最低成交价依据的“原价”对比。",
        suggestion="写明具体明确的起止日期（如“活动时间：X月X日-X月X日”），将“原价”改为有吊牌依据的“吊牌价/参考价”，删除“全网最低/最后一天”。",
    ),
    ComplianceRule(
        id="AD-MED-008",
        level="medium",
        category="环保与认证证书核验",
        term="有机棉/国际认证宣称",
        pattern=r"(?:有机棉|GOTS\s*认证|OEKO-?TEX(?:\s*100)?|SGS\s*认证|绿色环保认证)",
        reason="宣称国际认证或有机原料须具备有效期内且主体一致的证书编号，平台不定期复核证书真伪。",
        suggestion="如实公示有效证书编号与认证机构；若暂无授权证书，建议改为“天然植物纤维面料”或“环保活性印染”。",
    ),
)


# ---------------------------------------------------------------------------
# Rule compilation & custom rule extension
# ---------------------------------------------------------------------------
@dataclass
class CompiledRule:
    rule: ComplianceRule
    regex: re.Pattern[str]
    whitelist_regexes: tuple[re.Pattern[str], ...]


def load_ruleset(custom_rules_path: str | Path | None = None) -> tuple[list[CompiledRule], list[re.Pattern[str]]]:
    """Load built-in ruleset and optionally merge a custom JSON rules file."""
    rules_map: dict[str, ComplianceRule] = {r.id: r for r in BUILTIN_RULES}
    global_wl_strs: list[str] = list(DEFAULT_GLOBAL_WHITELIST_PATTERNS)

    if custom_rules_path is not None:
        p = Path(custom_rules_path)
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            extra_rules = raw
            extra_wl = []
            disable_ids: list[str] = []
        elif isinstance(raw, dict):
            extra_rules = raw.get("rules", [])
            extra_wl = raw.get("whitelist", [])
            disable_ids = raw.get("disable_ids", [])
        else:
            raise ValueError("Custom rules JSON must be a list or an object with 'rules'/'whitelist'/'disable_ids'")

        for rid in disable_ids:
            rules_map.pop(str(rid), None)

        for idx, item in enumerate(extra_rules):
            if not isinstance(item, dict):
                raise ValueError(f"Custom rule #{idx} must be a JSON object")
            rid = str(item.get("id") or f"CUSTOM-{idx + 1:03d}")
            level = str(item.get("level", "medium")).lower()
            if level not in ("high", "medium"):
                raise ValueError(f"Custom rule {rid}: level must be 'high' or 'medium', got {level!r}")
            pattern = str(item.get("pattern", "")).strip()
            if not pattern:
                raise ValueError(f"Custom rule {rid}: 'pattern' is required")
            # Validate regex immediately
            re.compile(pattern, re.IGNORECASE)
            wl_list = tuple(str(w) for w in item.get("whitelist_patterns", []))
            for w in wl_list:
                re.compile(w, re.IGNORECASE)
            platforms = tuple(str(pl) for pl in item.get("platforms", ("淘宝/天猫", "拼多多", "抖音", "小红书", "京东")))
            rules_map[rid] = ComplianceRule(
                id=rid,
                level=level,
                category=str(item.get("category", "自定义合规规则")),
                term=str(item.get("term", rid)),
                pattern=pattern,
                reason=str(item.get("reason", "命中自定义合规词库规则。")),
                suggestion=str(item.get("suggestion", "请按店铺与平台合规规范改写该表述。")),
                platforms=platforms,
                whitelist_patterns=wl_list,
            )

        for w in extra_wl:
            ws = str(w)
            re.compile(ws, re.IGNORECASE)
            global_wl_strs.append(ws)

    compiled_rules: list[CompiledRule] = []
    for r in rules_map.values():
        compiled_rules.append(
            CompiledRule(
                rule=r,
                regex=re.compile(r.pattern, re.IGNORECASE),
                whitelist_regexes=tuple(re.compile(w, re.IGNORECASE) for w in r.whitelist_patterns),
            )
        )
    compiled_global_wl = [re.compile(w, re.IGNORECASE) for w in global_wl_strs]
    return compiled_rules, compiled_global_wl


# ---------------------------------------------------------------------------
# Safe Zip / OOXML (.xlsx / .docx) reader with Zip Bomb + XXE protection
# ---------------------------------------------------------------------------
def _safe_zip_read_xml_members(
    path: Path,
    member_predicate: Any,
    *,
    max_entries: int = MAX_ZIP_ENTRIES,
    max_single: int = MAX_ZIP_SINGLE_UNCOMPRESSED,
    max_total: int = MAX_ZIP_TOTAL_UNCOMPRESSED,
    max_ratio: float = MAX_ZIP_COMPRESSION_RATIO,
) -> dict[str, ET.Element]:
    """Read and parse XML members from an OOXML zip archive with strict Zip Bomb and XXE checks."""
    if not zipfile.is_zipfile(path):
        raise DocumentSecurityError(f"Not a valid ZIP/OOXML archive: {path.name}")

    parsed: dict[str, ET.Element] = {}
    total_read = 0

    with zipfile.ZipFile(path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise DocumentSecurityError(
                f"Zip Bomb protection: archive has {len(infos)} entries (limit {max_entries})"
            )

        # Pre-check declared sizes and path traversal
        declared_total = 0
        for info in infos:
            norm_name = info.filename.replace("\\", "/")
            if norm_name.startswith("/") or ".." in norm_name.split("/"):
                raise DocumentSecurityError(f"Path traversal entry rejected in archive: {info.filename!r}")
            declared_total += max(0, info.file_size)
            if info.file_size > max_single:
                raise DocumentSecurityError(
                    f"Zip Bomb protection: member {info.filename!r} declares {info.file_size} bytes > {max_single}"
                )
            if info.file_size > RATIO_CHECK_MIN_BYTES:
                comp = max(1, info.compress_size)
                ratio = info.file_size / comp
                if ratio > max_ratio:
                    raise DocumentSecurityError(
                        f"Zip Bomb protection: member {info.filename!r} compression ratio {ratio:.1f}x > {max_ratio}x"
                    )
        if declared_total > max_total:
            raise DocumentSecurityError(
                f"Zip Bomb protection: total declared uncompressed size {declared_total} > {max_total}"
            )

        # Stream-read matching XML members with hard byte limit (defeats spoofed headers!)
        for info in infos:
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            if not member_predicate(name):
                continue
            remaining = max_total - total_read
            read_cap = min(max_single, remaining)
            if read_cap <= 0:
                raise DocumentSecurityError(
                    f"Zip Bomb protection: total decompressed bytes exceeded {max_total}"
                )
            with zf.open(info, "r") as fp:
                raw = fp.read(read_cap + 1)
            if len(raw) > read_cap:
                raise DocumentSecurityError(
                    f"Zip Bomb protection: actual decompressed size of {name!r} exceeded limit {read_cap}"
                )
            total_read += len(raw)
            if len(raw) > RATIO_CHECK_MIN_BYTES:
                comp = max(1, info.compress_size)
                if (len(raw) / comp) > max_ratio:
                    raise DocumentSecurityError(
                        f"Zip Bomb protection: actual ratio of {name!r} exceeded {max_ratio}x"
                    )
            # XXE / Billion Laughs protection
            if XXE_FORBIDDEN_RE.search(raw):
                raise DocumentSecurityError(
                    f"XXE protection: forbidden <!ENTITY or <!DOCTYPE declaration found in {name!r}"
                )
            try:
                parsed[name] = ET.fromstring(raw)
            except ET.ParseError as exc:
                raise ValueError(f"Malformed XML in {path.name}::{name}: {exc}") from exc

    return parsed


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def extract_docx_segments(path: Path, source_label: str) -> list[TextSegment]:
    """Parse .docx paragraphs and table cells via pure stdlib zipfile + ElementTree."""
    members = _safe_zip_read_xml_members(
        path,
        lambda n: n == "word/document.xml"
        or (n.startswith("word/header") and n.endswith(".xml"))
        or (n.startswith("word/footer") and n.endswith(".xml")),
    )
    segments: list[TextSegment] = []
    ordered_names = sorted(members.keys(), key=lambda x: (0 if x == "word/document.xml" else 1, x))
    for name in ordered_names:
        root = members[name]
        part_prefix = "" if name == "word/document.xml" else f"{Path(name).stem}:"
        para_idx = 0
        for elem in root.iter():
            if _local_tag(elem.tag) == "p":
                texts: list[str] = []
                for sub in elem.iter():
                    st = _local_tag(sub.tag)
                    if st == "t" and sub.text:
                        texts.append(sub.text)
                    elif st == "tab":
                        texts.append("\t")
                    elif st == "br":
                        texts.append(" ")
                line = "".join(texts).strip()
                if line:
                    para_idx += 1
                    segments.append(
                        TextSegment(
                            source=source_label,
                            location=f"{part_prefix}P{para_idx}",
                            text=line,
                        )
                    )
    return segments


def extract_xlsx_segments(path: Path, source_label: str) -> list[TextSegment]:
    """Parse .xlsx worksheets & sharedStrings via pure stdlib zipfile + ElementTree."""
    members = _safe_zip_read_xml_members(
        path,
        lambda n: n in ("xl/sharedStrings.xml", "xl/workbook.xml", "xl/_rels/workbook.xml.rels")
        or (n.startswith("xl/worksheets/sheet") and n.endswith(".xml")),
    )

    # 1. Shared strings table
    shared_strings: list[str] = []
    if "xl/sharedStrings.xml" in members:
        ss_root = members["xl/sharedStrings.xml"]
        for si in ss_root:
            if _local_tag(si.tag) == "si":
                parts: list[str] = []
                for sub in si.iter():
                    if _local_tag(sub.tag) == "t" and sub.text:
                        parts.append(sub.text)
                shared_strings.append("".join(parts))

    # 2. Map sheet paths -> human sheet names
    rel_map: dict[str, str] = {}
    if "xl/_rels/workbook.xml.rels" in members:
        for rel in members["xl/_rels/workbook.xml.rels"]:
            if _local_tag(rel.tag) == "Relationship":
                rid = rel.attrib.get("Id", "")
                target = rel.attrib.get("Target", "").lstrip("/")
                if not target.startswith("xl/"):
                    target = f"xl/{target}"
                rel_map[rid] = posixpath.normpath(target)

    sheet_order: list[tuple[str, str]] = []
    if "xl/workbook.xml" in members:
        wb_root = members["xl/workbook.xml"]
        for elem in wb_root.iter():
            if _local_tag(elem.tag) == "sheet":
                sname = elem.attrib.get("name", "Sheet")
                rid = ""
                for k, v in elem.attrib.items():
                    if k.endswith("}id") or k == "r:id":
                        rid = v
                        break
                target = rel_map.get(rid, "")
                if target in members:
                    sheet_order.append((sname, target))

    # Fallback if workbook.xml absent
    seen_targets = {t for _, t in sheet_order}
    for mname in sorted(members.keys()):
        if mname.startswith("xl/worksheets/sheet") and mname.endswith(".xml") and mname not in seen_targets:
            sheet_order.append((Path(mname).stem, mname))

    segments: list[TextSegment] = []
    for sheet_name, target in sheet_order:
        ws_root = members[target]
        row_fallback = 0
        for elem in ws_root.iter():
            if _local_tag(elem.tag) == "row":
                row_fallback += 1
                row_num = elem.attrib.get("r", str(row_fallback))
                col_idx = 0
                for cell in elem:
                    if _local_tag(cell.tag) != "c":
                        continue
                    col_idx += 1
                    cell_ref = cell.attrib.get("r", f"R{row_num}C{col_idx}")
                    cell_type = cell.attrib.get("t", "")
                    val_text = ""
                    if cell_type == "s":
                        v_el = next((c for c in cell if _local_tag(c.tag) == "v"), None)
                        if v_el is not None and v_el.text and v_el.text.strip().isdigit():
                            sidx = int(v_el.text.strip())
                            if 0 <= sidx < len(shared_strings):
                                val_text = shared_strings[sidx]
                    elif cell_type == "inlineStr":
                        parts = [sub.text for sub in cell.iter() if _local_tag(sub.tag) == "t" and sub.text]
                        val_text = "".join(parts)
                    elif cell_type in ("str", "e", ""):
                        v_el = next((c for c in cell if _local_tag(c.tag) == "v"), None)
                        if v_el is not None and v_el.text:
                            val_text = v_el.text
                    val_text = val_text.strip()
                    if val_text:
                        segments.append(
                            TextSegment(
                                source=source_label,
                                location=f"{sheet_name}!{cell_ref}",
                                text=val_text,
                            )
                        )
    return segments


def _read_text_with_fallback(path: Path) -> str:
    size = path.stat().st_size
    if size > MAX_TEXT_FILE_BYTES:
        raise DocumentSecurityError(f"Text file {path.name} size {size} exceeds {MAX_TEXT_FILE_BYTES} bytes limit")
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def extract_json_segments(path: Path, source_label: str) -> list[TextSegment]:
    data = json.loads(_read_text_with_fallback(path))
    segments: list[TextSegment] = []

    def _walk(obj: Any, jpath: str) -> None:
        if isinstance(obj, str):
            text = obj.strip()
            if text:
                segments.append(TextSegment(source=source_label, location=jpath, text=text))
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                _walk(item, f"{jpath}[{i}]")
        elif isinstance(obj, dict):
            for k, v in obj.items():
                _walk(v, f"{jpath}.{k}")

    _walk(data, "$")
    return segments


def extract_csv_segments(path: Path, source_label: str) -> list[TextSegment]:
    text = _read_text_with_fallback(path)
    segments: list[TextSegment] = []
    reader = csv.reader(io.StringIO(text))
    headers: list[str] = []
    for row_idx, row in enumerate(reader, start=1):
        if row_idx == 1:
            headers = [c.strip() for c in row]
        for col_idx, cell in enumerate(row, start=1):
            val = cell.strip()
            if not val:
                continue
            col_name = headers[col_idx - 1] if (row_idx > 1 and col_idx - 1 < len(headers) and headers[col_idx - 1]) else f"C{col_idx}"
            segments.append(
                TextSegment(
                    source=source_label,
                    location=f"Row {row_idx} ({col_name})",
                    text=val,
                )
            )
    return segments


def extract_plain_segments(path: Path, source_label: str) -> list[TextSegment]:
    text = _read_text_with_fallback(path)
    segments: list[TextSegment] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if line.strip():
            segments.append(TextSegment(source=source_label, location=f"L{lineno}", text=line))
    return segments


def extract_file_segments(path: Path, base_dir: Path | None = None) -> list[TextSegment]:
    ext = path.suffix.lower()
    label = redact_path_display(str(path), base_dir=base_dir)
    if ext in (".txt", ".md", ".markdown"):
        return extract_plain_segments(path, label)
    if ext == ".json":
        return extract_json_segments(path, label)
    if ext == ".csv":
        return extract_csv_segments(path, label)
    if ext == ".docx":
        return extract_docx_segments(path, label)
    if ext == ".xlsx":
        return extract_xlsx_segments(path, label)
    raise ValueError(f"Unsupported copywriting file extension: {ext!r}")


# ---------------------------------------------------------------------------
# Span-level compliance scanner
# ---------------------------------------------------------------------------
def _make_snippet(text: str, start: int, end: int, radius: int = 48) -> str:
    """Redact sensitive paths/emails on full surrounding context BEFORE slicing so no partial secrets leak."""
    left_full = redact_sensitive_text(text[:start])
    mid = redact_sensitive_text(text[start:end])
    right_full = redact_sensitive_text(text[end:])

    prefix = "..." if len(left_full) > radius else ""
    suffix = "..." if len(right_full) > radius else ""
    left_cut = left_full[-radius:] if len(left_full) > radius else left_full
    right_cut = right_full[:radius] if len(right_full) > radius else right_full
    return f"{prefix}{left_cut}{mid}{right_cut}{suffix}"


def _span_is_exempt(
    span: tuple[int, int],
    wl_spans: Sequence[tuple[int, int, str]],
) -> str | None:
    ms, me = span
    for ws, we, wtxt in wl_spans:
        # Exempt if match lies strictly inside whitelist span or >=70% covered by whitelist span
        overlap = max(0, min(me, we) - max(ms, ws))
        mlen = max(1, me - ms)
        if (ms >= ws and me <= we) or (overlap / mlen >= 0.7):
            return wtxt
    return None


def scan_segments(
    segments: Sequence[TextSegment],
    compiled_rules: Sequence[CompiledRule],
    global_wl: Sequence[re.Pattern[str]],
) -> tuple[list[CopyFinding], list[WhitelistExemption]]:
    findings: list[CopyFinding] = []
    exemptions: list[WhitelistExemption] = []

    for seg in segments:
        text = seg.text
        # Compute global whitelist spans once per segment
        global_wl_spans: list[tuple[int, int, str]] = []
        for wpat in global_wl:
            for wm in wpat.finditer(text):
                global_wl_spans.append((wm.start(), wm.end(), wm.group(0)))

        seg_hits: list[CopyFinding] = []
        for cr in compiled_rules:
            local_wl_spans = list(global_wl_spans)
            for lw in cr.whitelist_regexes:
                for lwm in lw.finditer(text):
                    local_wl_spans.append((lwm.start(), lwm.end(), lwm.group(0)))

            for m in cr.regex.finditer(text):
                span = (m.start(), m.end())
                exempt_ctx = _span_is_exempt(span, local_wl_spans)
                if exempt_ctx is not None:
                    exemptions.append(
                        WhitelistExemption(
                            rule_id=cr.rule.id,
                            matched_text=m.group(0),
                            exempt_context=redact_sensitive_text(exempt_ctx),
                            source=seg.source,
                            location=seg.location,
                        )
                    )
                    continue

                seg_hits.append(
                    CopyFinding(
                        rule_id=cr.rule.id,
                        level=cr.rule.level,
                        category=cr.rule.category,
                        term=cr.rule.term,
                        matched_text=m.group(0),
                        source=seg.source,
                        location=seg.location,
                        snippet=_make_snippet(text, m.start(), m.end()),
                        reason=cr.rule.reason,
                        suggestion=cr.rule.suggestion,
                        platforms=list(cr.rule.platforms),
                        span=span,
                    )
                )

        # Deduplicate overlapping spans (prefer high over medium, then longer match)
        seg_hits.sort(
            key=lambda f: (
                0 if f.level == "high" else 1,
                -(f.span[1] - f.span[0]),
                f.span[0],
            )
        )
        kept: list[CopyFinding] = []
        for h in seg_hits:
            hs, he = h.span
            overlapped = False
            for k in kept:
                ks, ke = k.span
                if hs >= ks and he <= ke:
                    overlapped = True
                    break
            if not overlapped:
                kept.append(h)

        kept.sort(key=lambda f: f.span[0])
        findings.extend(kept)

    return findings, exemptions


def discover_copy_files(targets: Iterable[str | Path]) -> list[Path]:
    files: list[Path] = []
    seen: set[Path] = set()
    for t in targets:
        p = Path(t)
        if not p.exists():
            raise FileNotFoundError(f"Copy target does not exist: {t}")
        if p.is_file():
            rp = Path(os.path.realpath(p))
            if rp not in seen:
                seen.add(rp)
                files.append(p)
        elif p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file() and child.suffix.lower() in SUPPORTED_COPY_EXTS:
                    rp = Path(os.path.realpath(child))
                    if rp not in seen:
                        seen.add(rp)
                        files.append(child)
    return files


def run_copy_check(
    *,
    targets: Sequence[str | Path] = (),
    inline_text: str | None = None,
    custom_rules: str | Path | None = None,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Run full copywriting compliance audit over files/directories and/or inline text."""
    compiled_rules, global_wl = load_ruleset(custom_rules)
    all_segments: list[TextSegment] = []
    scanned_sources: list[str] = []
    errors: list[dict[str, str]] = []

    if inline_text is not None:
        scanned_sources.append("<inline-text>")
        for lineno, line in enumerate(inline_text.splitlines(), start=1):
            if line.strip():
                all_segments.append(TextSegment(source="<inline-text>", location=f"L{lineno}", text=line))

    files = discover_copy_files(targets) if targets else []
    for fp in files:
        label = redact_path_display(str(fp), base_dir=base_dir)
        scanned_sources.append(label)
        try:
            segs = extract_file_segments(fp, base_dir=base_dir)
            all_segments.extend(segs)
        except DocumentSecurityError as exc:
            errors.append({"source": label, "type": "security_blocked", "message": redact_sensitive_text(str(exc))})
        except Exception as exc:
            errors.append({"source": label, "type": "parse_error", "message": redact_sensitive_text(str(exc))})

    findings, exemptions = scan_segments(all_segments, compiled_rules, global_wl)
    high_count = sum(1 for f in findings if f.level == "high")
    medium_count = sum(1 for f in findings if f.level == "medium")

    if errors and any(e["type"] == "security_blocked" for e in errors):
        status = "error"
    elif high_count > 0:
        status = "fail"
    elif medium_count > 0:
        status = "warn"
    else:
        status = "pass"

    return {
        "status": status,
        "rules_loaded": len(compiled_rules),
        "sources_count": len(scanned_sources),
        "sources": scanned_sources,
        "segments_scanned": len(all_segments),
        "summary": {
            "total_findings": len(findings),
            "high_count": high_count,
            "medium_count": medium_count,
            "whitelisted_exemptions": len(exemptions),
            "errors_count": len(errors),
        },
        "findings": [f.to_dict() for f in findings],
        "exemptions": [e.to_dict() for e in exemptions],
        "errors": errors,
    }
