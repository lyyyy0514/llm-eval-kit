# -*- coding: utf-8 -*-
"""评测流水线：候选文书 → 四项核验 → 评分 → 报告。

被 CLI 与网页控制台共用，所以这里只做纯粹的计算，不打印、不交互。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time

from . import checks, corpus as corpus_mod, norm
from .citations import extract_citations, extract_paragraphs
from .extract import extract

from . import settings

OUT = settings.OUT


INDEX_VERSION = "v2"  # 抽取器口径变化时修改，强制重建材料索引


def _run_id(materials_dirs: list[str]) -> str:
    h = hashlib.md5(("|".join(sorted(os.path.abspath(d) for d in materials_dirs)
                          ) + INDEX_VERSION).encode()).hexdigest()
    return "m_" + h[:10]


def ensure_materials(cp: corpus_mod.Corpus, dirs: list[str], baseline: str = "") -> tuple[str, dict]:
    rid = _run_id(dirs)
    row = cp.con.execute("SELECT run_id FROM runs WHERE run_id=?", (rid,)).fetchone()
    n = cp.con.execute("SELECT COUNT(*) FROM materials WHERE run_id=?", (rid,)).fetchone()[0]
    if row and n > 0:
        files = cp.con.execute("SELECT COUNT(DISTINCT path) FROM materials WHERE run_id=?", (rid,)).fetchone()[0]
        return rid, {"files": files, "blocks": n, "cached": True}
    info = corpus_mod.index_materials(dirs, rid, baseline, verbose=False)
    info["cached"] = False
    return rid, info


def total_score(results: list[dict]) -> dict:
    w = sum(r["weight"] for r in results) or 1
    s = sum(r["summary"]["score"] * r["weight"] for r in results) / w
    # 有硬伤就不该出现 A/B：1300 条里错 2 条，按比例算还有 99.8 分，这种"平均分"是骗人的。
    n_fail = sum(r["summary"]["fail"] for r in results)
    if n_fail:
        s = min(s, 69.0)
    return {"score": round(s, 1), "grade": checks._grade(s)}


def _detect_self_statute(cp, candidate: str, blocks, title: str = "") -> dict | None:
    """候选文件是否就是某部法规原文？用文件名、首段标题依次去法规库认领。"""
    stem = re.sub(r"^[\d_\-\s.]+", "", os.path.splitext(os.path.basename(candidate))[0])
    names = [n for n in (stem, (blocks[0]["text"].strip() if blocks else ""), title) if n]
    for n in names:
        n = n[:60]
        doc, sc, how = cp.resolve_doc(n)
        if doc and sc >= 0.9:
            return doc
    return None


def verdict_text(results: list[dict], cites: list[dict], mode: str = "document",
                 self_doc: dict | None = None) -> str:
    fails = [(r["label"], i) for r in results for i in r["items"] if i["severity"] == "fail"]
    total = total_score(results)
    n_cite = sum(1 for c in cites if c["kind"] == "statute")
    if mode == "statute":
        name = self_doc["title"] if self_doc else "该法规"
        warns = [i for r in results for i in r["items"] if i["severity"] == "warn"]
        if not fails and not warns:
            return (f"识别为法规原文：{name}。全文 {n_cite} 条逐条与库内版本比对，文字与生效状态均一致"
                    f"（{total['score']} 分，{total['grade']}）。")
        parts = []
        if fails:
            parts.append(f"{len(fails)} 处文字实质不符")
        if warns:
            parts.append(f"{len(warns)} 处疑似差异（标点/摘录，需人工确认）")
        return (f"识别为法规原文：{name}。全文 {n_cite} 条逐条比对，发现 " + "、".join(parts)
                + f"（{total['score']} 分，{total['grade']}），明细见下。")
    if not fails:
        return (f"引用 {n_cite} 处，未见硬伤，综合 {total['score']} 分（{total['grade']}）。"
                f"仍需人工复核语义与策略判断。")
    kinds = {}
    for label, it in fails:
        kinds.setdefault(it["title"].split("：")[0], 0)
        kinds[it["title"].split("：")[0]] += 1
    detail = "、".join(f"{k}×{v}" for k, v in list(kinds.items())[:5])
    return (f"引用 {n_cite} 处，发现 {len(fails)} 处硬伤（{detail}），综合 {total['score']} 分"
            f"（{total['grade']}）。硬伤类错误在庭上一击即溃，须先改这些。")


def evaluate(candidate: str, materials_dirs: list[str] | None = None, baseline: str = "",
             fact_date: str = "", elements: list[str] | None = None, use_llm: bool = False,
             llm_budget: int | None = None, out_dir: str = OUT, title: str = "",
             db_path: str | None = None) -> dict:
    t0 = time.time()
    os.makedirs(out_dir, exist_ok=True)
    cp = corpus_mod.Corpus(db_path or corpus_mod.DB_PATH)
    if not cp.con.execute("SELECT COUNT(*) c FROM documents").fetchone()["c"]:
        cp.close()
        raise RuntimeError("法规库为空：先把法规原文放进 data/statutes/，再运行 "
                           "python -m evalkit.cli build")

    # 1) 材料索引
    # 材料可以是目录，也可以是单个文件（用户经常只丢一个文件进来）
    mats = [d for d in (materials_dirs or []) if d and (os.path.isdir(d) or os.path.isfile(d))]
    if mats:
        rid, mat_info = ensure_materials(cp, mats, baseline)
    else:
        rid, mat_info = "m_empty", {"files": 0, "blocks": 0, "cached": False}

    # 2) 抽取候选文书
    blocks = [b for b in extract(candidate) if b["kind"] != "warn"]
    if not blocks:
        raise ValueError(f"无法从 {candidate} 抽取文本（格式不支持或文件为空）")
    paras = extract_paragraphs(blocks)
    full = "\n".join(b["text"] for b in blocks)

    # 2.5) 判形态：这份"输出"本身就是一部法规原文吗？
    #      如果是，文中裸写的「第X条」按该法规解释，逐条与库内版本比对文字。
    self_doc = _detect_self_statute(cp, candidate, blocks, title)

    # 3) 引用抽取
    cites = extract_citations(blocks, cp, default_doc=self_doc)
    for c in cites:
        if c["kind"] == "statute" and not c.get("doc_id") and c.get("doc_name"):
            doc, sc, how = cp.resolve_doc(c["doc_name"])
            if doc and sc >= 0.66:
                c["doc_id"], c["doc_title"], c["resolve_score"] = doc["doc_id"], doc["title"], sc
    # 形态判定：文中绝大多数条号都指向同一部法规，且这份文件就是该法规本身
    same_doc = sum(1 for c in cites if c["kind"] == "statute"
                   and self_doc and c.get("doc_id") == self_doc["doc_id"])
    inferred = sum(1 for c in cites if c.get("inferred_doc"))
    statute_mode = bool(self_doc and max(same_doc, inferred) >= 5)

    # 4) 核验：法规原文只核"文字是否与库内一致"和"是否有效"，不做材料落地与论证结构
    baseline = baseline or time.strftime("%Y-%m-%d")
    r_hash = checks.check_hash(cp, cites, mode="statute" if statute_mode else "document")
    r_time = checks.check_timeliness(cp, cites, blocks, baseline, fact_date, rid)
    if statute_mode:
        results = [r_hash, r_time]
        r_hash["weight"], r_time["weight"] = 85, 15
        graph = {"nodes": [], "edges": [], "issues": [], "skipped": "statute"}
    else:
        r_auth = checks.check_authenticity(cp, cites, blocks, rid)
        r_logic = checks.check_logic(cp, cites, blocks, elements)
        results = [r_auth, r_hash, r_time, r_logic]
        graph = checks.build_graph(blocks, cites, elements)

    llm_info = {"used": False}
    if use_llm:
        from .llm import DeepSeek
        ds = DeepSeek(llm_budget)
        llm_info = {"used": True, "status": ds.status()}
        # 语义复核：只对 warn 级的"引文有改动"做二次判定，省 token
        targets = [i for i in r_hash["items"] if i["severity"] == "warn"
                   and "引文有改动" in i["title"]][:3]
        for i in targets:
            ev = i["evidence"]
            j = ds.judge_equivalent(ev.get("quote", ""), ev.get("article_text", ""))
            if j.get("ok"):
                i["llm_equivalent"] = j["same"]
                i["detail"] += f"｜模型语义判定：{'视为等价（改写引用）' if j['same'] else '不等价'}（{j.get('reason','')}）"
        if not targets and not statute_mode:
            g = ds.build_argument(full)
            if g.get("ok"):
                llm_info["graph"] = g["graph"]
        llm_info["spent"] = ds.spent
        llm_info["total_after"] = ds.spent

    total = total_score(results)
    if llm_info.get("graph"):
        graph["llm_graph"] = llm_info["graph"]

    payload = {
        "title": title or os.path.basename(candidate),
        "candidate": os.path.abspath(candidate),
        "baseline": baseline,
        "fact_date": fact_date,
        "materials": {"dirs": mats, "run_id": rid, **mat_info},
        "elements": elements or [],
        "stats": {"blocks": len(blocks), "paras": len(paras), "chars": len(full),
                  "statute_cites": sum(1 for c in cites if c["kind"] == "statute"),
                  "doc_cites": sum(1 for c in cites if c["kind"] == "doc"),
                  "number_claims": sum(1 for c in cites if c["kind"] == "number")},
        "results": results,
        "total": total,
        "mode": "statute" if statute_mode else "document",
        "self_doc": self_doc["title"] if self_doc else None,
        "verdict": verdict_text(results, cites, "statute" if statute_mode else "document", self_doc),
        "citations": [c for c in cites if c["kind"] == "statute"],
        "graph": graph,
        "llm": llm_info,
        "elapsed": round(time.time() - t0, 2),
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    cp.close()

    stem = re.sub(r"[^\w\u4e00-\u9fff]+", "_", os.path.splitext(os.path.basename(candidate))[0])[:40]
    stamp = time.strftime("%Y%m%d_%H%M%S")
    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, f"{stem}_{stamp}.json")
    json.dump(payload, open(json_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    payload["_json_path"] = json_path

    from .report import render_html
    html_path = os.path.join(out_dir, f"{stem}_{stamp}.html")
    open(html_path, "w", encoding="utf-8").write(render_html(payload))
    payload["_html_path"] = html_path
    return payload
