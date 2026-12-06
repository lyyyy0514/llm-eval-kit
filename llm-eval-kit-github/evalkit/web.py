# -*- coding: utf-8 -*-
"""本地网页控制台：127.0.0.1 上的单页应用，零第三方依赖。

接口：
  GET  /                    → 控制台页面
  GET  /static/<file>       → 静态资源
  GET  /api/state           → 法规库规模、材料目录预设、模型密钥状态
  GET  /api/statutes        → 法规清单（含条数、状态、施行日）
  GET  /api/article         → 单条法条原文 ?doc=&no=
  GET  /api/search          → 法条全文检索 ?q=
  PUT  /api/upload          → 上传候选文件（原始字节，文件名放 X-Filename 头）
  POST /api/eval            → 执行一次核验，返回完整 JSON
  GET  /report/<file>       → 查看已生成的静态报告
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import corpus as C
from . import settings
from .llm import DeepSeek

HERE = settings.HERE
WEB = settings.WEB
OUT = settings.OUT
UPLOADS = settings.UPLOADS
_LOCK = threading.Lock()
_LOG: list[dict] = []


def _json(handler, obj, code=200):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def _file(handler, path, ctype=None):
    if not os.path.isfile(path):
        handler.send_error(404)
        return
    ctype = ctype or mimetypes.guess_type(path)[0] or "application/octet-stream"
    data = open(path, "rb").read()
    handler.send_response(200)
    handler.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") or "javascript" in ctype else ""))
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(data)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "evalkit/1.0"

    def log_message(self, fmt, *args):  # 静音默认日志
        pass

    # ------------------------------------------------------------ GET
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        path, q = urllib.parse.unquote(u.path), urllib.parse.parse_qs(u.query)
        if path in ("/", "/index.html"):
            return _file(self, os.path.join(WEB, "index.html"), "text/html")
        if path.startswith("/static/"):
            return _file(self, os.path.join(WEB, os.path.basename(path)))
        if path.startswith("/report/"):
            return _file(self, os.path.join(OUT, os.path.basename(path)), "text/html")
        if path == "/api/state":
            return self.api_state()
        if path == "/api/statutes":
            return self.api_statutes()
        if path == "/api/article":
            return self.api_article(q.get("doc", [""])[0], int(q.get("no", ["0"])[0] or 0))
        if path == "/api/search":
            return self.api_search(q.get("q", [""])[0])
        if path == "/api/docs":
            return self.api_docs()
        self.send_error(404)

    # ------------------------------------------------------------ PUT（上传）
    def do_PUT(self):
        u = urllib.parse.urlparse(self.path)
        if u.path != "/api/upload":
            return self.send_error(404)
        name = urllib.parse.unquote(self.headers.get("X-Filename", "upload.bin"))
        name = re.sub(r"[\\/:*?\"<>|]+", "_", name)
        n = int(self.headers.get("Content-Length", "0"))
        os.makedirs(UPLOADS, exist_ok=True)
        dst = os.path.join(UPLOADS, name)
        with open(dst, "wb") as f:
            remain = n
            while remain > 0:
                chunk = self.rfile.read(min(65536, remain))
                if not chunk:
                    break
                f.write(chunk)
                remain -= len(chunk)
        _json(self, {"ok": True, "path": dst, "size": os.path.getsize(dst)})

    # ------------------------------------------------------------ POST
    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if u.path != "/api/eval":
            return self.send_error(404)
        n = int(self.headers.get("Content-Length", "0"))
        try:
            req = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            return _json(self, {"ok": False, "error": "请求体不是合法 JSON"}, 400)
        with _LOCK:  # 串行执行，避免并发写库
            try:
                from .pipeline import evaluate
                t0 = time.time()
                p = evaluate(
                    candidate=req.get("candidate", ""),
                    materials_dirs=[d for d in req.get("materials", []) if d],
                    baseline=req.get("baseline", ""),
                    fact_date=req.get("fact_date", ""),
                    elements=[x.strip() for x in req.get("elements", []) if x.strip()],
                    use_llm=bool(req.get("llm")),
                    llm_budget=int(req.get("llm_budget") or 5000),
                )
                _LOG.insert(0, {"t": time.strftime("%H:%M:%S"), "file": p["title"],
                                "score": p["total"]["score"], "sec": round(time.time() - t0, 1)})
                del _LOG[30:]
                _json(self, {"ok": True, "report_url": "/report/" + os.path.basename(p["_html_path"]),
                             "payload": p})
            except Exception as e:
                _json(self, {"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)

    # ------------------------------------------------------------ 具体接口
    def api_state(self):
        cp = C.Corpus()
        try:
            docs = cp.con.execute("SELECT COUNT(*) c FROM documents").fetchone()["c"]
            arts = cp.con.execute("SELECT COUNT(*) c FROM articles").fetchone()["c"]
            mats = cp.con.execute("SELECT COUNT(DISTINCT run_id) c FROM materials").fetchone()["c"]
        finally:
            cp.close()
        ds = DeepSeek()
        presets = settings.presets()
        _json(self, {"docs": docs, "articles": arts, "runs": mats,
                     "presets": presets, "llm": ds.status(),
                     "db": C.DB_PATH, "log": _LOG[:8],
                     "uploads": UPLOADS, "samples": settings.SAMPLES})

    def api_statutes(self):
        cp = C.Corpus()
        try:
            rows = cp.con.execute(
                "SELECT d.doc_id, d.title, d.status, d.effective_date, d.expire_date, "
                "d.category, (SELECT COUNT(*) FROM articles a WHERE a.doc_id=d.doc_id) n "
                "FROM documents d ORDER BY n DESC").fetchall()
            _json(self, {"items": [dict(r) for r in rows]})
        finally:
            cp.close()

    def api_article(self, doc_id, no):
        cp = C.Corpus()
        try:
            a = cp.article(doc_id, no)
            _json(self, {"doc_id": doc_id, "no": no,
                         "text": a["text"] if a else None,
                         "md5_loose": a["md5_loose"] if a else None})
        finally:
            cp.close()

    def api_search(self, q):
        cp = C.Corpus()
        try:
            q = (q or "").strip()
            if len(q) < 2:
                return _json(self, {"items": []})
            like = f"%{q}%"
            rows = cp.con.execute(
                "SELECT a.doc_id, a.art_no, a.label, a.text, d.title FROM articles a "
                "JOIN documents d ON d.doc_id=a.doc_id WHERE a.text LIKE ? LIMIT 40", (like,)).fetchall()
            _json(self, {"items": [dict(r) for r in rows]})
        finally:
            cp.close()

    def api_docs(self):
        d = OUT
        items = []
        for fn in sorted(os.listdir(d), key=lambda x: -os.path.getmtime(os.path.join(d, x))):
            if fn.endswith(".html"):
                items.append({"name": fn, "mtime": time.strftime(
                    "%m-%d %H:%M", time.localtime(os.path.getmtime(os.path.join(d, fn)))),
                    "url": "/report/" + fn})
        _json(self, {"items": items[:20]})


def serve(host="127.0.0.1", port=8765, open_browser=True, db_path=None):
    if db_path:
        C.DB_PATH = db_path
    os.makedirs(OUT, exist_ok=True)
    httpd = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{host}:{port}/"
    print(f"核验台已启动：{url}  （Ctrl+C 退出）")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    serve()
