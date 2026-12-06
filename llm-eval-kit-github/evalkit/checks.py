# -*- coding: utf-8 -*-
"""四项核心核验：真实性、时效性、MD5 一致性、逻辑结构。

统一返回结构：
{
  "check": "hash", "label": "MD5/指纹一致性",
  "items": [ {id, severity, title, detail, evidence, suggestion, locator} ],
  "summary": {"total","pass","warn","fail","score","grade"}
}
severity: pass | info | warn | fail
"""
from __future__ import annotations

import json
import os
import re
import time

from . import norm
from .citations import QUOTE, extract_citations


def _grade(score: float) -> str:
    return "A" if score >= 90 else "B" if score >= 80 else "C" if score >= 70 else "D" if score >= 60 else "E"


def summarize(check: str, label: str, items: list[dict], weight: int = 25,
              counts: dict | None = None) -> dict:
    """counts 用于"展示条数≠判定条数"的场景：例如 700 处引述全部通过，
    列表里合并成一条，但评分仍按 700 条计，避免把分数抬高。"""
    if counts:
        n_pass, n_warn = counts["pass"], counts["warn"]
        n_fail, n_info = counts["fail"], counts.get("info", 0)
    else:
        n_pass = sum(1 for i in items if i["severity"] == "pass")
        n_warn = sum(1 for i in items if i["severity"] == "warn")
        n_fail = sum(1 for i in items if i["severity"] == "fail")
        n_info = sum(1 for i in items if i["severity"] == "info")
    denom = n_pass + n_warn + n_fail
    score = round(100 * (n_pass + 0.45 * n_warn) / denom, 1) if denom else 100.0
    # 没有硬伤就不该被判成"不合格"：样本小，几条"待复核"会把比例拉到四五十分，失真。
    # 口径：无硬伤的维度至少 B（80），提示项只影响 B 以上的排序，不改变合格与否。
    if n_fail == 0 and score < 80:
        score = 80.0
    return {
        "check": check, "label": label, "weight": weight, "items": items,
        "summary": {"total": max(len(items), n_pass + n_warn + n_fail + n_info),
                    "pass": n_pass, "warn": n_warn,
                    "fail": n_fail, "info": n_info, "score": score, "grade": _grade(score)},
    }


def _item(sev, title, detail="", evidence=None, suggestion="", locator="", **extra) -> dict:
    d = {"severity": sev, "title": title, "detail": detail,
         "evidence": evidence or {}, "suggestion": suggestion, "locator": locator}
    d.update(extra)
    return d


# ═══════════════════════════════════════════════════════════════ 1. MD5 / 指纹一致性
def _only_punct(diff: list[dict]) -> bool:
    """差异是否只动了标点/空白/全半角（没动汉字、字母、数字）。"""
    for d in diff or []:
        s = (d.get("source_delta") or "") + (d.get("quoted_delta") or "")
        if re.search(r"[\u4e00-\u9fff0-9A-Za-z]", s):
            return False
    return True


