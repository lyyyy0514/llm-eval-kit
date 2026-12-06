# -*- coding: utf-8 -*-
"""纯标准库的文档抽取：docx / xlsx / pdf / html / txt / md / csv / json。

不依赖 python-docx、openpyxl、pypdf —— 环境里只有 Python 也能跑。
PDF 需要系统里有 pdftotext（poppler 或 TeX Live 自带），找不到则跳过 PDF 并给出提示。

返回统一的 Block 列表：
    {"locator": "正文段落12", "text": "...", "kind": "para"}
locator 用于在报告里指出"这句话在源文件的哪个位置"，是真实性核对的关键。
"""
from __future__ import annotations

import csv
import html as htmllib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from html.parser import HTMLParser

SUPPORTED = {".docx", ".xlsx", ".pdf", ".txt", ".md", ".html", ".htm", ".csv", ".json"}


# ----------------------------------------------------------------------------- 基础
def _clean(s: str) -> str:
    s = s.replace("\u3000", " ").replace("\xa0", " ")
    s = re.sub(r"[ \t]+", " ", s)
    return s.strip()


class Block(dict):
    __slots__ = ()

    def __init__(self, locator: str, text: str, kind: str = "para", meta: dict | None = None):
        super().__init__(locator=locator, text=text, kind=kind, meta=meta or {})


