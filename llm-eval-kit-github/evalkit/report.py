# -*- coding: utf-8 -*-
"""生成可离线打开、可打印的 HTML 报告（单文件，无外链、无 CDN）。"""
from __future__ import annotations

import html as H
import json
import re

SEV = {"pass": ("通过", "#0f7b57", "#e7f6ef"),
       "warn": ("提示", "#a86a00", "#fdf3df"),
       "fail": ("硬伤", "#b3261e", "#fdeceb"),
       "info": ("说明", "#4a5568", "#eef1f5")}
KIND = {"norm": ("规范", "#2f5d8a"), "fact": ("事实", "#0f7b57"), "infer": ("推论", "#7a5aa8"),
        "claim": ("结论", "#b3261e"), "defense": ("抗辩", "#a86a00"), "note": ("叙述", "#6b7280")}


def e(s) -> str:
    return H.escape(str(s if s is not None else ""))


def _ring(score: float, size: int = 104) -> str:
    r = size / 2 - 8
    c = 2 * 3.14159 * r
    off = c * (1 - score / 100)
    col = "#0f7b57" if score >= 85 else "#a86a00" if score >= 70 else "#b3261e"
    return f"""<svg class="ring" width="{size}" height="{size}" viewBox="0 0 {size} {size}">
<circle cx="{size/2}" cy="{size/2}" r="{r}" fill="none" stroke="#e8ebf0" stroke-width="9"/>
<circle cx="{size/2}" cy="{size/2}" r="{r}" fill="none" stroke="{col}" stroke-width="9"
 stroke-linecap="round" stroke-dasharray="{c:.1f}" stroke-dashoffset="{off:.1f}"
 transform="rotate(-90 {size/2} {size/2})"/>
<text x="50%" y="47%" text-anchor="middle" font-size="25" font-weight="700" fill="{col}">{score:.0f}</text>
<text x="50%" y="66%" text-anchor="middle" font-size="11" fill="#6b7280">/100</text></svg>"""