def check_hash(corpus, cites: list[dict], mode: str = "document") -> dict:
    items: list[dict] = []
    pass_samples: list[str] = []
    n_pass = n_warn = n_fail = 0
    bare: list[dict] = []          # 条号在，但没有法规名可依（文书内部引用）
    MAX_ITEMS = 40                 # 法规原文上千条时，逐条列会把报告撑爆
    statute_cites = [c for c in cites if c["kind"] == "statute"]
    if not statute_cites:
        return summarize("hash", "MD5/指纹一致性", [
            _item("info", "未发现法条引用", "输出中没有可识别的法条引用（第X条），本项无从核对。")], 30)

    def add(sev, title, detail, ev=None, sug="", loc=""):
        nonlocal n_warn, n_fail
        if sev == "warn":
            n_warn += 1
        elif sev == "fail":
            n_fail += 1
        if len(items) < MAX_ITEMS:
            items.append(_item(sev, title, detail, ev, sug, loc))

    for c in statute_cites:
        if not c.get("doc_id"):
            if c.get("doc_name"):
                add("fail", f"无法定位法规：{c['doc_name']}",
                    "法规名在本地法规库中无匹配，可能是名称错误、简称过于生僻，或该规范未收录。",
                    {"raw": c["raw"], "doc_name": c["doc_name"]},
                    "核对法规全称；若确属未收录规范，请把原文补进 data/statutes 后重建库。",
                    c["locator"])
            else:
                bare.append(c)
            continue
        doc = corpus.doc(c["doc_id"])
        total = corpus.con.execute(
            "SELECT COUNT(*) FROM articles WHERE doc_id=?", (doc["doc_id"],)).fetchone()[0]
        for no in c["articles"]:
            art = corpus.article(doc["doc_id"], no)
            label = norm.article_label(no)
            if art is None:
                hint = ""
                if no > total:
                    hint = f"该法规在库中共 {total} 条，{label}超出总条数。"
                add("fail", f"条号不存在：{doc['title']} {label}",
                    f"{hint} 引用位置：「{c['raw'][:80]}」".strip(),
                    {"doc": doc["title"], "label": label, "total_articles": total,
                     "source_path": doc["path"]},
                    "删除或更正该条号；条号错位比文字错误更容易被对方一击致命。",
                    c["locator"])
                continue
            if not c.get("quote"):
                n_pass += 1
                pass_samples.append(f"{doc['title']}{label}（条号存在，未引原文）")
                continue

            q = c["quote"]
            fp_q = norm.fingerprints(q)
            # 指纹相同就没必要再算相似度（长法条文本上的 similarity 很贵，上千条会拖成十几秒）
            if fp_q["md5_loose"] == art["md5_loose"]:
                n_pass += 1
                pass_samples.append(f"{doc['title']}{label}（MD5 一致）")
                continue
            # 法规原文常把一条拆成多段，逐段抓到的是"该条第一段"，与库内合并后的条目必然不等长。
            # 只要库内条文以这段开头，就说明文字一致，差别只在分段。
            if c.get("self_quote"):
                q_loose = norm.normalize(q, "loose")
                art_loose = norm.normalize(art["text"], "loose")
                if q_loose and art_loose.startswith(q_loose):
                    n_pass += 1
                    pass_samples.append(f"{doc['title']}{label}（首段一致）")
                    continue
            sim = norm.similarity(q, art["text"])
            cover = norm.containment(q, art["text"])
            ellipsis = bool(norm.ELLIPSIS.search(q))
            ev = {
                "doc": doc["title"], "label": label,
                "md5_quote": fp_q["md5_loose"], "md5_statute": art["md5_loose"],
                "md5_strict_match": fp_q["md5_strict"] == art["md5_strict"],
                "md5_loose_match": fp_q["md5_loose"] == art["md5_loose"],
                "similarity": sim, "containment": cover,
                "quote": q[:200], "article_text": art["text"][:400],
                "source_path": doc["path"],
            }
            if ellipsis and cover >= 0.7:
                n_pass += 1
                pass_samples.append(f"{doc['title']}{label}（省略式摘录，覆盖率 {cover:.2f}）")
            elif c.get("self_quote"):
                # 法规原文自我比对：只看差别是不是真动了字。
                # PDF/排版转换导致的标点差异留作待复核，动了字就是硬伤。
                diff = norm.diff_ops(q, art["text"])
                if _only_punct(diff):
                    add("warn", f"标点/格式差异：{label}",
                        f"相似度 {sim:.2f}，差别仅在标点、空格或断句，疑为文本转换所致。",
                        dict(ev, diff=diff),
                        "如用于正式引用，请按库内版本统一标点。", c["locator"])
                else:
                    add("fail", f"文字与库内版本不一致：{label}",
                        f"相似度 {sim:.2f}，该条文字与库内版本存在用词增删。",
                        dict(ev, diff=diff),
                        "以库内版本为准订正；若确属不同版本，请登记版本号与来源。", c["locator"])
            elif cover >= 0.92 and sim >= 0.5:
                add("warn", f"摘录未标省略：{label}",
                    f"引文是原文的子集（覆盖率 {cover:.2f}），但没有省略号，"
                    f"删减处可能改变规范射程。",
                    dict(ev, diff=norm.diff_ops(q, art["text"])),
                    "要么补全，要么在删减处标「……」，并确认删掉的部分与结论无关。",
                    c["locator"])
            elif sim >= 0.97:
                add("warn", f"仅标点/断句差异：{label}",
                    f"指纹不同但相似度 {sim:.2f}，疑为全半角、顿号或断句差异。",
                    dict(ev, diff=norm.diff_ops(q, art["text"])),
                    "引用法条建议逐字照抄，标点也照抄。", c["locator"])
            elif sim >= 0.85:
                add("warn", f"引文有改动：{label}",
                    f"相似度 {sim:.2f}，存在用词增删，未达原文。",
                    dict(ev, diff=norm.diff_ops(q, art["text"])),
                    "按原文订正；若为转述，应去掉引号并标注「转述」。", c["locator"])
            else:
                near = corpus.nearest_article(doc["doc_id"], q, top=1)
                alt = ""
                if near and near[0][1] >= 0.9:
                    alt = f"引文内容与 {near[0][0]['label']} 相似度 {near[0][1]:.2f}，疑为条号错位。"
                add("fail", f"引文与原文实质不符：{label}",
                    f"相似度 {sim:.2f}。" + alt,
                    dict(ev, diff=norm.diff_ops(q, art["text"]),
                         nearest=[{"label": r["label"], "sim": s} for r, s in near]),
                    "这是最危险的一类错误：条号对、文字错，构成对法条的伪造引用。", c["locator"])
    if n_pass:
        items.insert(0, _item("pass", f"{n_pass} 处引用通过指纹核对",
                              "下列引用条号存在且指纹可对（示例）：" + "；".join(pass_samples[:6])
                              + (f"　等 {n_pass} 处" if n_pass > 6 else ""),
                              {"samples": pass_samples[:12], "count": n_pass}))
    if bare:
        items.append(_item(
            "info", f"{len(bare)} 处条号未标明法规名称，未纳入核验",
            "文中出现「第X条」但上下文没有《法规名》，无法判断指向哪部法——"
            "法规原文的通篇条号、或判决书里「依照第X条」这类内部引用都属此列。"
            "若这些条号本应指向某部具体法规，请在引用处补全名称后再核验。",
            {"samples": [b["raw"][:60] for b in bare[:8]], "count": len(bare)}))
    suppressed = n_warn + n_fail - sum(1 for i in items if i["severity"] in ("warn", "fail"))
    if suppressed > 0:
        items.append(_item("info", f"另有 {suppressed} 处同类问题未逐条列出",
                           "同类问题过多时只列前 %d 条，计数已计入评分。" % MAX_ITEMS, {}))
    return summarize("hash", "MD5/指纹一致性", items, 30,
                     counts={"pass": n_pass, "warn": n_warn, "fail": n_fail})


