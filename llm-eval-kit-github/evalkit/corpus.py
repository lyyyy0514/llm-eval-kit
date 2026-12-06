# -*- coding: utf-8 -*-
"""法规语料库：分条、指纹、元数据，落 SQLite。

两步走：
  1) build_statutes(root)  —— 扫描法规原文（按标题去重后入库），得到"真法条"基准；
  2) index_materials(dirs) —— 把某个评测任务的输入材料切成 block 入库，
                              用于核对模型"引用的材料"是否真的存在。

分条算法：不做"全文正则切分"，而是按条号**递增扫描**（第一条→第二条→…），
这样能自动跳过正文里的"依照本法第八十五条"之类引用，不会把引用误当成条首；
同时兼容"第X条"（法律）与"N."（会议纪要/指引）两种体例，取覆盖正文更多者。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import OrderedDict

from . import norm, settings
from .extract import extract, full_text

HERE = settings.HERE
DATA = settings.DATA
DB_PATH = settings.db_path()
REGISTRY_PATH = settings.REGISTRY_PATH

ART_RE = re.compile(r"第([一二三四五六七八九十百千零〇两0-9]{1,8})条")
NUM_RE = re.compile(r"(?<![0-9])(\d{1,4})\s*[\.、．](?!\d)")
DATE_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
EFFECT_RE = re.compile(r"自\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日起(?:施行|实施)")
ISSUER_RE = re.compile(r"[（(\[【]\s*((?:法释|法发|法|国发|国办发|银保监发|银发|证监会公告|中基协发|财政部令|国务院令|主席令|发改经体|证监发)\s*[〔\[]\s*\d{4}\s*[〕\]]\s*\d+\s*号?)")
CATEGORY_RULES = [
    ("法律法规", r"01_法律法规|主席令|全国人民代表大会"),
    ("司法解释与审判规则", r"司法解释|纪要|审判"),
    ("监管规定与自律规则", r"监管规定|办法|指引|自律"),
]
_PREF = {".docx": 0, ".txt": 1, ".doc": 2, ".pdf": 3}


# ----------------------------------------------------------------------------- 元数据
TITLE_PATTERNS = [
    re.compile(r"^(中华人民共和国[\u4e00-\u9fff]{0,12}?(?:法典|法))"),
    re.compile(r"^(.{4,60}?(?:规定|解释|办法|纪要|条例|指引|细则|规则))"),
    re.compile(r"《([^》]{4,80})》"),
]
_HEAD_NOISE = re.compile(r"(法释|法\[|法〔|文章属性|已于|现予公布|目\s*录|为了|第一条|本办法|本规定)")
_SRC_LINE = re.compile(r"^(官方来源|来源|获取日期|适用时点|发布机关|https?://|中国证券|首页)")


def _clean_head(blocks) -> str:
    parts = []
    for b in blocks[:12]:
        t = b["text"].strip()
        if _SRC_LINE.search(t):
            continue
        parts.append(t)
        if sum(len(x) for x in parts) > 400:
            break
    return "".join(parts)[:400]


def guess_title(blocks, path: str) -> str:
    head = _clean_head(blocks)
    for pat in TITLE_PATTERNS:
        m = pat.search(head)
        if m:
            t = re.sub(r"\s+", "", m.group(1).strip("《》 "))
            if "《" in t and "》" not in t:      # 抓到了半截书名号，取书名号内的正式名称
                inner = re.search(r"《([^》]{4,80})》", head)
                if inner:
                    t = re.sub(r"\s+", "", inner.group(1))
            if 4 <= len(t) <= 80 and not _HEAD_NOISE.search(t):
                return t
    base = os.path.splitext(os.path.basename(path))[0]
    base = re.sub(r"^\d+[_\-\s]*", "", base)
    return base.strip()


def extract_meta(text: str, blocks) -> dict:
    head = _clean_head(blocks)
    eff = EFFECT_RE.search(head) or EFFECT_RE.search(text)
    dates = [tuple(map(int, m)) for m in DATE_RE.findall(head)] or \
            [tuple(map(int, m)) for m in DATE_RE.findall(text)]
    version = dates[-1] if dates else None
    m = ISSUER_RE.search(text[:3000])
    return {
        "effective_date": "%04d-%02d-%02d" % tuple(map(int, eff.groups())) if eff else None,
        "version_date": "%04d-%02d-%02d" % version if version else None,
        "issuer_no": re.sub(r"\s+", "", m.group(1)) if m else None,
        "head": head[:300],
    }


def guess_category(path: str, title: str) -> str:
    p = path.replace("\\", "/")
    for cat, pat in CATEGORY_RULES:
        if re.search(pat, p):
            return cat
    return "其他"


# ----------------------------------------------------------------------------- 分条
_INTERNAL_REF = re.compile(
    r"(?:(?<![基文版根标课读善抄成副原样])本(?:法|编|章|节|条|规定|条例|办法)"
    r"|前条|前述|该条|上述|同法)\s*$")


def _is_internal_ref(text: str, pos: int) -> bool:
    """「但是本法第一千零六十三条第三项规定的除外」——这类是条文内部的交叉引用，
    不在这里切断，否则会把上一条的后半截算到下一条头上。"""
    return bool(_INTERNAL_REF.search(text[max(0, pos - 8):pos]))


def _scan_chain(matches, numeric: bool, text: str = "") -> tuple[int, list[tuple[int, int, int]]]:
    starts: list[tuple[int, int, int]] = []
    expect = None
    for m in matches:
        n = int(m.group(1)) if numeric else norm.cn_to_int(m.group(1))
        if n is None:
            continue
        if text and _is_internal_ref(text, m.start()):
            continue
        if expect is None:
            starts.append((m.start(), n, m.end()))
            expect = n + 1
        elif n == expect:
            starts.append((m.start(), n, m.end()))
            expect += 1
    covered = (starts[-1][0] - starts[0][0]) if len(starts) >= 2 else 0
    return covered, starts


def split_articles(text: str) -> "OrderedDict[int, str]":
    cov_a, starts_a = _scan_chain(ART_RE.finditer(text), numeric=False, text=text)
    cov_b, starts_b = _scan_chain(NUM_RE.finditer(text), numeric=True, text=text)
    starts = starts_a if (cov_a >= cov_b and cov_a > 0) else starts_b
    arts: "OrderedDict[int, str]" = OrderedDict()
    for i, (pos, n, lbl_end) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(text)
        body = text[lbl_end:end]
        body = re.sub(r"\s+", "", body)
        body = re.sub(r"^[\s　:：.、]+", "", body)
        if len(body) >= 4:
            arts[n] = body
    return arts


# ----------------------------------------------------------------------------- 注册表
def load_registry() -> dict:
    if not os.path.exists(REGISTRY_PATH):
        return {"statutes": {}, "aliases": {}, "file_titles": {}}
    with open(REGISTRY_PATH, "r", encoding="utf-8") as f:
        r = json.load(f)
    r.setdefault("statutes", {})
    r.setdefault("aliases", {})
    r.setdefault("file_titles", {})
    return r


def derive_aliases(title: str) -> list[str]:
    t = title.strip("《》 ")
    out = {t}
    for pre in ("中华人民共和国", "最高人民法院关于", "最高人民法院", "国务院关于"):
        if t.startswith(pre):
            out.add(t[len(pre):])
    for suf in ("的若干规定", "的补充规定", "（试行）", "(试行)"):
        if t.endswith(suf):
            out.add(t[: -len(suf)])
    t2 = t
    for a, b in (("关于审理", ""), ("关于适用", ""), ("关于", ""), ("案件", ""),
                 ("侵权民事赔偿", ""), ("若干规定", "规定"), ("监督管理办法", "办法"),
                 ("监督管理条例", "条例"), ("管理暂行办法", "办法"), ("监督管理办法", "管理办法")):
        t2 = t2.replace(a, b)
    if t2 != t and len(t2) >= 3:
        out.add(t2)
    return sorted(x for x in out if len(x) >= 2)


# ----------------------------------------------------------------------------- 建库
DDL = """
CREATE TABLE IF NOT EXISTS documents(
  doc_id TEXT PRIMARY KEY, title TEXT, category TEXT, path TEXT,
  file_md5 TEXT, file_sha256 TEXT, version_date TEXT, effective_date TEXT,
  expire_date TEXT, status TEXT, issuer_no TEXT, aliases TEXT, meta TEXT
);
CREATE TABLE IF NOT EXISTS articles(
  doc_id TEXT, art_no INTEGER, label TEXT, text TEXT,
  md5_strict TEXT, md5_loose TEXT, sha256_loose TEXT, char_len INTEGER,
  PRIMARY KEY(doc_id, art_no)
);
CREATE TABLE IF NOT EXISTS materials(
  run_id TEXT, path TEXT, locator TEXT, kind TEXT, text TEXT, norm TEXT,
  PRIMARY KEY(run_id, path, locator)
);
CREATE TABLE IF NOT EXISTS runs(
  run_id TEXT PRIMARY KEY, root TEXT, baseline_date TEXT, created_at TEXT, note TEXT
);
CREATE INDEX IF NOT EXISTS idx_art_md5 ON articles(md5_loose);
CREATE INDEX IF NOT EXISTS idx_mat_norm ON materials(run_id, norm);
"""


def connect(path: str = DB_PATH) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(DDL)
    return con


def _doc_id(title: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff]+", "_", title)[:60]


def _discover(roots: list[str]) -> list[tuple[int, str]]:
    cands: list[tuple[int, str]] = []
    seen: set[str] = set()
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in
                           ("node_modules", ".git", "__pycache__", "output", "solution", "tests")]
            for fn in filenames:
                ext = os.path.splitext(fn)[1].lower()
                if ext not in (".docx", ".pdf", ".txt"):
                    continue
                if not re.search(r"(法|条例|规定|办法|纪要|解释|指引|准则|意见|通知)", fn):
                    continue
                # 模板 / 说明 / 答疑不是规范文本，误入库会污染条号
                if re.search(r"模板|范本|说明|答疑", fn):
                    continue
                path = os.path.join(dirpath, fn)
                if re.search(r"[\\/](模板|solution|tests|output)[\\/]", path):
                    continue
                try:
                    fh = norm.sha256_hex(open(path, "rb").read())
                except OSError:
                    continue
                if fh in seen:  # 同一份文件被多个目录重复收录
                    continue
                seen.add(fh)
                cands.append((_PREF.get(ext, 9), path))
    cands.sort(key=lambda x: (x[0], x[1]))
    return cands


def build_statutes(roots: list[str], db_path: str = DB_PATH, verbose: bool = True) -> dict:
    reg = load_registry()
    con = connect(db_path)
    con.execute("DELETE FROM articles")
    con.execute("DELETE FROM documents")
    by_title: dict[str, str] = {}
    added, dup = [], []
    for pref, path in _discover(roots):
        blocks = [b for b in extract(path) if b["kind"] != "warn"]
        if not blocks:
            continue
        text = full_text(blocks)
        if len(text) < 200:
            continue
        arts = split_articles(text)
        if len(arts) < 3:
            continue
        title = guess_title(blocks, path)
        stem = re.sub(r"^\d+[_\-\s]*", "", os.path.splitext(os.path.basename(path))[0])
        # 文件名是人工整理的，通常比 PDF 网页抬头更干净：优先用短称映射，其次用规范文件名
        title = reg["file_titles"].get(stem) or (
            stem if re.search(r"(法典|法|条例|规定|办法|纪要|解释|指引|细则|规则)$", stem)
            and 4 <= len(stem) <= 60 else title)
        ov = reg["statutes"].get(title, {})
        title = ov.get("title", title)
        if title in by_title:  # 同标题已在更优格式中收录
            dup.append((title, path))
            continue
        by_title[title] = path
        meta = extract_meta(text, blocks)
        doc = {
            "doc_id": _doc_id(title),
            "title": title,
            "category": ov.get("category") or guess_category(path, title),
            "path": path,
            "file_md5": norm.file_md5(path),
            "file_sha256": norm.sha256_hex(open(path, "rb").read()),
            "version_date": ov.get("version_date") or meta["version_date"],
            "effective_date": ov.get("effective_date") or meta["effective_date"],
            "expire_date": ov.get("expire_date"),
            "status": ov.get("status") or "现行有效",
            "issuer_no": ov.get("issuer_no") or meta["issuer_no"],
            "aliases": json.dumps(
                sorted(set(derive_aliases(title)) | set(ov.get("aliases", []))
                       | set(reg["aliases"].get(title, []))), ensure_ascii=False),
            "meta": json.dumps(meta, ensure_ascii=False),
        }
        con.execute("INSERT OR REPLACE INTO documents VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    tuple(doc[k] for k in ("doc_id", "title", "category", "path", "file_md5",
                                           "file_sha256", "version_date", "effective_date",
                                           "expire_date", "status", "issuer_no", "aliases", "meta")))
        con.execute("DELETE FROM articles WHERE doc_id=?", (doc["doc_id"],))
        rows = []
        for no, body in arts.items():
            fp = norm.fingerprints(body)
            rows.append((doc["doc_id"], no, norm.article_label(no), body,
                         fp["md5_strict"], fp["md5_loose"], fp["sha256_loose"], fp["char_len"]))
        con.executemany("INSERT OR REPLACE INTO articles VALUES(?,?,?,?,?,?,?,?)", rows)
        added.append((title, len(rows), os.path.basename(path)))
        if verbose:
            print(f"  + {title[:40]:<40} {len(rows):>4} 条  [{doc['status']}] {os.path.basename(path)}")
    con.commit()
    summary = {"documents": len(added), "articles": sum(a[1] for a in added), "dup_skipped": len(dup)}
    con.close()
    return summary


def index_materials(dirs: list[str], run_id: str, baseline_date: str = "",
                    db_path: str = DB_PATH, verbose: bool = True) -> dict:
    from .extract import SUPPORTED
    con = connect(db_path)
    con.execute("DELETE FROM materials WHERE run_id=?", (run_id,))
    n_files = n_blocks = 0
    rows = []
    for root in dirs:
        # 允许直接把单个文件当材料目录用（用户常常只丢一个文件进来）
        if os.path.isfile(root):
            cands = [(os.path.dirname(root), [os.path.basename(root)])]
        else:
            cands = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in ("node_modules", ".git", "__pycache__")]
                cands.append((dirpath, filenames))
        for dirpath, filenames in cands:
            for fn in filenames:
                ext = os.path.splitext(fn)[1].lower()
                if ext not in SUPPORTED:
                    continue
                path = os.path.join(dirpath, fn)
                rel = os.path.relpath(path, root if os.path.isdir(root) else os.path.dirname(root))
                blocks = extract(path)
                if not blocks:
                    continue
                n_files += 1
                for b in blocks:
                    if b["kind"] == "warn" or len(b["text"]) < 4:
                        continue
                    rows.append((run_id, rel, b["locator"], b["kind"],
                                 b["text"], norm.normalize(b["text"], "loose")))
                    n_blocks += 1
    con.executemany("INSERT OR REPLACE INTO materials VALUES(?,?,?,?,?,?)", rows)
    con.execute("INSERT OR REPLACE INTO runs VALUES(?,?,?,datetime('now'),'')",
                (run_id, ";".join(dirs), baseline_date))
    con.commit()
    con.close()
    if verbose:
        print(f"  材料索引: {n_files} 个文件 / {n_blocks} 个文本块")
    return {"files": n_files, "blocks": n_blocks}


# ----------------------------------------------------------------------------- 查询
class Corpus:
    def __init__(self, db_path: str = DB_PATH):
        self.con = connect(db_path)
        self._docs = None
        self._art_grams = None      # [(row, set(grams), norm_text)]
        self._art_inv = None        # gram -> set(index)
        self._mat_idx = {}          # run_id -> (rows, grams list, inverted index)
        self._resolved = {}         # 法规名解析缓存：长篇法条文本会反复问同一个名字

    # ---------------- 倒排索引（避免每次比对都重算全文 n-gram）
    def _ensure_art_index(self):
        if self._art_inv is not None:
            return
        rows = self.con.execute("SELECT doc_id, art_no, label, text, md5_loose FROM articles").fetchall()
        self._art_grams, inv = [], {}
        for i, r in enumerate(rows):
            t = norm.normalize(r["text"], "loose")
            g = {t[k:k + 6] for k in range(max(1, len(t) - 5))}
            self._art_grams.append((r, g, t))
            for x in g:
                inv.setdefault(x, set()).add(i)
        self._art_inv = inv

    def _ensure_mat_index(self, run_id: str):
        if run_id in self._mat_idx:
            return self._mat_idx[run_id]
        rows = self.con.execute("SELECT * FROM materials WHERE run_id=?", (run_id,)).fetchall()
        grams, inv = [], {}
        for i, r in enumerate(rows):
            t = r["norm"] or ""
            g = {t[k:k + 5] for k in range(max(1, len(t) - 4))}
            grams.append(g)
            for x in g:
                inv.setdefault(x, set()).add(i)
        self._mat_idx[run_id] = (rows, grams, inv)
        return self._mat_idx[run_id]

    @property
    def docs(self) -> list[sqlite3.Row]:
        if self._docs is None:
            self._docs = self.con.execute("SELECT * FROM documents").fetchall()
        return self._docs

    def doc(self, doc_id: str):
        return self.con.execute("SELECT * FROM documents WHERE doc_id=?", (doc_id,)).fetchone()

    def resolve_doc(self, name: str) -> tuple[sqlite3.Row | None, float, str]:
        """把 '证券法' / '《…规定》' 解析到库里的文件。返回 (doc, 置信度, 命中方式)。"""
        if not name:
            return None, 0.0, "空"
        raw = re.sub(r"\s+", "", name.strip().strip("《》〈〉「」 "))
        if raw in self._resolved:
            return self._resolved[raw]
        best, best_score, how = None, 0.0, ""
        for d in self.docs:
            aliases = json.loads(d["aliases"])
            for a in aliases + [d["title"]]:
                a_n = a.strip("《》 ")
                if raw == a_n:
                    return d, 1.0, f"精确命中「{a_n}」"
                if raw in a_n or a_n in raw:
                    score = 0.92 * min(len(raw), len(a_n)) / max(len(raw), len(a_n))
                    if score > best_score:
                        best, best_score, how = d, score, f"包含命中「{a_n}」"
                    continue
                r = norm.similarity(raw, a_n)
                if r > best_score and r >= 0.62:
                    best, best_score, how = d, r, f"近似命中「{a_n}」"
        res = (best, round(best_score, 3), how)
        self._resolved[raw] = res
        return res

    def article(self, doc_id: str, no: int):
        return self.con.execute(
            "SELECT * FROM articles WHERE doc_id=? AND art_no=?", (doc_id, no)).fetchone()

    def articles(self, doc_id: str) -> list[sqlite3.Row]:
        return self.con.execute(
            "SELECT * FROM articles WHERE doc_id=? ORDER BY art_no", (doc_id,)).fetchall()

    def find_by_md5(self, md5_loose: str) -> list[sqlite3.Row]:
        return self.con.execute("SELECT * FROM articles WHERE md5_loose=?", (md5_loose,)).fetchall()

    def nearest_article(self, doc_id: str, text: str, top: int = 3):
        """条号引错时，找出内容真正对应哪一条（用于"条号错位"诊断）。"""
        target = norm.normalize(text, "loose")
        if len(target) < 6:
            return []
        self._ensure_art_index()
        grams = {target[i:i + 6] for i in range(len(target) - 5)}
        cnt: dict[int, int] = {}
        for g in grams:
            for i in self._art_inv.get(g, ()):
                cnt[i] = cnt.get(i, 0) + 1
        scored = []
        for i, c in cnt.items():
            r, _, tn = self._art_grams[i]
            if r["doc_id"] != doc_id:
                continue
            cov = c / max(1, len(grams))
            if cov < 0.2:
                continue
            scored.append((cov, r, tn))
        scored.sort(key=lambda x: -x[0])
        return [(r, norm.similarity(target, tn)) for _, r, tn in scored[:top]]

    def find_quote_anywhere(self, quote: str, min_sim: float = 0.8, top: int = 2):
        """这段引文是不是某条法条原文/近似原文？（用于把"法条引文"从材料核验里摘出去）"""
        q = norm.normalize(quote, "loose")
        if len(q) < 8:
            return []
        self._ensure_art_index()
        grams = {q[i:i + 6] for i in range(len(q) - 5)}
        cnt: dict[int, int] = {}
        for g in grams:
            for i in self._art_inv.get(g, ()):  # 只算共享 n-gram 的条文
                cnt[i] = cnt.get(i, 0) + 1
        if not cnt:
            return []
        out = []
        for i, c in sorted(cnt.items(), key=lambda x: -x[1])[:40]:
            if c / max(1, len(grams)) < 0.4:
                continue
            r, _, tn = self._art_grams[i]
            s = max(norm.similarity(q, tn), norm.containment(q, tn))
            if s >= min_sim:
                out.append((r, s))
        out.sort(key=lambda x: -x[1])
        return out[:top]

    def search_materials(self, run_id: str, quote: str, min_sim: float = 0.62, top: int = 3):
        """在一批材料里找最像的 block。返回 [(row, sim)]。"""
        q = norm.normalize(quote, "loose")
        if len(q) < 5:
            return []
        rows, _, inv = self._ensure_mat_index(run_id)
        grams = {q[i:i + 5] for i in range(len(q) - 4)}
        cnt: dict[int, int] = {}
        for g in grams:
            for i in inv.get(g, ()):
                cnt[i] = cnt.get(i, 0) + 1
        if not cnt:
            return []
        out = []
        for i, c in sorted(cnt.items(), key=lambda x: -x[1])[:40]:
            if c / max(1, len(grams)) < 0.35:
                continue
            s = max(norm.similarity(quote, rows[i]["text"]), norm.containment(quote, rows[i]["text"]))
            if s >= min_sim:
                out.append((rows[i], s))
        out.sort(key=lambda x: -x[1])
        return out[:top]

    def close(self):
        self.con.close()


if __name__ == "__main__":
    import sys

    from .settings import existing_statute_dirs

    roots = sys.argv[1:] or existing_statute_dirs()
    if not roots:
        raise SystemExit("没有找到法规目录：把法规原文放进 data/statutes/，或用参数指定目录。")
    print("建立法规库 …")
    s = build_statutes(roots)
    print(json.dumps(s, ensure_ascii=False))
