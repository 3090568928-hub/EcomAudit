"""
Self-Contained Offline Deep Blue-Gray HTML Report Generator for ecom-audit.

Strict visual & security invariants:
- Refined deep blue-gray palette (#0f172a canvas, #162033 cards, #1e293b panels)
- ZERO #000000 / #000 / rgb(0,0,0) / rgba(0,0,0,...) anywhere
- ZERO external URLs / CDNs / http:// / https:// (inline SVG omits xmlns in HTML5)
- ZERO setInterval timers
- Full html.escape XSS protection across every untrusted field
- Global redaction of private absolute paths and email addresses
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import html
from typing import Any

from copy_rules import redact_sensitive_text

DIM_LABELS: list[tuple[str, str]] = [
    ("sharpness", "清晰度 / 锐度"),
    ("exposure", "曝光与死白死黑"),
    ("composition", "主体构图与防裁切"),
    ("white_bg", "白底纯度 / 边框"),
    ("color_naturalness", "色彩自然度与偏色"),
    ("spec_compliance", "平台规格与EXIF"),
]


def _esc(val: Any) -> str:
    return html.escape(redact_sensitive_text(str(val if val is not None else "")), quote=True)


def _score_color(score: float) -> str:
    if score >= 80.0:
        return "#22c55e"
    if score >= 60.0:
        return "#f59e0b"
    return "#ef4444"


def _status_badge(status: str) -> tuple[str, str]:
    s = (status or "").lower()
    if s == "pass":
        return "通过 PASS", "badge-pass"
    if s == "warn":
        return "需复核 WARN", "badge-warn"
    if s == "fail":
        return "拦截 FAIL", "badge-fail"
    return "异常 ERROR", "badge-fail"


def _highlight_snippet(snippet: str, matched: str) -> str:
    """Safely highlight the matched keyword inside an HTML-escaped redacted snippet."""
    clean_snip = redact_sensitive_text(snippet or "")
    clean_match = redact_sensitive_text(matched or "")
    if not clean_match:
        return html.escape(clean_snip, quote=True)
    idx = clean_snip.lower().find(clean_match.lower())
    if idx < 0:
        return html.escape(clean_snip, quote=True)
    before = html.escape(clean_snip[:idx], quote=True)
    hit = html.escape(clean_snip[idx : idx + len(clean_match)], quote=True)
    after = html.escape(clean_snip[idx + len(clean_match) :], quote=True)
    return f'{before}<mark class="hit-mark">{hit}</mark>{after}'


def _render_dim_bar_svg(avg_dims: dict[str, float]) -> str:
    """Pure inline SVG horizontal 6-dimension bar chart (zero external URLs/xmlns)."""
    w = 540
    row_h = 36
    pad_top = 18
    pad_left = 136
    bar_max_w = 320
    h = pad_top + row_h * len(DIM_LABELS) + 18

    lines: list[str] = [
        f'<svg viewBox="0 0 {w} {h}" width="100%" class="chart-svg" role="img" aria-label="6维平均得分柱状图">',
    ]
    # Vertical grid guides at 0, 50, 80, 100
    for tick in (0, 50, 80, 100):
        tx = pad_left + int(bar_max_w * (tick / 100.0))
        lines.append(
            f'<line x1="{tx}" y1="{pad_top - 6}" x2="{tx}" y2="{h - 16}" stroke="#334155" stroke-width="1" stroke-dasharray="3 3"/>'
        )
        lines.append(
            f'<text x="{tx}" y="{h - 2}" fill="#64748b" font-size="10" text-anchor="middle">{tick}</text>'
        )

    for idx, (key, label) in enumerate(DIM_LABELS):
        score = float(avg_dims.get(key, 0.0))
        y = pad_top + idx * row_h
        bw = max(2, int(round(bar_max_w * max(0.0, min(100.0, score)) / 100.0)))
        col = _score_color(score)
        lines.append(
            f'<text x="{pad_left - 10}" y="{y + 15}" fill="#cbd5e1" font-size="12" text-anchor="end">{_esc(label)}</text>'
        )
        lines.append(
            f'<rect x="{pad_left}" y="{y + 3}" width="{bar_max_w}" height="16" rx="4" fill="#1e293b"/>'
        )
        lines.append(
            f'<rect x="{pad_left}" y="{y + 3}" width="{bw}" height="16" rx="4" fill="{col}"/>'
        )
        lines.append(
            f'<text x="{pad_left + bar_max_w + 10}" y="{y + 15}" fill="{col}" font-size="12" font-weight="600">{score:.1f}</text>'
        )

    lines.append("</svg>")
    return "\n".join(lines)


def _render_image_dist_svg(items: list[dict[str, Any]]) -> str:
    """Pure inline SVG per-image total score distribution chart."""
    if not items:
        return '<div class="empty-chart">未传入图片资产</div>'
    shown = items[:12]
    w = 540
    h = 234
    pad_l = 36
    pad_r = 16
    pad_t = 22
    pad_b = 54
    chart_w = w - pad_l - pad_r
    chart_h = h - pad_t - pad_b
    n = len(shown)
    slot = chart_w / max(1, n)
    bar_w = min(46.0, max(16.0, slot * 0.56))

    lines: list[str] = [
        f'<svg viewBox="0 0 {w} {h}" width="100%" class="chart-svg" role="img" aria-label="逐图综合得分分布图">',
    ]
    for tick in (0, 60, 80, 100):
        ty = pad_t + chart_h * (1.0 - tick / 100.0)
        stroke = "#475569" if tick == 60 else "#263449"
        dash = ' stroke-dasharray="4 3"' if tick in (60, 80) else ""
        lines.append(f'<line x1="{pad_l}" y1="{ty:.1f}" x2="{w - pad_r}" y2="{ty:.1f}" stroke="{stroke}" stroke-width="1"{dash}/>')
        lines.append(f'<text x="{pad_l - 6}" y="{ty + 4:.1f}" fill="#64748b" font-size="10" text-anchor="end">{tick}</text>')

    for idx, it in enumerate(shown):
        sc = float(it.get("total_score", 0.0))
        cx = pad_l + slot * idx + slot / 2.0
        bh = max(2.0, chart_h * max(0.0, min(100.0, sc)) / 100.0)
        by = pad_t + chart_h - bh
        col = _score_color(sc)
        short_label = it.get("platform", "") or it.get("filename", "")
        if len(short_label) > 14:
            short_label = short_label[:13] + "…"
        lines.append(
            f'<rect x="{cx - bar_w / 2.0:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" rx="5" fill="{col}"/>'
        )
        lines.append(
            f'<text x="{cx:.1f}" y="{by - 5:.1f}" fill="{col}" font-size="11" font-weight="600" text-anchor="middle">{sc:.1f}</text>'
        )
        lines.append(
            f'<text x="{cx:.1f}" y="{h - 22}" fill="#94a3b8" font-size="10" text-anchor="middle">{_esc(short_label)}</text>'
        )
        grade = it.get("grade", "-")
        lines.append(
            f'<text x="{cx:.1f}" y="{h - 8}" fill="#64748b" font-size="10" text-anchor="middle">Grade {_esc(grade)}</text>'
        )

    lines.append("</svg>")
    return "\n".join(lines)


def _render_visual_cards(visual_data: dict[str, Any]) -> str:
    items = visual_data.get("items", [])
    if not items:
        return '<div class="empty-box">本次体检未包含商品图片。</div>'

    cards: list[str] = []
    for it in items:
        sc = float(it.get("total_score", 0.0))
        col = _score_color(sc)
        btxt, bcls = _status_badge(it.get("status", "pass"))
        thumb = it.get("thumbnail_data_uri", "")
        if thumb and thumb.startswith("data:image/"):
            thumb_html = f'<img src="{html.escape(thumb, quote=True)}" alt="{_esc(it.get("filename", ""))}" class="thumb-img"/>'
        else:
            thumb_html = '<div class="thumb-placeholder">NO PREVIEW</div>'

        scores = it.get("scores", {})
        metrics = it.get("metrics", {})
        spec_m = metrics.get("spec_compliance", {})
        comp_m = metrics.get("composition", {})
        wb_m = metrics.get("white_bg", {})
        exif_m = spec_m.get("exif", {})

        dim_rows: list[str] = []
        for dk, dl in DIM_LABELS:
            dval = float(scores.get(dk, 0.0))
            dcol = _score_color(dval)
            dim_rows.append(
                f'<div class="mini-dim">'
                f'<span class="mini-label">{_esc(dl)}</span>'
                f'<div class="mini-track"><div class="mini-fill" style="width:{max(0, min(100, dval)):.1f}%;background:{dcol};"></div></div>'
                f'<span class="mini-val" style="color:{dcol};">{dval:.1f}</span>'
                f'</div>'
            )

        issues = it.get("issues", [])
        if issues:
            issue_pills = "".join(
                f'<div class="issue-item issue-{_esc(iss.get("level", "medium"))}">'
                f'<span class="issue-tag">{"红线" if iss.get("level") == "high" else "提示"}</span>'
                f'<span>{_esc(iss.get("message", ""))}</span>'
                f'</div>'
                for iss in issues
            )
        else:
            issue_pills = '<div class="issue-item issue-ok"><span class="issue-tag">通过</span><span>6 项视觉与规格指标全部达标，EXIF 隐私零残留。</span></div>'

        exif_label = "EXIF 零残留" if exif_m.get("clean", False) else f'EXIF 残留({exif_m.get("exif_tag_count", 0)}项)'
        wb_label = (
            f'四角纯白 {wb_m.get("corner_white_pct", 0):.0f}%'
            if wb_m.get("strict_white_bg")
            else f'场景图(白底非强制)'
        )

        cards.append(
            f'<article class="img-card">'
            f'  <div class="img-card-top">'
            f'    <div class="thumb-wrap">{thumb_html}</div>'
            f'    <div class="img-meta">'
            f'      <div class="img-head-row">'
            f'        <span class="plat-pill">{_esc(it.get("platform_label", it.get("platform", "")))}</span>'
            f'        <span class="badge {bcls}">{btxt}</span>'
            f'      </div>'
            f'      <h3 class="img-title" title="{_esc(it.get("file", ""))}">{_esc(it.get("filename", ""))}</h3>'
            f'      <div class="img-sub">{_esc(it.get("file", ""))}</div>'
            f'      <div class="score-hero">'
            f'        <span class="score-num" style="color:{col};">{sc:.1f}</span>'
            f'        <span class="score-unit">/ 100 · Grade {_esc(it.get("grade", "-"))}</span>'
            f'        <span class="score-ms">{float(it.get("elapsed_ms", 0)):.1f} ms</span>'
            f'      </div>'
            f'      <div class="meta-chips">'
            f'        <span class="chip">{spec_m.get("width", 0)}×{spec_m.get("height", 0)} {_esc(spec_m.get("format", ""))}</span>'
            f'        <span class="chip">{spec_m.get("size_kb", 0):.1f} / {spec_m.get("max_kb", 0):.0f} KB</span>'
            f'        <span class="chip">主体 {comp_m.get("bbox_area_pct", 0):.1f}%</span>'
            f'        <span class="chip">{_esc(wb_label)}</span>'
            f'        <span class="chip">{_esc(exif_label)}</span>'
            f'      </div>'
            f'    </div>'
            f'  </div>'
            f'  <div class="mini-dims">{"".join(dim_rows)}</div>'
            f'  <div class="issue-list">{issue_pills}</div>'
            f'</article>'
        )

    return f'<div class="img-grid">{"".join(cards)}</div>'


def _render_copy_table(copy_data: dict[str, Any]) -> str:
    findings = copy_data.get("findings", [])
    exemptions = copy_data.get("exemptions", [])
    errors = copy_data.get("errors", [])

    parts: list[str] = []
    if errors:
        err_rows = "".join(
            f'<div class="issue-item issue-high"><span class="issue-tag">安全/解析拦截</span>'
            f'<span>{_esc(e.get("source", ""))}: {_esc(e.get("message", ""))}</span></div>'
            for e in errors
        )
        parts.append(f'<div class="error-banner">{err_rows}</div>')

    if not findings:
        parts.append('<div class="empty-box ok-box">未检出广告法红线或平台黄线违禁表述，文案合规通过。</div>')
    else:
        rows: list[str] = []
        for idx, f in enumerate(findings, start=1):
            lvl = f.get("level", "medium")
            lvl_cn = "红线 HIGH" if lvl == "high" else "黄线 MEDIUM"
            lvl_cls = "badge-fail" if lvl == "high" else "badge-warn"
            snip_html = _highlight_snippet(f.get("snippet", ""), f.get("matched_text", ""))
            rows.append(
                f'<tr class="finding-row" data-level="{_esc(lvl)}">'
                f'  <td class="col-idx">{idx}</td>'
                f'  <td><span class="badge {lvl_cls}">{lvl_cn}</span><div class="rule-id">{_esc(f.get("rule_id", ""))}</div></td>'
                f'  <td><div class="loc-file">{_esc(f.get("source", ""))}</div><div class="loc-pos">{_esc(f.get("location", ""))}</div></td>'
                f'  <td><div class="hit-word">{_esc(f.get("matched_text", ""))}</div><div class="snippet">{snip_html}</div></td>'
                f'  <td><div class="cat-name">{_esc(f.get("category", ""))}</div><div class="reason-txt">{_esc(f.get("reason", ""))}</div></td>'
                f'  <td><div class="suggest-box">{_esc(f.get("suggestion", ""))}</div></td>'
                f'</tr>'
            )

        parts.append(
            '<div class="filter-bar">'
            '  <button type="button" class="filter-btn active" data-filter="all">全部命中</button>'
            '  <button type="button" class="filter-btn" data-filter="high">仅看红线 (广告法违禁)</button>'
            '  <button type="button" class="filter-btn" data-filter="medium">仅看黄线 (需资质佐证)</button>'
            '</div>'
            '<div class="table-wrap">'
            '<table class="audit-table">'
            '  <thead><tr>'
            '    <th>#</th><th>风险等级</th><th>文件与定位</th><th>命中原文与上下文</th><th>风险说明</th><th>合规安全改写建议</th>'
            '  </tr></thead>'
            f'  <tbody>{"".join(rows)}</tbody>'
            '</table></div>'
        )

    if exemptions:
        ex_chips = "".join(
            f'<span class="exempt-chip" title="{_esc(ex.get("source", ""))} {_esc(ex.get("location", ""))}">'
            f'豁免「{_esc(ex.get("exempt_context", ""))}」</span>'
            for ex in exemptions[:20]
        )
        parts.append(
            f'<div class="exempt-panel">'
            f'  <div class="exempt-title">白名单正当上下文豁免（零误报）：共 {len(exemptions)} 处</div>'
            f'  <div class="exempt-chips">{ex_chips}</div>'
            f'</div>'
        )

    return "\n".join(parts)


def render_audit_html(report: dict[str, Any], *, title: str = "中国电商服装上架前双维合规体检报告") -> str:
    """Render a complete, self-contained, offline deep blue-gray HTML compliance report."""
    visual = report.get("visual") or {}
    copy_res = report.get("copy") or {}

    v_sum = visual.get("summary") or {}
    c_sum = copy_res.get("summary") or {}

    overall_status = report.get("overall_status", "pass")
    st_text, st_cls = _status_badge(overall_status)
    generated_at = report.get("generated_at", "")
    elapsed_ms = float(report.get("elapsed_ms", 0.0))

    avg_visual = float(v_sum.get("avg_total_score", 0.0))
    total_imgs = int(v_sum.get("total_images", 0))
    img_fail = int(v_sum.get("fail_count", 0))
    copy_high = int(c_sum.get("high_count", 0))
    copy_med = int(c_sum.get("medium_count", 0))
    copy_exempt = int(c_sum.get("whitelisted_exemptions", 0))

    dim_svg = _render_dim_bar_svg(v_sum.get("avg_dimensions") or {}) if total_imgs > 0 else '<div class="empty-chart">未传入图片资产</div>'
    dist_svg = _render_image_dist_svg(visual.get("items") or [])
    visual_cards_html = _render_visual_cards(visual) if visual else '<div class="empty-box">未启用图片视觉体检模块。</div>'
    copy_table_html = _render_copy_table(copy_res) if copy_res else '<div class="empty-box">未启用文案合规体检模块。</div>'

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(title)}</title>
<style>
  :root {{
    --bg: #0f172a;
    --surface: #162033;
    --panel: #1e293b;
    --panel-2: #243247;
    --border: #2e3f58;
    --text: #e2e8f0;
    --muted: #94a3b8;
    --dim: #64748b;
    --accent: #38bdf8;
    --pass: #22c55e;
    --warn: #f59e0b;
    --fail: #ef4444;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: "Segoe UI", "Microsoft YaHei", "PingFang SC", system-ui, -apple-system, sans-serif;
    line-height: 1.55;
    -webkit-font-smoothing: antialiased;
  }}
  .container {{
    max-width: 1320px;
    margin: 0 auto;
    padding: 28px 22px 56px;
  }}
  .header {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 16px;
    background: linear-gradient(135deg, #162033 0%, #1b2a44 100%);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 22px 26px;
    box-shadow: 0 12px 30px rgba(15, 23, 42, 0.45);
  }}
  .header h1 {{
    margin: 0 0 6px;
    font-size: 22px;
    font-weight: 700;
    letter-spacing: 0.3px;
    color: #f8fafc;
  }}
  .header-meta {{
    font-size: 13px;
    color: var(--muted);
    display: flex;
    flex-wrap: wrap;
    gap: 14px;
  }}
  .badge {{
    display: inline-flex;
    align-items: center;
    padding: 4px 11px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.4px;
    white-space: nowrap;
  }}
  .badge-pass {{ background: rgba(34, 197, 94, 0.16); color: #4ade80; border: 1px solid rgba(34, 197, 94, 0.35); }}
  .badge-warn {{ background: rgba(245, 158, 11, 0.16); color: #fbbf24; border: 1px solid rgba(245, 158, 11, 0.35); }}
  .badge-fail {{ background: rgba(239, 68, 68, 0.16); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.38); }}
  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
    gap: 14px;
    margin: 20px 0 24px;
  }}
  .kpi-card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 16px 18px;
  }}
  .kpi-label {{ font-size: 12px; color: var(--muted); margin-bottom: 6px; }}
  .kpi-value {{ font-size: 28px; font-weight: 700; color: #f8fafc; line-height: 1.2; }}
  .kpi-sub {{ font-size: 12px; color: var(--dim); margin-top: 6px; }}
  .charts-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(420px, 1fr));
    gap: 16px;
    margin-bottom: 26px;
  }}
  .panel {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 18px 20px;
  }}
  .panel-title {{
    margin: 0 0 14px;
    font-size: 15px;
    font-weight: 600;
    color: #f1f5f9;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }}
  .section-title {{
    margin: 28px 0 14px;
    font-size: 17px;
    font-weight: 700;
    color: #f8fafc;
    display: flex;
    align-items: center;
    gap: 10px;
  }}
  .section-title::before {{
    content: "";
    width: 4px;
    height: 18px;
    border-radius: 2px;
    background: var(--accent);
    display: inline-block;
  }}
  .chart-svg {{ display: block; width: 100%; height: auto; }}
  .empty-chart, .empty-box {{
    padding: 24px;
    text-align: center;
    color: var(--muted);
    background: var(--panel);
    border-radius: 10px;
    border: 1px dashed var(--border);
    font-size: 13px;
  }}
  .ok-box {{ color: #4ade80; border-color: rgba(34, 197, 94, 0.35); background: rgba(34, 197, 94, 0.08); }}
  .img-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(460px, 1fr));
    gap: 16px;
  }}
  .img-card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 16px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }}
  .img-card-top {{ display: flex; gap: 16px; align-items: flex-start; }}
  .thumb-wrap {{
    width: 124px;
    height: 124px;
    flex-shrink: 0;
    border-radius: 10px;
    overflow: hidden;
    background: var(--panel);
    border: 1px solid var(--border);
    display: flex;
    align-items: center;
    justify-content: center;
  }}
  .thumb-img {{ max-width: 100%; max-height: 100%; object-fit: contain; display: block; }}
  .thumb-placeholder {{ font-size: 11px; color: var(--dim); }}
  .img-meta {{ flex: 1; min-width: 0; }}
  .img-head-row {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 6px; }}
  .plat-pill {{
    font-size: 11px;
    font-weight: 600;
    color: #7dd3fc;
    background: rgba(56, 189, 248, 0.14);
    border: 1px solid rgba(56, 189, 248, 0.28);
    border-radius: 6px;
    padding: 2px 8px;
  }}
  .img-title {{
    margin: 0;
    font-size: 14px;
    color: #f8fafc;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  .img-sub {{ font-size: 11px; color: var(--dim); margin-bottom: 6px; word-break: break-all; }}
  .score-hero {{ display: flex; align-items: baseline; gap: 8px; margin-bottom: 8px; }}
  .score-num {{ font-size: 26px; font-weight: 800; line-height: 1; }}
  .score-unit {{ font-size: 12px; color: var(--muted); }}
  .score-ms {{ font-size: 11px; color: var(--dim); margin-left: auto; }}
  .meta-chips {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .chip {{
    font-size: 11px;
    color: #cbd5e1;
    background: var(--panel);
    border: 1px solid var(--border);
    padding: 2px 7px;
    border-radius: 6px;
  }}
  .mini-dims {{
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 8px 14px;
    background: var(--panel);
    border-radius: 10px;
    padding: 10px 12px;
  }}
  .mini-dim {{ display: grid; grid-template-columns: 108px 1fr 34px; align-items: center; gap: 8px; font-size: 11px; }}
  .mini-label {{ color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .mini-track {{ height: 6px; border-radius: 99px; background: #0f172a; overflow: hidden; }}
  .mini-fill {{ height: 100%; border-radius: 99px; }}
  .mini-val {{ text-align: right; font-weight: 600; }}
  .issue-list {{ display: flex; flex-direction: column; gap: 6px; }}
  .issue-item {{
    display: flex;
    align-items: flex-start;
    gap: 8px;
    font-size: 12px;
    padding: 7px 10px;
    border-radius: 8px;
  }}
  .issue-high {{ background: rgba(239, 68, 68, 0.12); color: #fecaca; border: 1px solid rgba(239, 68, 68, 0.30); }}
  .issue-medium {{ background: rgba(245, 158, 11, 0.12); color: #fde68a; border: 1px solid rgba(245, 158, 11, 0.28); }}
  .issue-ok {{ background: rgba(34, 197, 94, 0.10); color: #bbf7d0; border: 1px solid rgba(34, 197, 94, 0.26); }}
  .issue-tag {{
    font-size: 11px;
    font-weight: 700;
    padding: 1px 6px;
    border-radius: 4px;
    background: rgba(15, 23, 42, 0.45);
    flex-shrink: 0;
  }}
  .filter-bar {{ display: flex; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; }}
  .filter-btn {{
    background: var(--panel);
    color: var(--muted);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 6px 14px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }}
  .filter-btn.active {{
    background: rgba(56, 189, 248, 0.18);
    color: #7dd3fc;
    border-color: rgba(56, 189, 248, 0.45);
  }}
  .table-wrap {{
    overflow-x: auto;
    border: 1px solid var(--border);
    border-radius: 12px;
    background: var(--surface);
  }}
  .audit-table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  .audit-table th {{
    text-align: left;
    padding: 11px 12px;
    background: var(--panel);
    color: #cbd5e1;
    font-weight: 600;
    border-bottom: 1px solid var(--border);
    white-space: nowrap;
  }}
  .audit-table td {{
    padding: 12px;
    border-bottom: 1px solid #223047;
    vertical-align: top;
  }}
  .audit-table tr:last-child td {{ border-bottom: none; }}
  .col-idx {{ color: var(--dim); font-variant-numeric: tabular-nums; width: 36px; }}
  .rule-id {{ font-size: 11px; color: var(--dim); margin-top: 4px; font-family: Consolas, monospace; }}
  .loc-file {{ font-weight: 600; color: #e2e8f0; word-break: break-all; }}
  .loc-pos {{ font-size: 11px; color: #7dd3fc; font-family: Consolas, monospace; margin-top: 2px; }}
  .hit-word {{ font-weight: 700; color: #fda4af; margin-bottom: 4px; }}
  .snippet {{ font-size: 12px; color: var(--muted); line-height: 1.5; word-break: break-word; }}
  .hit-mark {{
    background: rgba(239, 68, 68, 0.28);
    color: #fee2e2;
    padding: 1px 4px;
    border-radius: 4px;
    font-weight: 700;
  }}
  .cat-name {{ font-weight: 600; color: #f1f5f9; margin-bottom: 4px; }}
  .reason-txt {{ font-size: 12px; color: var(--muted); }}
  .suggest-box {{
    background: rgba(34, 197, 94, 0.09);
    border: 1px solid rgba(34, 197, 94, 0.24);
    color: #bbf7d0;
    border-radius: 8px;
    padding: 8px 10px;
    font-size: 12px;
  }}
  .exempt-panel {{
    margin-top: 14px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 14px 16px;
  }}
  .exempt-title {{ font-size: 13px; font-weight: 600; color: #4ade80; margin-bottom: 8px; }}
  .exempt-chips {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .exempt-chip {{
    font-size: 12px;
    color: #cbd5e1;
    background: var(--panel);
    border: 1px solid var(--border);
    padding: 3px 9px;
    border-radius: 999px;
  }}
  .error-banner {{ margin-bottom: 12px; display: flex; flex-direction: column; gap: 6px; }}
  .footer {{
    margin-top: 32px;
    padding-top: 16px;
    border-top: 1px solid var(--border);
    font-size: 12px;
    color: var(--dim);
    display: flex;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 10px;
  }}
  .hidden {{ display: none; }}
  @media (max-width: 720px) {{
    .charts-grid, .img-grid {{ grid-template-columns: 1fr; }}
    .mini-dims {{ grid-template-columns: 1fr; }}
    .img-card-top {{ flex-direction: column; }}
  }}
</style>
</head>
<body>
<div class="container">
  <header class="header">
    <div>
      <h1>{_esc(title)}</h1>
      <div class="header-meta">
        <span>生成时间：{_esc(generated_at)}</span>
        <span>总耗时：{elapsed_ms:.1f} ms</span>
        <span>纯本地离线引擎 · 零外链 · 隐私已脱敏</span>
      </div>
    </div>
    <span class="badge {st_cls}" style="font-size:13px;padding:6px 15px;">综合判定：{st_text}</span>
  </header>

  <section class="kpi-grid">
    <div class="kpi-card">
      <div class="kpi-label">商品图 6 维均分</div>
      <div class="kpi-value" style="color:{_score_color(avg_visual) if total_imgs else '#94a3b8'};">{f"{avg_visual:.1f}" if total_imgs else "N/A"}</div>
      <div class="kpi-sub">共检 {total_imgs} 张 · 拦截 {img_fail} 张</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">文案广告法红线 (High)</div>
      <div class="kpi-value" style="color:{"#ef4444" if copy_high > 0 else "#22c55e"};">{copy_high}</div>
      <div class="kpi-sub">违禁绝对化 / 虚假承诺 / 医疗暗示</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">文案资质黄线 (Medium)</div>
      <div class="kpi-value" style="color:{"#f59e0b" if copy_med > 0 else "#22c55e"};">{copy_med}</div>
      <div class="kpi-sub">成分 / 产地 / 国标 / 专利 / 价格需核验</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">白名单正当豁免 (零误报)</div>
      <div class="kpi-value" style="color:#38bdf8;">{copy_exempt}</div>
      <div class="kpi-sub">洗标温度 / 包装层级等自动放行</div>
    </div>
  </section>

  <section class="charts-grid">
    <div class="panel">
      <h2 class="panel-title"><span>6 维客观视觉均分柱状图</span><span style="font-size:12px;color:#64748b;">0 ~ 100 分</span></h2>
      {dim_svg}
    </div>
    <div class="panel">
      <h2 class="panel-title"><span>各平台成片综合得分分布</span><span style="font-size:12px;color:#64748b;">60 分及格线 / 80 分优良线</span></h2>
      {dist_svg}
    </div>
  </section>

  <h2 class="section-title">一、商品主图与详情图 6 维视觉体检明细</h2>
  {visual_cards_html}

  <h2 class="section-title">二、电商文案广告法与五平台红黄灯改写对照表</h2>
  {copy_table_html}

  <footer class="footer">
    <span>ecom-audit · 中国电商服装上架前双维合规体检引擎（纯图片 + 文案）</span>
    <span>离线报告 · 所有私人路径与邮箱已自动脱敏</span>
  </footer>
</div>
<script>
(function() {{
  var btns = document.querySelectorAll(".filter-btn");
  var rows = document.querySelectorAll(".finding-row");
  for (var i = 0; i < btns.length; i++) {{
    btns[i].addEventListener("click", function(ev) {{
      var target = ev.currentTarget;
      var mode = target.getAttribute("data-filter");
      for (var j = 0; j < btns.length; j++) {{
        btns[j].classList.remove("active");
      }}
      target.classList.add("active");
      for (var k = 0; k < rows.length; k++) {{
        var lvl = rows[k].getAttribute("data-level");
        if (mode === "all" || lvl === mode) {{
          rows[k].classList.remove("hidden");
        }} else {{
          rows[k].classList.add("hidden");
        }}
      }}
    }});
  }}
}})();
</script>
</body>
</html>
"""
