# -*- coding: utf-8 -*-
"""从模型输出中抽取"可核验的引用"：法条引用、材料引用、数值断言。

实务里模型的引用写法很杂，抽取器要能吃下这些形态：
    《中华人民共和国证券法》第八十五条
    证券法第85、163条
    《虚假陈述规定》第13、17、18条
    债券纪要第21至24条 / 第21条至第24条 / 第21-24条
    依据民法典第五百七十七条……

同时把紧跟在引用后面的引号内容当作"引文"抓下来，这是核对"引文是否被篡改"的入口。
"""
from __future__ import annotations

import re

from . import norm

# 条号：第X条，X 允许中文数字、阿拉伯数字、顿号/逗号/至/到/连字符
_NUMS = r"0-9一二三四五六七八九十百千零〇两"
ART_CITE = re.compile(
    rf"第\s*([{_NUMS}]{{1,12}}(?:\s*[、,，和及]\s*[{_NUMS}]{{1,12}})*"
    rf"(?:\s*(?:至|到|-|~|—)\s*第?\s*[{_NUMS}]{{1,12}})?)\s*条"
)
BOOK_TITLE = re.compile(r"《([^》]{2,45})》")
DOC_TITLE = re.compile(r"《([^》]{2,45}?(?:报告|意见|说明|清单|台账|明细|簿|记录|函|合同|协议|判决|裁定|公告|方案|纪要|规定|办法|指引|模板|表))》")
QUOTE = re.compile(r"[“\"「『]([^”\"」』]{6,400})[”\"」』]")
FILE_EXT = re.compile(r"[\w\u4e00-\u9fff（）()\-—–.]{3,60}\.(?:docx|doc|xlsx|xls|pdf|txt|csv)")
NUMBER_CLAIM = re.compile(r"(?<![0-9.])(\d{1,3}(?:[,，]\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*(亿元|万元|亿|万|元|%|％|倍|个基点|BP|bp)")
DATE_CLAIM = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月(?:\s*(\d{1,2})\s*日)?")

# 引用前的引导词，剥掉后才能得到"法规名"
LEAD_WORDS = ("根据", "依据", "依照", "按照", "参照", "参见", "见", "据", "按", "依", "结合",
              "违反", "符合", "不符", "援引", "适用", "及", "与", "和", "或", "并", "在", "于",
              "对", "就", "以", "由", "经", "故", "即", "如", "若", "因", "由")
BAD_NAME = re.compile(
    r"(认为|认定|约定|载明|显示|注明|明确|要求|指出|主张|所谓|"
    r"^(上述|该|本|前述|有关|相关)?(规定|办法|解释|纪要|规则|细则|法|条例)$)")


def parse_article_label(label: str) -> list[int]:
    """'85、163条' / '21至24条' / '五百七十七条' → [85,163] / [21..24] / [577]"""
    s = label.strip()
    s = re.sub(r"条$", "", s)
    s = s.replace("第", "")
    out: list[int] = []
    # 区间
    rng = re.match(r"^([0-9一二三四五六七八九十百千零〇两]+)\s*(?:至|到|-|~|—)\s*([0-9一二三四五六七八九十百千零〇两]+)$", s)
    if rng:
        a, b = norm.cn_to_int(rng.group(1)), norm.cn_to_int(rng.group(2))
        if a and b and a <= b and b - a <= 200:
            return list(range(a, b + 1))
    for part in re.split(r"[、,，和及\s]+", s):
        if not part:
            continue
        n = norm.cn_to_int(part)
        if n:
            out.append(n)
    # 去重保序
    seen, res = set(), []
    for n in out:
        if n not in seen:
            seen.add(n)
            res.append(n)
    return res


def _name_before(text: str, pos: int, corpus=None) -> tuple[str, int]:
    """在 pos 之前找法规名：优先书名号，其次用别名表从右往左贪婪匹配。"""
    window = text[max(0, pos - 60):pos]
    m = None
    for m in BOOK_TITLE.finditer(window):
        pass
    if m and (pos - (max(0, pos - 60) + m.end())) <= 3:
        return m.group(1), max(0, pos - 60) + m.start()
    # 无书名号：取窗口末尾的中文串，逐级截断去匹配
    tail = re.match(r"^([\u4e00-\u9fff（）()]{2,30})$", window.strip()[-30:])
    cand = window.strip()
    for cut in range(len(cand), 0, -1):
        s = cand[-cut:]
        s = re.sub(r"^(?:%s)+" % "|".join(LEAD_WORDS), "", s)
        s = re.sub(r"^[的和与及、，,。；;：:（(]+", "", s)
        if len(s) < 2 or BAD_NAME.search(s):
            continue
        if corpus is not None:
            d, score, _ = corpus.resolve_doc(s)
            if d and score >= 0.7 and len(s) >= 3:
                return s, pos - len(s)
        else:
            return s, pos - len(s)
    return "", pos


