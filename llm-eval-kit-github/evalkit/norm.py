# -*- coding: utf-8 -*-
"""文本规范化 + 摘要指纹 + 相似度 + 中文条号换算。

设计要点（为什么不是"直接 MD5 比对"）：
  - 模型输出常带全角空格、弯引号、省略号，直接 MD5 必然不等，误报率极高；
  - 所以给出两个指纹：
      md5_strict —— 只统一空白与全/半角标点，保留用词，用于"是否同一句原文"；
      md5_loose  —— 再去掉全部标点与空格，用于"改了标点/断句但未改用词"；
  - 指纹不等时不算完，继续算相似度并给字符级差异，区分"合法省略"与"实质篡改"。
"""
from __future__ import annotations

import difflib
import hashlib
import re
import unicodedata

# 全角标点 → 半角/统一形（保留语义，不算修改用词）
_PUNCT_MAP = {
    "，": ",", "。": ".", "、": ",", "；": ";", "：": ":",
    "（": "(", "）": ")", "【": "[", "】": "]", "《": "<", "》": ">",
    "“": '"', "”": '"', "‘": "'", "’": "'", "—": "-", "－": "-",
    "～": "~", "·": ".", "…": ".", "　": " ",
}
_PUNCT_ALL = set(",. ;:!?()[]<>\"'~-—…、。，；：“”‘’（）《》【】·!?/\\|+*=&%$#@^_`{}")

# 省略标记：出现即视为"摘录"，不要求全文相等
ELLIPSIS = re.compile(r"(\.{2,}|…+|<省略>|\[\.\.\.\]|（略）|\(略\))")


def to_halfwidth_digits(s: str) -> str:
    out = []
    for ch in s:
        o = ord(ch)
        if 0xFF01 <= o <= 0xFF5E:  # 全角 ASCII
            out.append(chr(o - 0xFEE0))
        elif o == 0x3000:
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def normalize(text: str, level: str = "strict") -> str:
    """level: strict | loose"""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", text)
    s = to_halfwidth_digits(s)
    for k, v in _PUNCT_MAP.items():
        s = s.replace(k, v)
    s = re.sub(r"\s+", "", s) if level == "loose" else re.sub(r"\s+", "", s)
    if level == "loose":
        s = "".join(ch for ch in s if ch not in _PUNCT_ALL)
        s = s.replace('"', "").replace("'", "")
    # 去掉条号前缀（第X条 本身不参与正文指纹）
    s = re.sub(r"^第[一二三四五六七八九十百千零〇两0-9]{1,8}条", "", s)
    return s.lower()


def md5_hex(s) -> str:
    b = s.encode("utf-8") if isinstance(s, str) else bytes(s)
    return hashlib.md5(b).hexdigest()


def sha256_hex(s) -> str:
    b = s.encode("utf-8") if isinstance(s, str) else bytes(s)
    return hashlib.sha256(b).hexdigest()


def file_md5(path: str, chunk: int = 1 << 20) -> str:
    """字节级 MD5（1 MB 分块），用于"两批产物是否同一份文件"。"""
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def fingerprints(text: str) -> dict:
    st, lo = normalize(text, "strict"), normalize(text, "loose")
    return {
        "md5_strict": md5_hex(st),
        "md5_loose": md5_hex(lo),
        "sha256_loose": sha256_hex(lo),
        "norm_strict": st,
        "norm_loose": lo,
        "char_len": len(lo),
    }


def similarity(a: str, b: str) -> float:
    """0~1，基于 loose 规范化后的编辑相似度。"""
    na, nb = normalize(a, "loose"), normalize(b, "loose")
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    sm = difflib.SequenceMatcher(None, na, nb, autojunk=False)
    if sm.real_quick_ratio() < 0.5 or sm.quick_ratio() < 0.5:
        return round(sm.quick_ratio() * 0.9, 4)
    return round(sm.ratio(), 4)


def containment(a: str, b: str) -> float:
    """a 有多大比例能在 b 里找到（0~1）。用于识别"删除式引用"。

    单纯的 difflib.ratio 会因长度悬殊而失真：一段 80 字摘录贴进 300 字原文，
    即使一字不差，ratio 也只有 0.4。所以另算"覆盖率"。
    """
    na, nb = normalize(a, "loose"), normalize(b, "loose")
    if not na or not nb:
        return 0.0
    if na in nb:
        return 1.0
    sm = difflib.SequenceMatcher(None, na, nb, autojunk=False)
    matched = sum(bl.size for bl in sm.get_matching_blocks())
    return round(matched / len(na), 4)


def diff_ops(a: str, b: str, ctx: int = 12) -> list[dict]:
    """字符级差异，供报告展示"改了哪几个字"。"""
    na, nb = normalize(a, "strict"), normalize(b, "strict")
    sm = difflib.SequenceMatcher(None, na, nb, autojunk=False)
    ops = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        ops.append({
            "op": tag,                       # replace / delete / insert
            "quoted": na[max(0, i1 - ctx):i2 + ctx] if tag != "insert" else na[max(0, i1 - ctx):i1 + ctx],
            "source": nb[max(0, j1 - ctx):j2 + ctx] if tag != "delete" else nb[max(0, j1 - ctx):j1 + ctx],
            "quoted_delta": na[i1:i2],
            "source_delta": nb[j1:j2],
        })
    return ops[:12]


# --------------------------------------------------------------------- 条号换算
_CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
             "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNIT = {"十": 10, "百": 100, "千": 1000}


def cn_to_int(s: str) -> int | None:
    s = s.strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total, section, num = 0, 0, 0
    for ch in s:
        if ch in _CN_DIGIT:
            num = _CN_DIGIT[ch]
        elif ch in _CN_UNIT:
            unit = _CN_UNIT[ch]
            if num == 0:
                num = 1
            section += num * unit
            num = 0
        else:
            return None
    return total + section + num


def int_to_cn(n: int) -> str:
    if n <= 0:
        return str(n)
    digits = "零一二三四五六七八九"
    units = ["", "十", "百", "千"]
    s = str(n)
    out, zero = "", False
    L = len(s)
    for i, ch in enumerate(s):
        d = int(ch)
        pos = L - i - 1
        if d == 0:
            zero = True
            continue
        if zero and out:
            out += "零"
        zero = False
        out += digits[d] + (units[pos] if pos < len(units) else "")
    out = out.replace("一十", "十")
    return out


def article_label(no: int) -> str:
    return f"第{int_to_cn(no)}条"