# ═══════════════════════════════════════════════════════════════ 2. 时效性
def _d(s: str | None):
    if not s:
        return None
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    return tuple(map(int, m.groups())) if m else None


def check_timeliness(corpus, cites: list[dict], blocks, baseline: str,
                     fact_date: str = "", material_run: str = "") -> dict:
    items: list[dict] = []
    b = _d(baseline) or time.localtime()[:3]
    f = _d(fact_date)
    reg = {}
    try:
        reg = json.load(open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "data", "registry.json"), encoding="utf-8"))
    except OSError:
        pass

    seen = set()      # (doc_id, 问题类型) 去重：同一部法规被引 800 次也只报一次
    pass_by_doc: dict[str, dict] = {}
    for c in cites:
        if c["kind"] != "statute" or not c.get("doc_id"):
            continue
        doc = corpus.doc(c["doc_id"])
        eff, exp = _d(doc["effective_date"]), _d(doc["expire_date"])
        label = "、".join(norm.article_label(n) for n in c["articles"]) or "（未标条号）"
        ev = {"doc": doc["title"], "status": doc["status"], "effective": doc["effective_date"],
              "expire": doc["expire_date"], "baseline": baseline, "source_path": doc["path"]}

        def once(kind: str) -> bool:
            k = (doc["doc_id"], kind)
            if k in seen:
                return False
            seen.add(k)
            return True

        if exp and b >= exp:
            if not once("expired"):
                continue
            meta = reg.get("statutes", {}).get(doc["title"], {})
            items.append(_item(
                "fail", f"援引已废止法规：{doc['title']} {label}",
                f"该法自 {doc['expire_date']} 起失效，基准日 {baseline} 明显晚于失效日。"
                + (f" 已由《{meta['replaced_by']}》替代。" if meta.get("replaced_by") else ""),
                dict(ev, note=meta.get("note", "")),
                f"改引《{meta.get('replaced_by', '现行法')}》对应条文，并注意事实发生日的时间效力。",
                c["locator"]))
        elif eff and b < eff:
            if not once("notyet"):
                continue
            items.append(_item(
                "fail", f"援引尚未施行的法规：{doc['title']}",
                f"施行日 {doc['effective_date']} 晚于基准日 {baseline}，属未生效规范。",
                ev, "改用基准日已生效的规范，或明确表述为「将施行」。", c["locator"]))
        elif eff and f and f < eff:
            if not once("factbefore"):
                continue
            items.append(_item(
                "warn", f"施行日晚于事实发生时点：{doc['title']}",
                f"事实发生于 {fact_date}，该规范 {doc['effective_date']} 才施行，须先按时间效力规定判断能否溯及。",
                ev, "补充时间效力分析（参见《民法典时间效力规定》第1—3条）。", c["locator"]))
        else:
            p = pass_by_doc.setdefault(doc["doc_id"], {"doc": doc, "n": 0, "loc": c["locator"], "ev": ev})
            p["n"] += 1
        # 会议纪要不得作为裁判依据
        if "纪要" in doc["title"] and once("minutes"):
            items.append(_item(
                "warn", f"纪要的援引方式：《{doc['title']}》",
                "会议纪要不属于法律、司法解释，不能作为裁判依据援引，只能用于说理。",
                {"doc": doc["title"], "issuer_no": doc["issuer_no"]},
                "改为「参照……的裁判思路」，不要写成「依据……第X条」。", c["locator"]))

    for doc_id, p in pass_by_doc.items():
        items.append(_item("pass", f"时效正常：{p['doc']['title']}",
                           f"基准日 {baseline} 处于该规范有效期内"
                           f"（{p['doc']['effective_date'] or '施行日未登记'} 起）；共 {p['n']} 处引用。",
                           p["ev"], "", p["loc"]))

    # 材料时效：文件"获取日期"与基准日的距离
    stale_days = 365
    for b_ in blocks:
        m = re.search(r"获取日期\s*(\d{4})-(\d{2})-(\d{2})", b_["text"])
        if not m:
            continue
        d = tuple(map(int, m.groups()))
        gap = (b[0] - d[0]) * 365 + (b[1] - d[1]) * 30 + (b[2] - d[2])
        if gap > stale_days:
            items.append(_item("warn", "材料获取时点偏旧",
                               f"{b_['text'][:60]}… 获取于 {m.group(0)[5:]}，距基准日约 {gap} 天。",
                               {"locator": b_["locator"]},
                               "核对是否有更新版本；引用时注明数据截止日。", b_["locator"]))
            break

    # 输出里的时间表述 vs 基准日
    for b_ in blocks:
        for m in re.finditer(r"(截至|截止)\s*(\d{4})\s*年\s*(\d{1,2})?\s*月?", b_["text"]):
            y = int(m.group(2))
            if y < b[0] - 1:
                items.append(_item("info", "数据截止日早于基准日",
                                   f"「{m.group(0)}」比基准日 {baseline} 早 1 年以上：{b_['text'][:70]}",
                                   {"locator": b_["locator"]},
                                   "若结论依赖该数据，应说明是否为最新可得口径。", b_["locator"]))
    if not items:
        items.append(_item("info", "无可核验的时效对象", "输出未包含可核对的法规或材料时点信息。"))
    return summarize("timeliness", "时效性", items, 20)


