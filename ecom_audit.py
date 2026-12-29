#!/usr/bin/env python3
"""
ecom_audit.py — China E-Commerce Apparel Pre-Listing Dual Compliance Audit Engine.

Subcommands:
  copy-check    Advertising Law & 5-platform apparel copywriting compliance scanner
  visual-score  6-dimensional objective apparel image visual & spec scorer
  audit         Combined visual + copywriting pre-listing audit & offline HTML report

Exit codes:
  0  Pass (no high-risk copy findings and no failed images; with --strict also no medium/warn)
  2  Compliance findings detected (red-line copy violation or failed image)
  1  Runtime / input / security error
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import datetime as dt
import json
import os
import time
from pathlib import Path
from typing import Any, Sequence

# Ensure sibling modules resolve cleanly regardless of current working directory
_THIS_DIR = Path(os.path.realpath(__file__)).parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from copy_rules import DocumentSecurityError, redact_sensitive_text, run_copy_check
from report_html import render_audit_html
from visual_scorer import PLATFORM_PROFILES, run_visual_score, score_image

__version__ = "1.0.0"


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _strip_thumbnails_for_json(obj: Any) -> Any:
    """Keep JSON artifacts lightweight by omitting inline base64 thumbnails."""
    if isinstance(obj, dict):
        return {
            k: _strip_thumbnails_for_json(v)
            for k, v in obj.items()
            if k != "thumbnail_data_uri"
        }
    if isinstance(obj, list):
        return [_strip_thumbnails_for_json(x) for x in obj]
    return obj


def _write_json(path: str | Path, payload: dict[str, Any]) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    clean = _strip_thumbnails_for_json(payload)
    p.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def _write_html(path: str | Path, html_text: str) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(html_text, encoding="utf-8")
    return p


def _resolve_base_dir(paths: Sequence[str | Path]) -> Path | None:
    if len(paths) == 1:
        p = Path(paths[0])
        if p.is_dir():
            return p
        return p.parent
    return None


def _print_copy_summary(res: dict[str, Any]) -> None:
    s = res["summary"]
    print(
        f"[copy-check] status={res['status'].upper()} | sources={res['sources_count']} | "
        f"high={s['high_count']} medium={s['medium_count']} "
        f"exempted={s['whitelisted_exemptions']} errors={s['errors_count']}"
    )
    for f in res["findings"]:
        lvl = "HIGH" if f["level"] == "high" else "MED "
        print(
            f"  [{lvl}] {f['rule_id']} {f['source']}:{f['location']} "
            f"命中「{f['matched_text']}」 -> 建议: {f['suggestion']}"
        )
    for err in res["errors"]:
        print(f"  [ERR ] {err['source']} ({err['type']}): {err['message']}")


def _print_visual_summary(res: dict[str, Any]) -> None:
    s = res["summary"]
    print(
        f"[visual-score] status={res['status'].upper()} | images={s['total_images']} | "
        f"avg={s['avg_total_score']:.1f} | pass={s['pass_count']} warn={s['warn_count']} "
        f"fail={s['fail_count']} | elapsed={res['elapsed_ms']:.1f}ms"
    )
    for it in res["items"]:
        sc = it["scores"]
        print(
            f"  [{it['status'].upper():4s}] {it['total_score']:5.1f} ({it['grade']}) "
            f"{it['platform']:15s} {it['filename']} | "
            f"锐度={sc['sharpness']:.0f} 曝光={sc['exposure']:.0f} 构图={sc['composition']:.0f} "
            f"白底={sc['white_bg']:.0f} 色彩={sc['color_naturalness']:.0f} 规格={sc['spec_compliance']:.0f}"
        )
        for iss in it["issues"]:
            print(f"         - ({iss['level']}) {iss['message']}")


def cmd_copy_check(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    targets = list(args.targets or [])
    if not targets and args.text is None:
        print("Error: copy-check requires at least one file/directory target or --text", file=sys.stderr)
        return 1

    base_dir = _resolve_base_dir(targets) if targets else None
    try:
        copy_res = run_copy_check(
            targets=targets,
            inline_text=args.text,
            custom_rules=args.rules,
            base_dir=base_dir,
        )
    except Exception as exc:
        print(f"Error: {redact_sensitive_text(str(exc))}", file=sys.stderr)
        return 1

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    payload: dict[str, Any] = {
        "schema": 1,
        "tool": f"ecom-audit v{__version__}",
        "command": "copy-check",
        "generated_at": _now_iso(),
        "elapsed_ms": elapsed_ms,
        "overall_status": copy_res["status"],
        "copy": copy_res,
    }

    if args.json_out:
        _write_json(args.json_out, payload)
    if args.html:
        _write_html(args.html, render_audit_html(payload, title=args.title or "电商服装文案合规体检报告"))

    if args.json:
        print(json.dumps(_strip_thumbnails_for_json(payload), ensure_ascii=False, indent=2))
    else:
        _print_copy_summary(copy_res)

    if copy_res["status"] == "error":
        return 1
    if args.no_fail:
        return 0
    if copy_res["summary"]["high_count"] > 0:
        return 2
    if args.strict and copy_res["summary"]["medium_count"] > 0:
        return 2
    return 0


def cmd_visual_score(args: argparse.Namespace) -> int:
    targets = list(args.targets or [])
    if not targets:
        print("Error: visual-score requires at least one image file or directory", file=sys.stderr)
        return 1

    base_dir = _resolve_base_dir(targets)
    try:
        vis_res = run_visual_score(
            targets=targets,
            platform=args.platform,
            require_white_bg=args.require_white_bg,
            min_score=args.min_score,
            include_thumbnails=bool(args.html),
            base_dir=base_dir,
        )
    except Exception as exc:
        print(f"Error: {redact_sensitive_text(str(exc))}", file=sys.stderr)
        return 1

    payload: dict[str, Any] = {
        "schema": 1,
        "tool": f"ecom-audit v{__version__}",
        "command": "visual-score",
        "generated_at": _now_iso(),
        "elapsed_ms": vis_res["elapsed_ms"],
        "overall_status": vis_res["status"],
        "visual": vis_res,
    }

    if args.json_out:
        _write_json(args.json_out, payload)
    if args.html:
        _write_html(args.html, render_audit_html(payload, title=args.title or "电商服装商品图6维视觉体检报告"))

    if args.json:
        print(json.dumps(_strip_thumbnails_for_json(payload), ensure_ascii=False, indent=2))
    else:
        _print_visual_summary(vis_res)

    if vis_res["status"] == "error":
        return 1
    if args.no_fail:
        return 0
    if vis_res["summary"]["fail_count"] > 0:
        return 2
    if args.strict and vis_res["summary"]["warn_count"] > 0:
        return 2
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    img_targets = list(args.images or [])
    copy_targets = list(args.copy or [])
    if not img_targets and not copy_targets and args.text is None:
        print("Error: audit requires --images and/or --copy / --text", file=sys.stderr)
        return 1

    visual_res: dict[str, Any] | None = None
    copy_res: dict[str, Any] | None = None

    try:
        if img_targets:
            visual_res = run_visual_score(
                targets=img_targets,
                platform=args.platform,
                require_white_bg=args.require_white_bg,
                min_score=args.min_score,
                include_thumbnails=bool(args.html),
                base_dir=_resolve_base_dir(img_targets),
            )
        if copy_targets or args.text is not None:
            copy_res = run_copy_check(
                targets=copy_targets,
                inline_text=args.text,
                custom_rules=args.rules,
                base_dir=_resolve_base_dir(copy_targets) if copy_targets else None,
            )
    except Exception as exc:
        print(f"Error: {redact_sensitive_text(str(exc))}", file=sys.stderr)
        return 1

    statuses = [x["status"] for x in (visual_res, copy_res) if x is not None]
    if "error" in statuses:
        overall = "error"
    elif "fail" in statuses:
        overall = "fail"
    elif "warn" in statuses:
        overall = "warn"
    else:
        overall = "pass"

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    payload: dict[str, Any] = {
        "schema": 1,
        "tool": f"ecom-audit v{__version__}",
        "command": "audit",
        "generated_at": _now_iso(),
        "elapsed_ms": elapsed_ms,
        "overall_status": overall,
        "visual": visual_res,
        "copy": copy_res,
    }

    if args.json_out:
        _write_json(args.json_out, payload)
    if args.html:
        _write_html(
            args.html,
            render_audit_html(payload, title=args.title or "中国电商服装上架前双维合规体检报告"),
        )

    if args.json:
        print(json.dumps(_strip_thumbnails_for_json(payload), ensure_ascii=False, indent=2))
    else:
        print(f"=== ecom-audit 双维合规体检 | overall={overall.upper()} | elapsed={elapsed_ms:.1f}ms ===")
        if visual_res is not None:
            _print_visual_summary(visual_res)
        if copy_res is not None:
            _print_copy_summary(copy_res)
        if args.html:
            print(f"[report] HTML saved -> {args.html}")
        if args.json_out:
            print(f"[report] JSON saved -> {args.json_out}")

    if overall == "error":
        return 1
    if args.no_fail:
        return 0
    if overall == "fail":
        return 2
    if args.strict and overall == "warn":
        return 2
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ecom_audit.py",
        description="中国电商服装上架前双维合规体检引擎（纯图片 6 维客观打分 + 文案广告法/五平台合规词筛查）",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. copy-check
    p_copy = sub.add_parser("copy-check", help="扫描文本/md/txt/json/csv/xlsx/docx 文案广告法与平台合规风险")
    p_copy.add_argument("targets", nargs="*", help="待扫描文案文件或目录")
    p_copy.add_argument("--text", default=None, help="直接扫描一段命令行文本")
    p_copy.add_argument("--rules", default=None, help="自定义扩展规则 JSON 文件路径")
    p_copy.add_argument("--json", action="store_true", help="输出结构化 JSON 到标准输出")
    p_copy.add_argument("--json-out", default=None, help="保存结构化 JSON 报告路径")
    p_copy.add_argument("--html", default=None, help="输出离线深蓝灰 HTML 报告路径")
    p_copy.add_argument("--title", default=None, help="HTML 报告自定义标题")
    p_copy.add_argument("--strict", action="store_true", help="将黄线/警告也视为非零退出码 2")
    p_copy.add_argument("--no-fail", action="store_true", help="检出风险时仍返回退出码 0")
    p_copy.set_defaults(func=cmd_copy_check)

    # 2. visual-score
    p_vis = sub.add_parser("visual-score", help="对商品主图/详情图输出 0~100 综合分与 6 维客观视觉明细")
    p_vis.add_argument("targets", nargs="+", help="待评估图片文件或目录")
    p_vis.add_argument(
        "--platform",
        default="auto",
        choices=["auto", *sorted(PLATFORM_PROFILES.keys())],
        help="平台规格配置（默认 auto 自动按路径识别）",
    )
    p_vis.add_argument("--require-white-bg", action="store_true", help="严格启用纯白底 RGB>=250 达标考核")
    p_vis.add_argument("--min-score", type=float, default=60.0, help="综合分最低及格线（默认 60.0）")
    p_vis.add_argument("--json", action="store_true", help="输出结构化 JSON 到标准输出")
    p_vis.add_argument("--json-out", default=None, help="保存结构化 JSON 报告路径")
    p_vis.add_argument("--html", default=None, help="输出离线深蓝灰 HTML 报告路径")
    p_vis.add_argument("--title", default=None, help="HTML 报告自定义标题")
    p_vis.add_argument("--strict", action="store_true", help="将 warn 图片也视为非零退出码 2")
    p_vis.add_argument("--no-fail", action="store_true", help="存在 fail 图片时仍返回退出码 0")
    p_vis.set_defaults(func=cmd_visual_score)

    # 3. audit
    p_aud = sub.add_parser("audit", help="一键合并商品图 + 文案文件，输出离线《上架前双维合规体检报告》")
    p_aud.add_argument("--images", action="append", default=[], help="商品图文件或目录（可重复传参）")
    p_aud.add_argument("--copy", action="append", default=[], help="文案文件或目录（可重复传参）")
    p_aud.add_argument("--text", default=None, help="附加待检内联文案")
    p_aud.add_argument("--rules", default=None, help="自定义扩展规则 JSON 文件路径")
    p_aud.add_argument(
        "--platform",
        default="auto",
        choices=["auto", *sorted(PLATFORM_PROFILES.keys())],
        help="平台规格配置（默认 auto）",
    )
    p_aud.add_argument("--require-white-bg", action="store_true", help="对全部待检图片严格启用白底纯度考核")
    p_aud.add_argument("--min-score", type=float, default=60.0, help="图片及格分数线（默认 60.0）")
    p_aud.add_argument("--html", default=None, help="输出单页离线深蓝灰 HTML 报告路径")
    p_aud.add_argument("--json", action="store_true", help="输出结构化 JSON 到标准输出")
    p_aud.add_argument("--json-out", default=None, help="保存结构化 JSON 报告路径")
    p_aud.add_argument("--title", default=None, help="HTML 报告自定义标题")
    p_aud.add_argument("--strict", action="store_true", help="将 warn/黄线也视为退出码 2")
    p_aud.add_argument("--no-fail", action="store_true", help="检出风险时仍返回退出码 0")
    p_aud.set_defaults(func=cmd_audit)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