def _layout(graph: dict, width: int = 1020):
    nodes = graph["nodes"]
    if not nodes:
        return [], [], 0
    idx = {n["id"]: n for n in nodes}
    layer = {n["id"]: 0 for n in nodes}
    for _ in range(60):  # 最长路径分层（图小，迭代足够）
        changed = False
        for ed in graph["edges"]:
            if ed["to"] in layer and ed["from"] in layer:
                if layer[ed["to"]] < layer[ed["from"]] + 1:
                    layer[ed["to"]] = layer[ed["from"]] + 1
                    changed = True
        if not changed:
            break
    maxl = max(layer.values()) if layer else 0
    cols: dict[int, list] = {}
    for n in nodes:
        cols.setdefault(layer[n["id"]], []).append(n)
    pos = {}
    colw = max(210, min(320, (width - 60) // (maxl + 1)))
    H = 0
    for l, ns in cols.items():
        for i, n in enumerate(ns):
            pos[n["id"]] = (30 + l * colw, 24 + i * 74)
        H = max(H, 24 + len(ns) * 74)
    return pos, nodes, max(H + 20, 160)


def _svg(graph: dict) -> str:
    pos, nodes, hgt = _layout(graph)
    if not nodes:
        return '<p class="muted">未提取到论证节点。</p>'
    parts = [f'<svg class="graph" viewBox="0 0 1020 {hgt}" preserveAspectRatio="xMidYMin meet">',
             '<defs><marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" '
             'markerHeight="6" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#9aa4b2"/></marker></defs>']
    for ed in graph["edges"]:
        if ed["from"] not in pos or ed["to"] not in pos:
            continue
        x1, y1 = pos[ed["from"]]
        x2, y2 = pos[ed["to"]]
        x1 += 168
        y1 += 20
        y2 += 20
        mx = (x1 + x2) / 2
        style = 'stroke="#9aa4b2"' if ed.get("rel") != "attacks" else 'stroke="#b3261e" stroke-dasharray="4 3"'
        parts.append(f'<path d="M{x1},{y1} C{mx},{y1} {mx},{y2} {x2},{y2}" fill="none" {style} '
                     f'stroke-width="1.3" marker-end="url(#ar)"/>')
    for n in nodes:
        x, y = pos[n["id"]]
        name, col = KIND.get(n["kind"], ("叙述", "#6b7280"))
        label = n["label"]
        line1, line2 = (label[:17], label[17:34] + "…") if len(label) > 17 else (label, "")
        parts.append(
            f'<g><title>{e(n["text"][:300])}</title>'
            f'<rect x="{x}" y="{y}" width="168" height="42" rx="7" fill="#fff" stroke="{col}" stroke-width="1.3"/>'
            f'<rect x="{x}" y="{y}" width="4" height="42" rx="2" fill="{col}"/>'
            f'<text x="{x+11}" y="{y+15}" font-size="9.5" fill="{col}" font-weight="700">{name}</text>'
            f'<text x="{x+11}" y="{y+28}" font-size="10.5" fill="#1f2733">{e(line1)}</text>'
            f'<text x="{x+11}" y="{y+39}" font-size="10.5" fill="#1f2733">{e(line2)}</text></g>')
    parts.append("</svg>")
    return "".join(parts)


def _items_table(items: list[dict]) -> str:
    if not items:
        return '<p class="muted">无条目。</p>'
    rows = []
    for it in items:
        tag, col, bg = SEV.get(it["severity"], SEV["info"])
        ev = it.get("evidence") or {}
        ev_html = ""
        if ev.get("source_path"):
            ev_html += f'<div class="ev">源文件：<code>{e(ev["source_path"])}</code></div>'
        if ev.get("article_text"):
            ev_html += f'<div class="ev quote">原文：{e(ev["article_text"][:300])}</div>'
        if ev.get("quote"):
            ev_html += f'<div class="ev">引文：{e(ev["quote"][:300])}</div>'
        if ev.get("md5_quote"):
            same = ev.get("md5_loose_match")
            ev_html += (f'<div class="ev mono">MD5 引文 <b>{e(ev["md5_quote"])}</b><br>'
                        f'MD5 原文 <b>{e(ev["md5_statute"])}</b> '
                        f'<span class="{"ok" if same else "bad"}">{"一致" if same else "不一致"}</span>'
                        f'　相似度 {ev.get("similarity", 0):.3f}</div>')
        for d in (ev.get("diff") or [])[:4]:
            ev_html += (f'<div class="ev mono diff">改：<span class="bad">{e(d["quoted_delta"] or "∅")}</span>'
                        f' → 原：<span class="ok">{e(d["source_delta"] or "∅")}</span></div>')
        if ev.get("path") and not ev.get("source_path"):
            ev_html += f'<div class="ev">命中：<code>{e(ev["path"])} · {e(ev.get("locator",""))}</code></div>'
        sug = f'<div class="sug">改法：{e(it["suggestion"])}</div>' if it.get("suggestion") else ""
        loc = f'<div class="muted">位置 {e(it["locator"])}</div>' if it.get("locator") else ""
        rows.append(
            f'<tr><td><span class="pill" style="color:{col};background:{bg}">{tag}</span></td>'
            f'<td class="t">{e(it["title"])}{loc}'
            f'<div class="detail">{e(it.get("detail",""))}</div>{ev_html}{sug}</td></tr>')
    return ('<table class="items"><thead><tr><th style="width:64px">判定</th><th>问题与证据</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>')


def render_html(p: dict) -> str:
    total = p["total"]
    gcol = "#0f7b57" if total["score"] >= 85 else "#a86a00" if total["score"] >= 70 else "#b3261e"
    cards = []
    for r in p["results"]:
        s = r["summary"]
        bar_col = "#0f7b57" if s["score"] >= 85 else "#a86a00" if s["score"] >= 70 else "#b3261e"
        cards.append(f"""
<section class="card" id="{e(r['check'])}">
  <div class="chead">
    <div><h3>{e(r['label'])}</h3>
      <p class="muted">权重 {r['weight']}%　·　通过 {s['pass']}　提示 {s['warn']}　硬伤 {s['fail']}　说明 {s['info']}</p></div>
    <div class="cscore" style="color:{bar_col}">{s['score']:.0f}<small>{s['grade']}</small></div>
  </div>
  <div class="bar"><i style="width:{s['score']}%;background:{bar_col}"></i></div>
  {_items_table(r['items'])}
</section>""")

    cite_rows = []
    MAX_ROWS = 150          # 上千条引用时表格会撑到上百 KB，明细看 JSON 更合适
    for c in p["citations"][:MAX_ROWS]:
        cite_rows.append(
            f'<tr><td>{e(c["locator"])}</td><td>{e(c.get("doc_title") or c.get("doc_name") or "未识别")}</td>'
            f'<td>{e("、".join(str(n) for n in c["articles"]))}</td>'
            f'<td class="t">{e(c["quote"][:90] or "—")}</td></tr>')
    more_cites = len(p["citations"]) - len(cite_rows)

    issues = p["graph"].get("issues", [])
    issue_html = "".join(
        f'<li><b>{e(i["type"])}</b>（{i.get("count", 0)}）：{e(i.get("detail", ""))}</li>' for i in issues)
    els = p["elements"]
    stat = p["stats"]
    mat = p["materials"]
    llm = p.get("llm", {})
    llm_txt = "未启用（纯本地规则）" if not llm.get("used") else \
        f"已启用 DeepSeek，累计 {llm.get('spent', 0)} tokens（预算见 token_usage.json）"

    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>评测报告 · {e(p['title'])}</title>
<style>
:root{{--ink:#1f2733;--sub:#6b7280;--line:#e5e8ee;--bg:#f6f7f9;--card:#fff;--brand:#23405c;}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.75 -apple-system,"Segoe UI","Microsoft YaHei",system-ui,sans-serif}}
.wrap{{max-width:1120px;margin:0 auto;padding:28px 22px 80px}}
header.top{{background:linear-gradient(135deg,#1d3550,#2f5d8a);color:#fff;border-radius:14px;padding:26px 28px;
 display:flex;gap:26px;align-items:center;flex-wrap:wrap}}
header.top h1{{margin:0 0 6px;font-size:21px;font-weight:650;letter-spacing:.3px}}
header.top .meta{{font-size:12.5px;opacity:.85;line-height:1.9}}
header.top .meta code{{background:rgba(255,255,255,.14);padding:1px 6px;border-radius:4px}}
.verdict{{background:#fff;border-left:4px solid {gcol};border-radius:10px;padding:16px 20px;margin:18px 0;
 box-shadow:0 1px 2px rgba(16,24,40,.05)}}
.verdict b{{color:{gcol}}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:10px;margin:16px 0 6px}}
.kpi{{background:#fff;border:1px solid var(--line);border-radius:10px;padding:12px 14px}}
.kpi .n{{font-size:21px;font-weight:700;letter-spacing:.5px}}
.kpi .l{{font-size:12px;color:var(--sub)}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px;margin:16px 0;
 box-shadow:0 1px 2px rgba(16,24,40,.04)}}
.chead{{display:flex;justify-content:space-between;align-items:flex-start;gap:16px}}
.chead h3{{margin:0 0 2px;font-size:16.5px}}
.cscore{{font-size:28px;font-weight:750;line-height:1}}
.cscore small{{display:block;font-size:11px;color:var(--sub);font-weight:400;text-align:right}}
.bar{{height:6px;background:#eceff4;border-radius:99px;overflow:hidden;margin:12px 0 4px}}
.bar i{{display:block;height:100%;border-radius:99px}}
table.items{{width:100%;border-collapse:collapse;margin-top:10px;font-size:13.5px}}
table.items td{{border-top:1px solid var(--line);padding:11px 8px;vertical-align:top}}
table.items td:first-child{{padding-right:0}}
table.items .t{{width:auto}}
.pill{{display:inline-block;font-size:11.5px;font-weight:600;padding:2px 8px;border-radius:99px;white-space:nowrap}}
.detail{{color:#374151;margin-top:2px}}
.ev{{font-size:12.5px;color:var(--sub);margin-top:5px;line-height:1.65}}
.ev.quote{{color:#2d3748;background:#f8f9fb;border-left:2px solid #d7dce5;padding:5px 9px;border-radius:0 5px 5px 0}}
.mono{{font-family:ui-monospace,"Cascadia Mono",Consolas,monospace;font-size:11.5px;word-break:break-all}}
.diff .bad{{color:#b3261e;background:#fdeceb;padding:0 3px;border-radius:3px}}
.diff .ok{{color:#0f7b57;background:#e7f6ef;padding:0 3px;border-radius:3px}}
.ok{{color:#0f7b57;font-weight:600}} .bad{{color:#b3261e;font-weight:600}}
.sug{{margin-top:6px;font-size:12.5px;color:#23405c;background:#eef3f9;padding:5px 9px;border-radius:5px}}
.muted{{color:var(--sub);font-size:12.5px;margin:2px 0}}
svg.graph{{width:100%;height:auto;background:#fbfcfd;border:1px solid var(--line);border-radius:10px;margin-top:8px}}
.legend{{display:flex;gap:14px;flex-wrap:wrap;font-size:12px;color:var(--sub);margin-top:8px}}
.legend i{{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:4px}}
table.cites{{width:100%;border-collapse:collapse;font-size:12.8px;margin-top:8px}}
table.cites th{{text-align:left;font-weight:600;color:var(--sub);border-bottom:1px solid var(--line);padding:7px 8px}}
table.cites td{{border-bottom:1px solid #f0f2f6;padding:7px 8px;vertical-align:top}}
footer{{margin-top:26px;color:var(--sub);font-size:12px;text-align:center;line-height:1.9}}
h2.sec{{font-size:15px;margin:26px 0 4px;color:var(--brand);letter-spacing:.4px}}
ul.iss{{margin:8px 0 0 18px;padding:0;font-size:13.5px}}
ul.iss li{{margin:4px 0}}
@media print{{body{{background:#fff}} .card{{box-shadow:none;break-inside:avoid}} header.top{{-webkit-print-color-adjust:exact}}}}
</style></head><body><div class="wrap">

<header class="top">
  <div>{_ring(total['score'])}</div>
  <div style="flex:1;min-width:260px">
    <h1>{e(p['title'])}</h1>
    <div class="meta">
      资料基准日 {e(p['baseline'])}{("　·　事实发生日 " + e(p['fact_date'])) if p.get('fact_date') else ""}<br>
      候选文件 <code>{e(p['candidate'])}</code><br>
      材料 {mat.get('files',0)} 个文件 / {mat.get('blocks',0)} 段落　·　
      法条引用 {stat['statute_cites']} 处　·　文件引用 {stat['doc_cites']} 处<br>
      生成于 {e(p['generated_at'])}　·　耗时 {p['elapsed']}s　·　{e(llm_txt)}
    </div>
  </div>
</header>

<div class="verdict"><b>结论</b>　{e(p['verdict'])}</div>

<div class="grid">
  <div class="kpi"><div class="n">{stat['statute_cites']}</div><div class="l">法条引用</div></div>
  <div class="kpi"><div class="n">{sum(r['summary']['fail'] for r in p['results'])}</div><div class="l">硬伤总数</div></div>
  <div class="kpi"><div class="n">{sum(r['summary']['warn'] for r in p['results'])}</div><div class="l">待复核</div></div>
  <div class="kpi"><div class="n">{stat['chars']}</div><div class="l">候选文本字数</div></div>
  <div class="kpi"><div class="n">{total['grade']}</div><div class="l">综合等级</div></div>
</div>

{''.join(cards)}

<section class="card" id="logic">
  <div class="chead"><div><h3>论证结构图</h3>
    <p class="muted">{'绿=事实　蓝=规范　红=结论　橙=抗辩；箭头表示"支撑"。鼠标悬停节点看原文。'
                    if p.get('graph', {}).get('nodes') else
                    '本文件被识别为法规原文，按条逐条比对文字，不做论证结构分析（法规条文不是论证，画图无意义）。'}</p></div></div>
  {_svg(p['graph']) if p.get('graph', {}).get('nodes') else ''}
  {('<div class="legend">' + ''.join(f'<span><i style="background:{c}"></i>{n}</span>' for n, c in KIND.values()) + '</div>') if p.get('graph', {}).get('nodes') else ''}
  <h2 class="sec">结构诊断</h2>
  <ul class="iss">{issue_html or "<li>未见结构性问题。</li>"}</ul>
  {('<h2 class="sec">要件清单</h2><p class="muted">' + e('、'.join(els)) + '</p>') if els else ''}
</section>

<section class="card" id="cites">
  <div class="chead"><div><h3>引用清单</h3><p class="muted">逐处列出，便于对照原文复核。</p></div></div>
  <table class="cites"><thead><tr><th style="width:110px">位置</th><th style="width:260px">法规</th>
  <th style="width:110px">条号</th><th>引文</th></tr></thead>
  <tbody>{''.join(cite_rows) or '<tr><td colspan=4 class="muted">未识别到法条引用。</td></tr>'}</tbody></table>
  {f'<p class="muted">另有 {more_cites} 处未在报告内逐条列出，完整清单见同名 JSON。</p>' if more_cites > 0 else ''}
</section>

<footer>
  本报告由 llm-eval-kit 本地生成，全部核验在本机完成，未上传任何材料。<br>
  核验只针对"可机械验证"的部分（引文是否真实、是否失效、指纹是否一致、结构是否有缺口）；
  论证是否成立、策略是否得当，仍需人判断。
</footer>
</div></body></html>"""