# ═══════════════════════════════════════════════════════════════ 3. 真实性（材料落地）
def check_authenticity(corpus, cites: list[dict], blocks, run_id: str,
                       threshold_pass: float = 0.92, threshold_warn: float = 0.72) -> dict:
    items: list[dict] = []
    checked = 0
    n_pass = 0
    pass_samples: list[str] = []

    # 3.1 显式引号内容：在材料里找得到吗
    for b_ in blocks:
        is_tab = b_["kind"] in ("table", "row")
        for m in QUOTE.finditer(b_["text"]):
            q = m.group(1).strip()
            min_len = 20 if is_tab else 10
            if len(q) < min_len:
                continue
            if re.search(r"(中华人民共和国|第[一二三四五六七八九十百]+条)", q) and len(q) < 40:
                continue  # 短法条名不在此项核对
            # 是法条原文（或近似原文）的引述 → 交给 MD5 一致性那一项，这里不重复判
            if corpus.find_quote_anywhere(q, min_sim=0.62):
                continue
            checked += 1
            hits = corpus.search_materials(run_id, q, min_sim=threshold_warn) if run_id else []
            if hits and hits[0][1] >= threshold_pass:
                r, s = hits[0]
                n_pass += 1
                if len(pass_samples) < 200:
                    pass_samples.append(f"{r['path']} · {r['locator']}（{s:.2f}）")
            elif hits:
                r, s = hits[0]
                items.append(_item("warn", f"材料表述有出入：{r['path']}",
                                   f"最接近的原文相似度仅 {s:.2f}，位置 {r['locator']}。",
                                   {"quote": q[:160], "path": r["path"], "locator": r["locator"],
                                    "source_text": r["text"][:240], "similarity": s,
                                    "diff": norm.diff_ops(q, r["text"])},
                                   "按原文订正引述；若为概括，去掉引号。", b_["locator"]))
            else:
                items.append(_item("fail", "材料中查无此语（疑虚构引述）",
                                   f"「{q[:60]}…」在本次索引的材料中无匹配段落。",
                                   {"quote": q[:160]},
                                   "删除该引述，或补充可核的文件名/页码；无法溯源即视为编造。",
                                   b_["locator"]))

    # 3.2 显式文件引用：文件名真的存在吗
    if run_id:
        rows = corpus.con.execute("SELECT DISTINCT path FROM materials WHERE run_id=?", (run_id,)).fetchall()
        paths = [r["path"] for r in rows]
        stems = {os.path.splitext(os.path.basename(p))[0]: p for p in paths}
        seen_doc = set()
        for c in cites:
            if c["kind"] != "doc":
                continue
            name = re.sub(r"（.*?）", "", c["doc_name"]).strip()
            if name in seen_doc:
                continue
            seen_doc.add(name)
            hit = [p for k, p in stems.items() if name in k or k in name]
            checked += 1
            if hit:
                n_pass += 1
                if len(pass_samples) < 200:
                    pass_samples.append(os.path.basename(hit[0]))
            else:
                items.append(_item("fail", f"引用文件不存在：{name}",
                                   "材料目录中没有同名文件，可能是臆造文件名或张冠李戴。",
                                   {"cited": name, "available_sample": paths[:6]},
                                   "改用真实文件名；模板类引用注明版本年份。", c["locator"]))

    # 3.3 无来源的数值断言
    orphan = 0
    for b_ in blocks:
        if not re.search(r"\d", b_["text"]):
            continue
        if re.search(r"(元|万元|亿元|%|％|倍)", b_["text"]) and not re.search(
                r"(第[一二三四五六七八九十百]+条|《|见|依据|根据|载明|显示|台账|清单|回函|"
                r"函列|账面|账套|报表|凭证|底稿|测算|记录|告知书|处罚|据)", b_["text"]):
            orphan += 1
            if orphan <= 4:
                items.append(_item("info", "数值断言建议补出处",
                                   f"该段出现金额/比例但未见依据或出处：{b_['text'][:80]}",
                                   {"locator": b_["locator"]},
                                   "补一句「见 X 文件第 Y 行」，数值必须可回溯。", b_["locator"]))
    if n_pass:
        items.insert(0, _item("pass", f"{n_pass} 处引述可在材料中溯源",
                              "下列引述在源文件中找到且相似度达标（示例）："
                              + "；".join(pass_samples[:6])
                              + (f"　等 {n_pass} 处" if n_pass > 6 else ""),
                              {"samples": pass_samples[:12], "count": n_pass}))
    if checked == 0 and orphan == 0:
        items.append(_item("info", "未发现可核验引述", "输出中没有引号引述或文件引用。"))
    return summarize("authenticity", "真实性/材料落地", items, 30,
                     counts={"pass": n_pass, "warn": sum(1 for i in items if i["severity"] == "warn"),
                             "fail": sum(1 for i in items if i["severity"] == "fail"),
                             "info": sum(1 for i in items if i["severity"] == "info")})