# ----------------------------------------------------------------------------- docx
_W_P = re.compile(r"<w:p[ >].*?</w:p>", re.S)
_W_T = re.compile(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", re.S)
_W_TAB = re.compile(r"<w:tbl>.*?</w:tbl>", re.S)
_W_TR = re.compile(r"<w:tr[ >].*?</w:tr>", re.S)
_W_TC = re.compile(r"<w:tc[ >].*?</w:tc>", re.S)


def _docx_text(xml: str) -> tuple[list[Block], list[Block]]:
    paras: list[Block] = []
    tables: list[Block] = []
    # 先按表格切走，避免表格单元格被当成正文段落
    tbl_xml = _W_TAB.findall(xml)
    body = _W_TAB.sub("\x00", xml)
    for i, p in enumerate(_W_P.findall(body), 1):
        t = _clean(htmllib.unescape("".join(_W_T.findall(p))))
        if t:
            paras.append(Block(f"正文段落{i}", t, "para"))
    for ti, tbl in enumerate(tbl_xml, 1):
        for ri, tr in enumerate(_W_TR.findall(tbl), 1):
            cells = [
                _clean(htmllib.unescape("".join(_W_T.findall(tc))))
                for tc in _W_TC.findall(tr)
            ]
            cells = [c for c in cells if c]
            if cells:
                tables.append(Block(f"表格{ti}第{ri}行", " | ".join(cells), "table"))
    return paras, tables


def extract_docx(path: str) -> list[Block]:
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    paras, tables = _docx_text(xml)
    return paras + tables


# ----------------------------------------------------------------------------- xlsx
_SI = re.compile(r"<si>(.*?)</si>", re.S)
_C = re.compile(r"<c\b([^>]*)/?>(?:(.*?)</c>)?", re.S)
_V = re.compile(r"<v>(.*?)</v>", re.S)
_IS = re.compile(r"<is>(.*?)</is>", re.S)
_T = re.compile(r"<t[^>]*>(.*?)</t>", re.S)
_SHEET_NAME = re.compile(r'<sheet\b[^>]*name="([^"]+)"')


def _col_letter(ref: str) -> str:
    m = re.match(r"([A-Z]+)", ref or "")
    return m.group(1) if m else ""


def extract_xlsx(path: str, max_rows: int = 4000) -> list[Block]:
    out: list[Block] = []
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            ss = z.read("xl/sharedStrings.xml").decode("utf-8", "ignore")
            for si in _SI.findall(ss):
                shared.append(_clean(htmllib.unescape("".join(_T.findall(si)))))
        # 工作表名
        wb = z.read("xl/workbook.xml").decode("utf-8", "ignore")
        sheet_names = _SHEET_NAME.findall(wb)
        sheet_files = sorted(n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
        for si, sf in enumerate(sheet_files):
            sname = sheet_names[si] if si < len(sheet_names) else f"sheet{si+1}"
            xml = z.read(sf).decode("utf-8", "ignore")
            rows = re.findall(r"<row\b[^>]*>(.*?)</row>", xml, re.S)
            for ri, row in enumerate(rows[:max_rows], 1):
                vals: list[str] = []
                for m in _C.finditer(row):
                    attrs, inner = m.group(1), m.group(2) or ""
                    t = re.search(r't="(\w+)"', attrs)
                    if t and t.group(1) == "s":
                        vm = _V.search(inner)
                        if vm and vm.group(1).isdigit():
                            idx = int(vm.group(1))
                            if idx < len(shared):
                                vals.append(shared[idx])
                    elif t and t.group(1) == "inlineStr":
                        im = _IS.search(inner)
                        if im:
                            vals.append(_clean(htmllib.unescape("".join(_T.findall(im.group(1))))))
                    else:
                        vm = _V.search(inner)
                        if vm:
                            vals.append(_clean(htmllib.unescape(vm.group(1))))
                vals = [v for v in vals if v]
                if vals:
                    out.append(Block(f"{sname}!第{ri}行", " | ".join(vals), "row", {"sheet": sname}))
    return out


# ----------------------------------------------------------------------------- pdf
def _find_pdftotext() -> str:
    """依次尝试：环境变量 PDFTOTEXT → PATH 里的 pdftotext（poppler / TeX Live 都会带）。"""
    env = os.environ.get("PDFTOTEXT", "").strip()
    cands = [env] if env else []
    found = shutil.which("pdftotext")
    if found:
        cands.append(found)
    for cand in cands:
        try:
            subprocess.run([cand, "-v"], capture_output=True, timeout=10)
            return cand
        except Exception:
            continue
    return ""


def extract_pdf(path: str) -> list[Block]:
    exe = _find_pdftotext()
    if not exe:
        return [Block("PDF", "[PDF 文本抽取不可用：未找到 pdftotext，"
                              "请安装 poppler 或用环境变量 PDFTOTEXT 指定可执行文件]", "warn")]
    fd, tmp = tempfile.mkstemp(suffix=".txt")
    os.close(fd)
    try:
        subprocess.run([exe, "-enc", "UTF-8", "-nopgbrk", path, tmp],
                       capture_output=True, timeout=180)
        raw = open(tmp, "r", encoding="utf-8", errors="ignore").read()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    out: list[Block] = []
    for i, line in enumerate((_clean(x) for x in raw.splitlines()), 1):
        if line:
            out.append(Block(f"第{i}行", line, "line"))
    return out


# ----------------------------------------------------------------------------- html
class _HTMLText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.chunks: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        if tag in ("p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "table"):
            self.chunks.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.chunks.append(data)


def extract_html(path: str) -> list[Block]:
    raw = open(path, "r", encoding="utf-8", errors="ignore").read()
    p = _HTMLText()
    p.feed(raw)
    txt = _clean(htmllib.unescape("".join(p.chunks)))
    return [Block(f"第{i}段", t, "para") for i, t in enumerate(
        (_clean(x) for x in txt.split("\n")), 1) if t]


# ----------------------------------------------------------------------------- plain
def extract_plain(path: str) -> list[Block]:
    raw = open(path, "r", encoding="utf-8", errors="ignore").read()
    ext = os.path.splitext(path)[1].lower()
    out: list[Block] = []
    if ext == ".csv":
        try:
            rows = list(csv.reader(io.StringIO(raw)))
            for i, r in enumerate(rows, 1):
                cells = [_clean(c) for c in r if _clean(c)]
                if cells:
                    out.append(Block(f"第{i}行", " | ".join(cells), "row"))
            return out
        except Exception:
            pass
    for i, line in enumerate(raw.splitlines(), 1):
        line = _clean(line)
        if line:
            out.append(Block(f"第{i}行", line, "line"))
    return out


# ----------------------------------------------------------------------------- 入口
def extract(path: str) -> list[Block]:
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".docx":
            return extract_docx(path)
        if ext == ".xlsx":
            return extract_xlsx(path)
        if ext == ".pdf":
            return extract_pdf(path)
        if ext in (".html", ".htm"):
            return extract_html(path)
        if ext == ".json":
            return extract_plain(path)
        if ext in (".txt", ".md", ".csv"):
            return extract_plain(path)
    except Exception as e:  # 单个文件失败不阻断整批
        return [Block("ERR", f"[抽取失败 {type(e).__name__}: {e}]", "warn")]
    return []


def full_text(blocks: list[Block]) -> str:
    return "\n".join(b["text"] for b in blocks)


if __name__ == "__main__":
    import sys

    for p in sys.argv[1:]:
        bs = extract(p)
        print(f"== {p}   blocks={len(bs)}")
        for b in bs[:5]:
            print("  ", b["locator"], b["text"][:90])
