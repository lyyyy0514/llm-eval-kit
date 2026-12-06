# -*- coding: utf-8 -*-
"""命令行入口：build / index / eval / serve / llm / diff。"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import corpus as C
from . import norm, settings


def cmd_build(a):
    print("扫描法规原文并建立索引 …")
    info = C.build_statutes(a.roots, a.db)
    print(json.dumps(info, ensure_ascii=False, indent=2))
    print(f"库文件：{a.db}")


def cmd_index(a):
    info = C.index_materials(a.dirs, a.run_id or "manual", a.baseline, a.db)
    print(json.dumps(info, ensure_ascii=False, indent=2))


def cmd_eval(a):
    from .pipeline import evaluate
    elems = [x.strip() for x in a.elements.split("|")] if a.elements else None
    try:
        p = evaluate(a.candidate, a.materials, a.baseline, a.fact_date, elems,
                     use_llm=a.llm, llm_budget=a.budget, db_path=a.db)
    except (RuntimeError, ValueError, FileNotFoundError, OSError) as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2
    print("\n" + "=" * 66)
    print(f"文件：{p['title']}")
    print(f"基准日：{p['baseline']}　材料：{p['materials']['files']} 文件")
    print("-" * 66)
    for r in p["results"]:
        s = r["summary"]
        print(f"{r['label']:<14} {s['score']:>6.1f} {s['grade']}   "
              f"通过{s['pass']} 提示{s['warn']} 硬伤{s['fail']}")
    print("-" * 66)
    print(f"综合得分：{p['total']['score']}（{p['total']['grade']}）")
    print(f"结论：{p['verdict']}")
    fails = [(r["label"], i) for r in p["results"] for i in r["items"] if i["severity"] == "fail"]
    if fails:
        print("\n硬伤清单：")
        for label, it in fails[:12]:
            print(f"  · [{label}] {it['title']}  ({it.get('locator','')})")
    print(f"\n报告：{p['_html_path']}\n数据：{p['_json_path']}")
    return 0


def cmd_serve(a):
    from .web import serve
    serve(host=a.host, port=a.port, open_browser=not a.no_browser, db_path=a.db)


def cmd_llm(a):
    from .llm import DeepSeek, mask
    ds = DeepSeek(a.budget)
    st = ds.status()
    print(f"密钥：{mask(ds.key)}　模型：{st['model']}")
    print(f"预算：{st['spent']}/{st['budget']} tokens（剩余 {st['remaining']}）")
    if a.ping:
        if not st["configured"]:
            print("未配置密钥，跳过连通性测试。")
            return 1
        r = ds.chat("只回复两个字：正常", max_tokens=8, task="ping")
        if r["ok"]:
            print(f"连通正常，回复「{r['text']}」，消耗 {r['usage'].get('total_tokens')} tokens")
        else:
            print("调用失败：", r["error"])
            return 1


def cmd_diff(a):
    """两批产物的字节级 MD5 对照（验证"是否同一份文件"，与条文核验无关）。"""
    import glob
    rows = []
    for old in sorted(glob.glob(os.path.join(a.old, "*.docx")) + glob.glob(os.path.join(a.old, "*.xlsx"))):
        name = os.path.basename(old)
        new = os.path.join(a.new, name)
        if not os.path.exists(new):
            cand = glob.glob(os.path.join(a.new, "*" + name[-12:]))
            new = cand[0] if cand else ""
        m1 = norm.file_md5(old)
        m2 = norm.file_md5(new) if new and os.path.exists(new) else ""
        rows.append({"file": name, "md5_old": m1, "md5_new": m2 or "(缺失)",
                     "same": m1 == m2 if m2 else False})
    same = sum(1 for r in rows if r["same"])
    print(f"共 {len(rows)} 个文件，字节完全一致 {same} 个，不一致 {len(rows)-same} 个")
    for r in rows:
        print(f"  {'一致  ' if r['same'] else '不一致'} {r['md5_old'][:32]} {r['md5_new'][:32]} {r['file']}")


def main(argv=None):
    settings.ensure_dirs()
    ap = argparse.ArgumentParser(prog="evalkit", description="金融/财经/法律大模型输出核验工具")
    ap.add_argument("--db", default=C.DB_PATH)
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="建立/重建法规库")
    b.add_argument("roots", nargs="*", default=None, help="法规原文所在目录")
    b.set_defaults(func=cmd_build)

    i = sub.add_parser("index", help="索引某个任务的材料")
    i.add_argument("dirs", nargs="+")
    i.add_argument("--run-id", default="")
    i.add_argument("--baseline", default="")
    i.set_defaults(func=cmd_index)

    ev = sub.add_parser("eval", help="核验一份模型输出")
    ev.add_argument("candidate")
    ev.add_argument("--materials", nargs="*", default=None, help="材料目录（可多个）")
    ev.add_argument("--baseline", default="", help="资料基准日 YYYY-MM-DD")
    ev.add_argument("--fact-date", default="", help="事实发生日 YYYY-MM-DD")
    ev.add_argument("--elements", default="", help="构成要件清单，用 | 分隔")
    ev.add_argument("--llm", action="store_true", help="启用 DeepSeek 语义复核（消耗 token）")
    ev.add_argument("--budget", type=int, default=None)
    ev.set_defaults(func=cmd_eval)

    sv = sub.add_parser("serve", help="启动网页控制台")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--no-browser", action="store_true")
    sv.set_defaults(func=cmd_serve)

    l = sub.add_parser("llm", help="查看密钥与预算状态")
    l.add_argument("--ping", action="store_true", help="做一次极小的连通性测试")
    l.add_argument("--budget", type=int, default=None)
    l.set_defaults(func=cmd_llm)

    d = sub.add_parser("diff", help="两批产物字节级 MD5 对照")
    d.add_argument("old")
    d.add_argument("new")
    d.set_defaults(func=cmd_diff)

    a = ap.parse_args(argv)
    if a.cmd == "build" and not a.roots:
        a.roots = settings.existing_statute_dirs()
        if not a.roots:
            print("没有找到法规目录。请把法规原文放进 data/statutes/（可以带子目录），"
                  "或显式指定：python -m evalkit.cli build <目录>", file=sys.stderr)
            return 2
    return a.func(a) or 0


if __name__ == "__main__":
    sys.exit(main())
