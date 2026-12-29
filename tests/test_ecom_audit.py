#!/usr/bin/env python3
"""
Comprehensive offline test suite for ecom-audit (22 unit & CLI integration tests).
Run with: python -B -m unittest -v test_ecom_audit.py
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import os
import re
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from copy_rules import (
    DocumentSecurityError,
    extract_docx_segments,
    extract_xlsx_segments,
    redact_path_display,
    redact_sensitive_text,
    run_copy_check,
)
from report_html import render_audit_html
from visual_scorer import detect_platform, run_visual_score, score_image

CLI_SCRIPT = ROOT / "ecom_audit.py"


def _make_textured_garment(h: int, w: int, base_rgb: tuple[int, int, int] = (82, 98, 114)) -> np.ndarray:
    """Create a realistic crisp woven-fabric textured garment patch (sharp edges + tonal folds)."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    # Soft vertical drape folds + fine textile weave + subtle collar/placket seam
    folds = 18.0 * np.sin(xx / 28.0) + 10.0 * np.cos(yy / 45.0)
    weave = 6.5 * np.sin(xx * 1.4) * np.cos(yy * 1.4)
    patch = np.empty((h, w, 3), dtype=np.float32)
    for c in range(3):
        patch[:, :, c] = base_rgb[c] + folds + weave
    # Add crisp button & collar seam contrast lines inside garment
    cx = w // 2
    patch[int(h * 0.12) : int(h * 0.42), max(0, cx - 3) : min(w, cx + 3), :] = (225, 222, 218)
    for by in (int(h * 0.18), int(h * 0.27), int(h * 0.36)):
        patch[by - 5 : by + 5, cx - 5 : cx + 5, :] = (42, 48, 56)
    return np.clip(patch, 12, 242).astype(np.uint8)


def _make_clean_product_image(
    path: Path,
    *,
    size: tuple[int, int] = (800, 800),
    bg_rgb: tuple[int, int, int] = (255, 255, 255),
    box_frac: tuple[float, float, float, float] = (0.14, 0.10, 0.86, 0.90),
    garment_rgb: tuple[int, int, int] = (82, 98, 114),
    quality: int = 92,
    exif: Any = None,
) -> Path:
    w, h = size
    arr = np.empty((h, w, 3), dtype=np.uint8)
    arr[:, :] = bg_rgb
    x0 = int(round(w * box_frac[0]))
    y0 = int(round(h * box_frac[1]))
    x1 = int(round(w * box_frac[2]))
    y1 = int(round(h * box_frac[3]))
    arr[y0:y1, x0:x1] = _make_textured_garment(y1 - y0, x1 - x0, base_rgb=garment_rgb)
    im = Image.fromarray(arr, mode="RGB")
    save_kw: dict[str, Any] = {"format": "JPEG", "quality": quality}
    if exif is not None:
        save_kw["exif"] = exif
    im.save(path, **save_kw)
    return path


def _write_minimal_docx(path: Path, paragraphs: list[str], header_text: str | None = None) -> Path:
    body_xml = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body_xml}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", doc_xml.encode("utf-8"))
        if header_text is not None:
            hdr_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                f"<w:p><w:r><w:t>{header_text}</w:t></w:r></w:p></w:hdr>"
            )
            zf.writestr("word/header1.xml", hdr_xml.encode("utf-8"))
    return path


def _write_minimal_xlsx(path: Path, sheet_name: str, shared_cells: list[tuple[str, str]], inline_cells: list[tuple[str, str]] = ()) -> Path:
    ss_items = "".join(f"<si><t>{txt}</t></si>" for _, txt in shared_cells)
    ss_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"{ss_items}</sst>"
    )
    wb_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{sheet_name}" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/></Relationships>'
    )
    row_xml_parts: list[str] = []
    for idx, (ref, _) in enumerate(shared_cells):
        rnum = re.sub(r"[^0-9]", "", ref) or str(idx + 1)
        row_xml_parts.append(f'<row r="{rnum}"><c r="{ref}" t="s"><v>{idx}</v></c></row>')
    for idx, (ref, txt) in enumerate(inline_cells):
        rnum = re.sub(r"[^0-9]", "", ref) or str(len(shared_cells) + idx + 1)
        row_xml_parts.append(f'<row r="{rnum}"><c r="{ref}" t="inlineStr"><is><t>{txt}</t></is></c></row>')
    ws_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(row_xml_parts)}</sheetData></worksheet>'
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/sharedStrings.xml", ss_xml.encode("utf-8"))
        zf.writestr("xl/workbook.xml", wb_xml.encode("utf-8"))
        zf.writestr("xl/_rels/workbook.xml.rels", rels_xml.encode("utf-8"))
        zf.writestr("xl/worksheets/sheet1.xml", ws_xml.encode("utf-8"))
    return path