def extract_citations(blocks, corpus, default_doc: dict | None = None) -> list[dict]:
    """default_doc：候选文书本身就是某部法规时，文中裸写的「第X条」按该法规解释。

    这一步是为"把法规原文当输出核验"准备的：一份《民法典》全文中没有一个书名号，
    若不给默认法规，1300 多个条号会全部落空，误报成"无法定位法规"。
    """
    cites: list[dict] = []
    last_doc = None
    def_id = default_doc["doc_id"] if default_doc else None
    for b in blocks:
        text = b["text"]
        if not text:
            continue
        local_last = None
        for m in ART_CITE.finditer(text):
            label = m.group(1)
            arts = parse_article_label(label)
            if not arts:
                continue
            # 已知候选本身就是这部法规时，不必再猜法规名（省掉上千次窗口扫描）
            if default_doc is not None:
                name, npos = "", 0
                doc, inferred = default_doc, True
            else:
                name, npos = _name_before(text, m.start(), corpus)
                doc = None
                if name:
                    doc, score, how = corpus.resolve_doc(name)
                    if doc is None or score < 0.66:
                        doc = None
                if doc is None and local_last is not None:
                    doc = local_last
                    name = name or doc["title"]
                if doc is None and last_doc is not None and m.start() < 60:
                    doc = last_doc
                inferred = False
            if doc is not None:
                local_last = doc
            # 抓引文：引用后 90 字内出现的引号内容
            tail = text[m.end(): m.end() + 90]
            qm = QUOTE.search(tail)
            quote = qm.group(1).strip() if qm and qm.start() <= 12 else ""
            # 法规原文体例：段落就是「第X条 正文」，取条号后的正文当引文，
            # 这样比对的是"这一条的文字"而不是"有没有引号"。
            self_quote = False
            if not quote and inferred and m.start() <= 3:
                body = re.sub(r"^[\s　:：.、]+", "", text[m.end():]).strip()
                if len(body) >= 8:
                    quote, self_quote = body[:400], True
            cites.append({
                "kind": "statute",
                "raw": text[max(0, m.start() - 12):m.end() + (qm.end() if qm else 0)][:160],
                "doc_name": name or (doc["title"] if doc else ""),
                "doc_id": doc["doc_id"] if doc else None,
                "doc_title": doc["title"] if doc else None,
                "resolve_score": None,
                "articles": arts,
                "quote": quote,
                "self_quote": self_quote,
                "inferred_doc": inferred,
                "locator": b["locator"],
                "offset": m.start(),
            })
        if local_last is not None:
            last_doc = local_last
        # 材料引用
        for m in DOC_TITLE.finditer(text):
            name = m.group(1)
            if name.startswith("中华人民共和国"):
                continue
            if re.search(r"(法|条例|规定|办法|解释|纪要)$", name) and "报告" not in name:
                continue
            cites.append({"kind": "doc", "raw": m.group(0), "doc_name": name,
                          "doc_id": None, "doc_title": None, "articles": [],
                          "quote": "", "locator": b["locator"], "offset": m.start()})
        # 数值断言
        for m in NUMBER_CLAIM.finditer(text):
            cites.append({"kind": "number", "raw": m.group(0), "value": m.group(1),
                          "unit": m.group(2), "doc_name": "", "doc_id": None,
                          "doc_title": None, "articles": [], "quote": "",
                          "locator": b["locator"], "offset": m.start(),
                          "context": text[max(0, m.start() - 40):m.end() + 20]})
    return cites


def extract_paragraphs(blocks) -> list[dict]:
    out = []
    for b in blocks:
        t = b["text"].strip()
        if len(t) >= 8:
            out.append({"locator": b["locator"], "text": t})
    return out