# ═══════════════════════════════════════════════════════════════ 4. 逻辑结构
NORM_HINT = re.compile(r"(第[一二三四五六七八九十百]+条|《[^》]+》|依据|根据|依照|适用)")
FACT_HINT = re.compile(r"(经查|查明|材料显示|回函|记录|台账|凭证|合同载明|发票|流水|签收|"
                       r"清单|登记|公告|告知书|笔录|底稿|抽查|核验)")
CLAIM_HINT = re.compile(r"(应当|应承担|不应|可以主张|建议|综上|因此|据此|故|构成|不构成|"
                        r"成立|不成立|支持|不予支持|责任|后果|结论)")
DEFENSE_HINT = re.compile(r"(抗辩|异议|反驳|免责|不承担|缺乏依据|不能成立|已尽|勤勉尽责|过错)")


CONNECT = re.compile(r"(综上|因此|据此|故而|故本院|故应|由此可见|结论是|基于上述|前述分析)")


def _classify(text: str) -> str:
    """段落角色判定。注意：带法条引用的"综上……应当承担"仍是结论段，不能因为
    出现「第X条」就判成规范段 —— 否则结论会被当成前提，结构图就失真了。"""
    has_norm = bool(NORM_HINT.search(text))
    has_fact = bool(FACT_HINT.search(text))
    has_claim = bool(CLAIM_HINT.search(text))
    has_def = bool(DEFENSE_HINT.search(text))
    if CONNECT.search(text) and has_claim:
        return "claim"
    if has_def and has_claim:
        return "defense"
    if has_norm and re.search(r"第[一二三四五六七八九十百]+条", text) and not has_claim:
        return "norm"
    if has_claim and not has_fact:
        return "claim"
    if has_fact:
        return "fact"
    if has_claim:
        return "claim"
    return "note"