class TestCopyCompliance(unittest.TestCase):
    def test_01_high_risk_advertising_law_hits(self) -> None:
        text = (
            "国家级最高级最佳工艺，打造第一品牌全网第一销量冠军！\n"
            "极致手感顶级面料，永久保新、100%不起球、100%不褪色、零缩水，假一赔万！\n"
            "穿后抗菌除螨治过敏、防辐射、瘦身燃脂。"
        )
        res = run_copy_check(inline_text=text)
        self.assertEqual(res["status"], "fail")
        high_terms = [f["matched_text"] for f in res["findings"] if f["level"] == "high"]
        for expected in (
            "国家级",
            "最高级",
            "最佳",
            "第一品牌",
            "全网第一",
            "销量冠军",
            "100%不起球",
            "100%不褪色",
            "零缩水",
            "假一赔万",
            "抗菌除螨治过敏",
            "防辐射",
            "瘦身燃脂",
        ):
            self.assertTrue(
                any(expected in h for h in high_terms),
                f"Expected high-risk term {expected!r} in {high_terms}",
            )
        for f in res["findings"]:
            self.assertTrue(len(f["suggestion"]) >= 8, f"Missing rewrite suggestion for {f}")

    def test_02_medium_risk_platform_triggers(self) -> None:
        text = (
            "采用新疆长绒棉 100%棉 纯棉织造，符合 A类婴幼儿标准。\n"
            "防晒 UPF50+ 专利设计，明星同款，限时最后一天全网最低价！"
        )
        res = run_copy_check(inline_text=text)
        self.assertEqual(res["status"], "warn")
        self.assertEqual(res["summary"]["high_count"], 0)
        med_terms = [f["matched_text"] for f in res["findings"] if f["level"] == "medium"]
        for expected in ("新疆长绒棉", "100%棉", "纯棉", "A类婴幼儿标准", "UPF50+", "专利设计", "明星同款", "限时最后一天", "全网最低价"):
            self.assertTrue(
                any(expected in m for m in med_terms),
                f"Expected medium-risk term {expected!r} in {med_terms}",
            )

    def test_03_whitelist_exemptions_zero_false_positives(self) -> None:
        safe_copy = (
            "物流包装：采用第一层打包防尘袋 + 第二层加厚纸箱，确保第一时间发出。\n"
            "水洗标说明：最佳洗涤温度 30°C，最高洗涤温度 40°C，最高熨烫温度 110°C。\n"
            "初次护理：第一次洗涤请反面轻柔机洗，切勿暴晒。"
        )
        res_safe = run_copy_check(inline_text=safe_copy)
        self.assertEqual(res_safe["status"], "pass")
        self.assertEqual(res_safe["summary"]["total_findings"], 0)
        self.assertGreaterEqual(res_safe["summary"]["whitelisted_exemptions"], 1)

        # Mixed line: care label must be exempted while real violation on SAME line is caught
        mixed = "最佳洗涤温度 30°C，第一层打包严实，但本款宣称全网第一且100%不起球！"
        res_mixed = run_copy_check(inline_text=mixed)
        matched = [f["matched_text"] for f in res_mixed["findings"]]
        self.assertIn("全网第一", matched)
        self.assertIn("100%不起球", matched)
        self.assertNotIn("最佳", matched)

    def test_04_custom_rules_extension_and_disable(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rules_path = Path(td) / "custom_rules.json"
            rules_path.write_text(
                json.dumps(
                    {
                        "disable_ids": ["AD-MED-001"],
                        "whitelist": [r"店铺自测内部用语顶级测试"],
                        "rules": [
                            {
                                "id": "BRAND-HIGH-01",
                                "level": "high",
                                "category": "品牌禁用词",
                                "term": "禁词演示",
                                "pattern": r"秒杀全行业",
                                "reason": "品牌风控红线词",
                                "suggestion": "改为“高性价比通勤款”",
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            res = run_copy_check(
                inline_text="纯棉面料，店铺自测内部用语顶级测试，绝对秒杀全行业！",
                custom_rules=rules_path,
            )
            ids = [f["rule_id"] for f in res["findings"]]
            self.assertIn("BRAND-HIGH-01", ids)
            self.assertNotIn("AD-MED-001", ids)  # disabled
            self.assertNotIn("AD-HIGH-003", ids)  # whitelisted by custom rule

    def test_05_json_and_csv_structured_copy_scan(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            jp = tdp / "listing.json"
            jp.write_text(
                json.dumps(
                    {"title": "商务休闲 POLO 衫", "skus": [{"name": "雾霾蓝", "desc": "全网第一顶级工艺"}]},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            cp = tdp / "skus.csv"
            cp.write_text("款号,卖点\nP001,采用新疆长绒棉防晒 UPF50+\n", encoding="utf-8")

            res = run_copy_check(targets=[jp, cp], base_dir=tdp)
            locs = {f["location"] for f in res["findings"]}
            self.assertIn("$.skus[0].desc", locs)
            self.assertIn("Row 2 (卖点)", locs)

    def test_06_docx_stdlib_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dp = Path(td) / "detail.docx"
            _write_minimal_docx(
                dp,
                paragraphs=[
                    "最佳洗涤温度 30°C，第一层打包防水袋。",
                    "本款 POLO 衫全网第一，承诺零缩水，采用新疆长绒棉。",
                ],
                header_text="限时最后一天清仓",
            )
            res = run_copy_check(targets=[dp], base_dir=Path(td))
            matched = {(f["location"], f["matched_text"]) for f in res["findings"]}
            self.assertIn(("P2", "全网第一"), matched)
            self.assertIn(("P2", "零缩水"), matched)
            self.assertIn(("P2", "新疆长绒棉"), matched)
            self.assertIn(("header1:P1", "限时最后一天"), matched)
            # Care label paragraph P1 must have zero findings
            self.assertFalse(any(f["location"] == "P1" for f in res["findings"]))

    def test_07_xlsx_stdlib_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            xp = Path(td) / "copy_sheet.xlsx"
            _write_minimal_xlsx(
                xp,
                sheet_name="主图文案",
                shared_cells=[
                    ("A1", "最佳洗涤温度 30°C"),
                    ("B2", "销量冠军 100%不起球"),
                ],
                inline_cells=[("C3", "明星同款 专利设计")],
            )
            res = run_copy_check(targets=[xp], base_dir=Path(td))
            locs = {(f["location"], f["matched_text"]) for f in res["findings"]}
            self.assertIn(("主图文案!B2", "销量冠军"), locs)
            self.assertIn(("主图文案!B2", "100%不起球"), locs)
            self.assertIn(("主图文案!C3", "明星同款"), locs)
            self.assertIn(("主图文案!C3", "专利设计"), locs)
            self.assertFalse(any(f["location"] == "主图文案!A1" for f in res["findings"]))

    def test_08_zip_bomb_protection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            # 1) High-ratio single member bomb (12 MB of spaces -> tiny compressed zip)
            bomb1 = Path(td) / "bomb_ratio.xlsx"
            with zipfile.ZipFile(bomb1, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("xl/sharedStrings.xml", b" " * (12 * 1024 * 1024))
            with self.assertRaises(DocumentSecurityError):
                extract_xlsx_segments(bomb1, "bomb_ratio.xlsx")

            # 2) Excess member count bomb (>500 entries)
            bomb2 = Path(td) / "bomb_entries.docx"
            with zipfile.ZipFile(bomb2, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for i in range(520):
                    zf.writestr(f"word/extra_{i}.xml", b"<x/>")
            with self.assertRaises(DocumentSecurityError):
                extract_docx_segments(bomb2, "bomb_entries.docx")

            # Batch run_copy_check reports security_blocked gracefully without crashing
            res = run_copy_check(targets=[bomb1], base_dir=Path(td))
            self.assertEqual(res["status"], "error")
            self.assertEqual(res["errors"][0]["type"], "security_blocked")

    def test_09_xxe_entity_protection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            xxe_docx = Path(td) / "xxe.docx"
            evil_xml = (
                b'<?xml version="1.0"?>'
                b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///example/blocked.txt">]>'
                b"<w:document><w:body><w:p><w:r><w:t>&xxe;</w:t></w:r></w:p></w:body></w:document>"
            )
            with zipfile.ZipFile(xxe_docx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("word/document.xml", evil_xml)
            with self.assertRaises(DocumentSecurityError):
                extract_docx_segments(xxe_docx, "xxe.docx")

    def test_10_zip_path_traversal_protection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            trav = Path(td) / "traversal.docx"
            with zipfile.ZipFile(trav, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("../escape.xml", b"<a/>")
            with self.assertRaises(DocumentSecurityError):
                extract_docx_segments(trav, "traversal.docx")


class TestVisualScoring(unittest.TestCase):
    def test_11_visual_sharp_vs_blurry(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            p_sharp = _make_clean_product_image(tdp / "taobao_sharp.jpg", bg_rgb=(215, 206, 192))
            p_blur = tdp / "taobao_blur.jpg"
            with Image.open(p_sharp) as im:
                im.filter(ImageFilter.GaussianBlur(radius=5.0)).save(p_blur, quality=92)

            r_sharp = score_image(p_sharp, platform="taobao_main_1x1")
            r_blur = score_image(p_blur, platform="taobao_main_1x1")
            self.assertEqual(r_sharp["status"], "pass")
            self.assertGreaterEqual(r_sharp["scores"]["sharpness"], 80.0)
            self.assertLess(r_blur["scores"]["sharpness"], 48.0)
            self.assertGreater(r_sharp["scores"]["sharpness"] - r_blur["scores"]["sharpness"], 35.0)
            self.assertEqual(r_blur["status"], "fail")

    def test_12_visual_exposure_over_under_and_white_cutout(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            # 1) Pure-white studio cutout must NOT be penalized as overexposed
            p_cutout = _make_clean_product_image(tdp / "pdd_cutout.jpg", bg_rgb=(255, 255, 255))
            r_cutout = score_image(p_cutout, platform="pdd_white_1x1")
            self.assertGreaterEqual(r_cutout["scores"]["exposure"], 90.0)
            self.assertEqual(r_cutout["metrics"]["exposure"]["evaluated_region"], "foreground_cutout")

            # 2) Globally overexposed washed-out photo
            p_over = tdp / "over.jpg"
            base = np.asarray(Image.open(p_cutout).convert("RGB"), dtype=np.float32)
            over_arr = np.clip(base * 0.4 + 215.0, 0, 255).astype(np.uint8)
            Image.fromarray(over_arr).save(p_over, quality=92)
            r_over = score_image(p_over, platform="taobao_main_1x1")
            self.assertLess(r_over["scores"]["exposure"], 50.0)
            self.assertEqual(r_over["status"], "fail")

            # 3) Severely underexposed dead-black photo
            p_under = tdp / "under.jpg"
            under_arr = np.full((800, 800, 3), 1, dtype=np.uint8)
            under_arr[150:650, 150:650] = (18, 20, 22)
            Image.fromarray(under_arr).save(p_under, quality=92)
            r_under = score_image(p_under, platform="taobao_main_1x1")
            self.assertLess(r_under["scores"]["exposure"], 50.0)
            self.assertEqual(r_under["status"], "fail")

    def test_13_visual_composition_golden_vs_edge_touch_vs_tiny(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            p_good = _make_clean_product_image(tdp / "good.jpg", box_frac=(0.14, 0.10, 0.86, 0.90))
            p_edge = _make_clean_product_image(tdp / "edge.jpg", box_frac=(0.0, 0.0, 0.72, 0.84))
            p_tiny = _make_clean_product_image(tdp / "tiny.jpg", box_frac=(0.40, 0.40, 0.60, 0.60))

            r_good = score_image(p_good, platform="taobao_main_1x1")
            r_edge = score_image(p_edge, platform="taobao_main_1x1")
            r_tiny = score_image(p_tiny, platform="taobao_main_1x1")

            self.assertGreaterEqual(r_good["scores"]["composition"], 92.0)
            self.assertLess(r_edge["scores"]["composition"], 55.0)
            self.assertTrue(len(r_edge["metrics"]["composition"]["touching_sides"]) >= 2)
            self.assertLess(r_tiny["scores"]["composition"], 40.0)
            self.assertEqual(r_edge["status"], "fail")
            self.assertEqual(r_tiny["status"], "fail")

    def test_14_visual_white_bg_strict_vs_gray_bg(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            p_white = _make_clean_product_image(tdp / "white.jpg", bg_rgb=(255, 255, 255))
            p_gray = _make_clean_product_image(tdp / "gray.jpg", bg_rgb=(220, 220, 220))

            r_white = score_image(p_white, platform="pdd_white_1x1", require_white_bg=True)
            r_gray = score_image(p_gray, platform="pdd_white_1x1", require_white_bg=True)

            self.assertGreaterEqual(r_white["scores"]["white_bg"], 95.0)
            self.assertEqual(r_white["status"], "pass")
            self.assertLess(r_gray["scores"]["white_bg"], 40.0)
            self.assertEqual(r_gray["status"], "fail")
            self.assertTrue(any(i["dimension"] == "white_bg" and i["level"] == "high" for i in r_gray["issues"]))

    def test_15_visual_color_natural_vs_cast_and_oversat(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            p_nat = _make_clean_product_image(tdp / "nat.jpg", bg_rgb=(224, 220, 214), garment_rgb=(92, 102, 112))
            p_yel = _make_clean_product_image(tdp / "yel.jpg", bg_rgb=(242, 226, 130), garment_rgb=(175, 160, 72))
            p_neon = _make_clean_product_image(tdp / "neon.jpg", bg_rgb=(255, 20, 220), garment_rgb=(10, 255, 20))

            r_nat = score_image(p_nat, platform="taobao_main_1x1")
            r_yel = score_image(p_yel, platform="taobao_main_1x1")
            r_neon = score_image(p_neon, platform="taobao_main_1x1")

            self.assertGreaterEqual(r_nat["scores"]["color_naturalness"], 90.0)
            self.assertLess(r_yel["scores"]["color_naturalness"], 55.0)
            self.assertIn("偏黄", r_yel["metrics"]["color_naturalness"]["cast_label"])
            self.assertLess(r_neon["scores"]["color_naturalness"], 50.0)

    def test_16_visual_spec_resolution_aspect_kb_and_exif(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            # Low-res + wrong aspect + GPS & Artist EXIF
            p_bad = tdp / "bad_spec.jpg"
            ex = Image.Exif()
            ex[315] = "PrivateAuthor"
            ex[34853] = {1: "N", 2: (31.0, 14.0, 0.0)}
            _make_clean_product_image(p_bad, size=(600, 400), exif=ex)

            r_bad = score_image(p_bad, platform="taobao_main_1x1")
            self.assertEqual(r_bad["status"], "fail")
            self.assertLess(r_bad["scores"]["spec_compliance"], 45.0)
            self.assertFalse(r_bad["metrics"]["spec_compliance"]["resolution_ok"])
            self.assertFalse(r_bad["metrics"]["spec_compliance"]["aspect_ok"])
            self.assertTrue(r_bad["metrics"]["spec_compliance"]["exif"]["has_gps"])
            self.assertIn("Artist", r_bad["metrics"]["spec_compliance"]["exif"]["personal_tags"])

    def test_17_visual_platform_auto_detection(self) -> None:
        self.assertEqual(detect_platform(Path("pdd_white_1x1/item.jpg")), "pdd_white_1x1")
        self.assertEqual(detect_platform(Path("taobao_main_1x1/item.jpg")), "taobao_main_1x1")
        self.assertEqual(detect_platform(Path("taobao_main_3x4/item.jpg")), "taobao_main_3x4")
        self.assertEqual(detect_platform(Path("xhs_douyin_3x4/item.jpg")), "xhs_douyin_3x4")
        self.assertEqual(detect_platform(Path("detail_790/item.jpg")), "detail_790")
        self.assertEqual(detect_platform(Path("misc/photo.jpg")), "generic")


class TestHtmlReportAndCli(unittest.TestCase):
    def test_18_html_theme_zero_external_zero_black_zero_setinterval(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            img = _make_clean_product_image(tdp / "pdd_white_1x1.jpg")
            vis = run_visual_score([img], platform="pdd_white_1x1", include_thumbnails=True, base_dir=tdp)
            cpy = run_copy_check(inline_text="全网第一 100%不起球 新疆长绒棉 最佳洗涤温度 30°C")
            html_out = render_audit_html(
                {
                    "generated_at": "2026-12-29 18:00:00 +08:00",
                    "elapsed_ms": 42.5,
                    "overall_status": "fail",
                    "visual": vis,
                    "copy": cpy,
                }
            )
            self.assertIn("#0f172a", html_out)
            self.assertIn("#162033", html_out)
            self.assertIn("<svg ", html_out)
            self.assertIn("data:image/jpeg;base64,", html_out)
            self.assertIsNone(re.search(r"https?://", html_out, re.IGNORECASE))
            self.assertIsNone(re.search(r'(?:src|href)\s*=\s*["\']\s*//', html_out, re.IGNORECASE))
            self.assertIsNone(re.search(r"#000000\b", html_out, re.IGNORECASE))
            self.assertIsNone(re.search(r"#000(?![0-9a-fA-F])", html_out, re.IGNORECASE))
            self.assertIsNone(re.search(r"rgba?\(\s*0\s*,\s*0\s*,\s*0\b", html_out, re.IGNORECASE))
            self.assertNotIn("setInterval", html_out)

    def test_19_html_xss_escaping_and_privacy_redaction(self) -> None:
        xss_text = (
            '<script>alert("xss")</script> "><img src=x onerror=alert(1)> 全网第一\n'
            r'联系 owner@example.com 路径 C:\Users\alice\Desktop\plan.md 零缩水'
        )
        cpy = run_copy_check(inline_text=xss_text)
        html_out = render_audit_html(
            {
                "generated_at": "2026-12-29 18:00:00 +08:00",
                "elapsed_ms": 12.0,
                "overall_status": "fail",
                "visual": None,
                "copy": cpy,
            },
            title='<script>alert("title")</script> 体检报告',
        )
        # Raw XSS payloads must never appear unescaped
        self.assertNotIn('<script>alert("xss")</script>', html_out)
        self.assertNotIn('<script>alert("title")</script>', html_out)
        self.assertNotIn("<img src=x onerror=alert(1)>", html_out)
        self.assertIn("&lt;script&gt;", html_out)
        # Private paths and emails must be globally redacted (even before snippet slicing!)
        self.assertNotIn("owner@example.com", html_out)
        self.assertNotIn("alice", html_out)
        self.assertNotIn("Desktop", html_out)
        self.assertNotIn(r"C:\Users", html_out)
        self.assertIn("[REDACTED_EMAIL]", html_out)
        self.assertIn("&lt;local-path&gt;/plan.md", html_out)
        self.assertEqual(redact_sensitive_text("mail: a.b@example.org"), "mail: [REDACTED_EMAIL]")

    def test_20_cli_copy_check_json_and_exit_codes(self) -> None:
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
        # Clean care-label text -> exit 0
        p_ok = subprocess.run(
            [sys.executable, "-B", str(CLI_SCRIPT), "copy-check", "--text", "最佳洗涤温度 30°C，第一层打包严实", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.assertEqual(p_ok.returncode, 0, p_ok.stderr)
        d_ok = json.loads(p_ok.stdout)
        self.assertEqual(d_ok["overall_status"], "pass")
        self.assertEqual(d_ok["copy"]["summary"]["total_findings"], 0)

        # Red-line text -> exit 2
        p_fail = subprocess.run(
            [sys.executable, "-B", str(CLI_SCRIPT), "copy-check", "--text", "全网第一 零缩水", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.assertEqual(p_fail.returncode, 2, p_fail.stderr)
        d_fail = json.loads(p_fail.stdout)
        self.assertEqual(d_fail["overall_status"], "fail")
        self.assertGreaterEqual(d_fail["copy"]["summary"]["high_count"], 2)

        # Medium-only -> exit 0 normally, exit 2 with --strict
        p_med = subprocess.run(
            [sys.executable, "-B", str(CLI_SCRIPT), "copy-check", "--text", "新疆长绒棉", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.assertEqual(p_med.returncode, 0)
        p_med_strict = subprocess.run(
            [sys.executable, "-B", str(CLI_SCRIPT), "copy-check", "--text", "新疆长绒棉", "--strict", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.assertEqual(p_med_strict.returncode, 2)

    def test_21_cli_visual_score_json_and_exit_codes(self) -> None:
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            p_ok = _make_clean_product_image(tdp / "pdd_white_1x1.jpg", bg_rgb=(255, 255, 255))
            p_bad = _make_clean_product_image(tdp / "gray_bg.jpg", bg_rgb=(215, 215, 215))

            r1 = subprocess.run(
                [sys.executable, "-B", str(CLI_SCRIPT), "visual-score", str(p_ok), "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            d1 = json.loads(r1.stdout)
            self.assertEqual(d1["visual"]["items"][0]["status"], "pass")

            r2 = subprocess.run(
                [sys.executable, "-B", str(CLI_SCRIPT), "visual-score", str(p_bad), "--require-white-bg", "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
            )
            self.assertEqual(r2.returncode, 2, r2.stderr)
            d2 = json.loads(r2.stdout)
            self.assertEqual(d2["visual"]["items"][0]["status"], "fail")

    def test_22_cli_audit_combined_end_to_end(self) -> None:
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            img_dir = tdp / "imgs"
            img_dir.mkdir()
            _make_clean_product_image(img_dir / "pdd_white_1x1.jpg", bg_rgb=(255, 255, 255))
            clean_md = tdp / "clean.md"
            clean_md.write_text("优选高支精梳面料，最佳洗涤温度 30°C，第一层打包防水袋。", encoding="utf-8")
            html_out = tdp / "out.html"
            json_out = tdp / "out.json"

            r_pass = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(CLI_SCRIPT),
                    "audit",
                    "--images",
                    str(img_dir),
                    "--copy",
                    str(clean_md),
                    "--html",
                    str(html_out),
                    "--json-out",
                    str(json_out),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
            )
            self.assertEqual(r_pass.returncode, 0, r_pass.stderr + r_pass.stdout)
            self.assertTrue(html_out.is_file())
            self.assertTrue(json_out.is_file())
            rep = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(rep["overall_status"], "pass")
            self.assertEqual(rep["visual"]["summary"]["pass_count"], 1)
            self.assertEqual(rep["copy"]["summary"]["total_findings"], 0)

    def test_23_cli_version_help_and_short_path_redaction(self) -> None:
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
        ver = subprocess.run(
            [sys.executable, "-B", str(CLI_SCRIPT), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.assertEqual(ver.returncode, 0, ver.stderr)
        self.assertIn("1.0.0", ver.stdout)

        hlp = subprocess.run(
            [sys.executable, "-B", str(CLI_SCRIPT), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.assertEqual(hlp.returncode, 0, hlp.stderr)
        self.assertIn("copy-check", hlp.stdout)
        self.assertIn("visual-score", hlp.stdout)
        self.assertIn("audit", hlp.stdout)

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            sub = base / "sub"
            sub.mkdir()
            target = sub / "note.md"
            target.write_text("ok", encoding="utf-8")
            rel = redact_path_display(str(target), base_dir=Path(os.path.realpath(base)))
            self.assertEqual(rel, "sub/note.md")


if __name__ == "__main__":
    unittest.main(verbosity=2)
