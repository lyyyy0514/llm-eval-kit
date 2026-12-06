# -*- coding: utf-8 -*-
"""DeepSeek 调用封装：只在"语义判定"这类正则搞不定的地方用，且带硬预算。

三条纪律：
  1. 密钥只从 .env 或环境变量读，任何日志/报告只回报"已配置/未配置"，不露任何片段；
  2. 每次调用前后记账，超过 TOKEN_BUDGET 直接拒绝，不会悄悄烧钱；
  3. 默认 dry-run 关闭真实调用，需要显式 --llm 才联网。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(HERE, ".env")
USAGE_PATH = os.path.join(HERE, "out", "token_usage.json")
DEFAULT_BASE = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"


def load_env(path: str = ENV_PATH) -> None:
    if not os.path.exists(path):
        return
    for line in open(path, "r", encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def mask(key: str) -> str:
    """只回报"有没有配"，不回报密钥任何片段——密钥一旦进日志就等于泄露。"""
    return "sk-••••••••" if key else "(未配置)"


def _load_usage() -> dict:
    try:
        return json.load(open(USAGE_PATH, encoding="utf-8"))
    except Exception:
        return {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
                "by_task": {}, "log": []}


def _save_usage(u: dict) -> None:
    os.makedirs(os.path.dirname(USAGE_PATH), exist_ok=True)
    json.dump(u, open(USAGE_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)


class DeepSeek:
    def __init__(self, budget: int | None = None):
        load_env()
        self.key = os.environ.get("DEEPSEEK_API_KEY", "")
        self.base = os.environ.get("DEEPSEEK_BASE_URL", DEFAULT_BASE).rstrip("/")
        self.model = os.environ.get("DEEPSEEK_MODEL", DEFAULT_MODEL)
        self.budget = int(budget or os.environ.get("TOKEN_BUDGET", "60000"))
        self.usage = _load_usage()
        self.dry = not bool(self.key)

    @property
    def spent(self) -> int:
        return int(self.usage.get("total_tokens", 0))

    def status(self) -> dict:
        return {"configured": bool(self.key), "key": mask(self.key), "model": self.model,
                "budget": self.budget, "spent": self.spent,
                "remaining": max(0, self.budget - self.spent), "base": self.base}

    def chat(self, prompt: str, system: str = "", max_tokens: int = 400,
             temperature: float = 0.0, task: str = "general") -> dict:
        if not self.key:
            return {"ok": False, "error": "未配置 DEEPSEEK_API_KEY", "text": ""}
        if self.spent + max_tokens > self.budget:
            return {"ok": False, "error": f"token 预算不足（已用 {self.spent}/{self.budget}）", "text": ""}
        body = {
            "model": self.model,
            "messages": ([{"role": "system", "content": system}] if system else [])
                        + [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        req = urllib.request.Request(
            f"{self.base}/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.key}"},
            method="POST")
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                data = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "ignore")[:300]
            return {"ok": False, "error": f"HTTP {e.code}: {msg}", "text": ""}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}", "text": ""}
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
        u = data.get("usage", {}) or {}
        self.usage["calls"] = self.usage.get("calls", 0) + 1
        for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
            self.usage[k] = self.usage.get(k, 0) + int(u.get(k, 0) or 0)
        bt = self.usage.setdefault("by_task", {})
        bt[task] = bt.get(task, 0) + int(u.get("total_tokens", 0) or 0)
        self.usage.setdefault("log", []).append(
            {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "task": task,
             "tokens": u.get("total_tokens", 0), "sec": round(time.time() - t0, 1)})
        self.usage["log"] = self.usage["log"][-50:]
        _save_usage(self.usage)
        return {"ok": True, "text": text.strip(), "usage": u}

    # ---------------- 具体任务
    def judge_equivalent(self, a: str, b: str) -> dict:
        """两段文字是否同一规范表述（处理改写、繁简、语序）。"""
        p = (f"判断下面两段中文法律文本是否表达同一规范内容。只输出 JSON："
             f'{{"same":true/false,"reason":"20字内"}}\n\nA:{a[:600]}\n\nB:{b[:600]}')
        r = self.chat(p, "你是严谨的法律文本比对器，只输出JSON。", max_tokens=120, task="equiv")
        if not r["ok"]:
            return r
        try:
            j = json.loads(search_json(r["text"]))
            return {"ok": True, "same": bool(j.get("same")), "reason": j.get("reason", "")}
        except Exception:
            return {"ok": False, "error": "解析失败", "text": r["text"]}

    def build_argument(self, text: str) -> dict:
        """把一份文书压成论证结构 JSON（供逻辑图使用）。"""
        p = ("把下面的法律文书拆成论证结构，只输出 JSON："
             '{"nodes":[{"id":"n1","kind":"fact|norm|infer|claim|defense",'
             '"label":"不超过20字","quote":"原文片段"}],'
             '"edges":[{"from":"n1","to":"n2","rel":"supports|attacks|excepts"}],'
             '"issues":["你发现的结构性问题，没有则空数组"]}\n\n文书：\n' + text[:3500])
        r = self.chat(p, "你是诉讼文书结构分析器，只输出JSON。", max_tokens=1100, task="graph")
        if not r["ok"]:
            return r
        try:
            return {"ok": True, "graph": json.loads(search_json(r["text"]))}
        except Exception:
            return {"ok": False, "error": "JSON 解析失败", "text": r["text"][:400]}


def search_json(s: str) -> str:
    """从模型回复里抠出第一个 JSON 对象（模型常带解释文字或 ```json 围栏）。"""
    m = re.search(r"\{[\s\S]*\}", s or "")
    return m.group(0) if m else "{}"


if __name__ == "__main__":
    ds = DeepSeek()
    print(json.dumps(ds.status(), ensure_ascii=False))
    if len(os.sys.argv) > 1 and os.sys.argv[1] == "ping":
        r = ds.chat("只回复两个字：正常", max_tokens=10, task="ping")
        print(json.dumps({k: v for k, v in r.items() if k != "text"}, ensure_ascii=False))
        print("回复:", r.get("text"))