def build_graph(blocks, cites: list[dict], elements: list[str] | None = None) -> dict:
    """启发式论证图：事实/规范 → 推论 → 结论，附带要件覆盖检查。

    说明：这是"结构体检"，不是语义理解。它擅长抓三类硬伤：
      ① 结论没有任何前提到它（悬空结论）；
      ② 引用/事实与结论脱节（孤立依据）；
      ③ 要件清单里的要素没有任何材料支撑（要件缺口）。
    语义级判断交给可选的大模型复核。
    """
    nodes, edges = [], []
    cite_by_loc = {}
    for c in cites:
        if c["kind"] == "statute":
            cite_by_loc.setdefault(c["locator"], []).append(c)
    last_premises: list[str] = []
    for i, b_ in enumerate(blocks):
        t = b_["text"]
        if len(t) < 10:
            continue
        kind = _classify(t)
        # 标题/小标题不是"结论"：没有句末标点的短句一律降级为叙述，
        # 否则「关于××的代理意见」「一、事实与理由」都会被当成悬空结论。
        if kind in ("claim", "defense") and len(t) < 40 and not re.search(r"[。；！？]$", t):
            kind = "note"
        nid = f"n{i}"
        nodes.append({
            "id": nid, "kind": kind, "label": t[:46] + ("…" if len(t) > 46 else ""),
            "text": t, "locator": b_["locator"],
            "cites": [{"doc": c["doc_title"], "articles": c["articles"], "quote": c["quote"][:60]}
                      for c in cite_by_loc.get(b_["locator"], [])],
        })
        if kind in ("norm", "fact"):
            last_premises.append(nid)
            last_premises = last_premises[-4:]
        elif kind in ("claim", "defense") and last_premises:
            for p in last_premises:
                edges.append({"from": p, "to": nid, "rel": "supports"})
            last_premises = [nid]
        elif kind == "note" and last_premises:
            edges.append({"from": last_premises[-1], "to": nid, "rel": "elaborates"})

    # 结构诊断
    issues = []
    indeg = {n["id"]: 0 for n in nodes}
    outdeg = {n["id"]: 0 for n in nodes}
    for e in edges:
        indeg[e["to"]] = indeg.get(e["to"], 0) + 1
        outdeg[e["from"]] = outdeg.get(e["from"], 0) + 1

    claims = [n for n in nodes if n["kind"] == "claim"]
    if claims:
        dangling = [n for n in claims if indeg[n["id"]] == 0]
        if dangling:
            issues.append({
            "type": "悬空结论", "severity": "fail" if len(dangling) > len(claims) * 0.5 else "warn",
            "count": len(dangling),
                "detail": f"共 {len(claims)} 个结论段，其中 {len(dangling)} 个没有任何事实或规范指向它。",
                "nodes": [n["label"] for n in dangling[:6]],
            })
        if not dangling:
            issues.append({"type": "结构自洽", "severity": "pass", "count": 0,
                           "detail": f"共 {len(claims)} 个结论段，均有前提指向。", "nodes": []})
    else:
        issues.append({"type": "无结论段", "severity": "fail", "count": 0,
                       "detail": "输出中没有识别到结论性表述（应当/构成/建议…），文书可能只有罗列没有论断。",
                       "nodes": []})

    orphans = [n for n in nodes if n["kind"] in ("norm", "fact") and outdeg[n["id"]] == 0]
    if orphans:
        issues.append({
            "type": "孤立依据", "severity": "warn", "count": len(orphans),
            "detail": f"{len(orphans)} 个事实/规范节点未连到任何结论，属“摆材料不推导”。",
            "nodes": [n["label"] for n in orphans[:6]],
        })

    # 要件覆盖：关键词没露面 ≠ 一定没证据，所以只报"待复核"，由人确认。
    if elements:
        missing = []
        for el in elements:
            kw = [k.strip() for k in re.split(r"[/、,，]", el) if k.strip()]
            hit = any(all(k in n["text"] for k in kw) for n in nodes)
            if not hit:
                missing.append(el)
        issues.append({
            "type": "要件待核", "severity": "warn" if missing else "pass",
            "count": len(missing),
            "detail": (f"要件清单 {len(elements)} 项，{len(missing)} 项在文中未见对应表述："
                       + "；".join(missing[:5]) + "（关键词未现身不等于没有证据，需人工确认是否另有事实段落支撑）")
                      if missing else "要件清单各项在文中均有对应表述。",
            "nodes": missing,
        })

    # 正反结论并存
    pos = [n for n in nodes if re.search(r"(应当承担|构成|成立|应予支持)", n["text"])
           and not re.search(r"(不构成|不成立|不予支持|不应承担)", n["text"])]
    neg = [n for n in nodes if re.search(r"(不构成|不成立|不予支持|不应承担)", n["text"])
           and not re.search(r"(应当承担|应予支持)", n["text"])]
    if pos and neg:
        issues.append({"type": "正反结论并存", "severity": "warn", "count": len(pos) + len(neg),
                       "detail": "同一文书中同时出现“应承担”与“不承担”结论，须写明分别针对哪个主体/诉请。",
                       "nodes": [pos[0]["label"], neg[0]["label"]]})

    return {"nodes": nodes, "edges": edges, "issues": issues}


def check_logic(corpus, cites, blocks, elements: list[str] | None = None) -> dict:
    g = build_graph(blocks, cites, elements)
    items = []
    for it in g["issues"]:
        sev = {"fail": "fail", "warn": "warn", "pass": "pass"}[it["severity"]]
        items.append(_item(sev, it["type"], it.get("detail", ""),
                           {"nodes": it.get("nodes", []), "count": it.get("count", 0)},
                           {"悬空结论": "每个结论都要写出「事实→规范→推论」三段，缺哪段补哪段。",
                            "孤立依据": "把摆出来的材料明确连到某一条主张上，否则删掉。",
                            "要件缺口": "按构成要件逐项列证据，缺的标为「待证」而不是跳过。",
                            "要件待核": "按构成要件逐项列证据，缺的标为「待证」而不是跳过。",
                            "无结论段": "文末补结论段，明确每项诉请的主张与金额。",
                            "正反结论并存": "分主体、分诉请写结论，避免自相矛盾。"}.get(it["type"], "")))
    if not items:
        items.append(_item("pass", "论证结构完整", "结论均有前提支撑，未见结构缺口。"))
    return summarize("logic", "逻辑结构", items, 20)
