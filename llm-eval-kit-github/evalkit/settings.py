# -*- coding: utf-8 -*-
"""路径配置：所有可变的本地位置集中在这里，业务代码里不留任何硬编码路径。

默认（相对仓库根目录）：
    data/statutes/     法规原文（你自己放，不入库）
    data/statutes.db   由 build 生成的 SQLite 索引（不入库）
    data/presets.json  网页上的"材料目录"快捷按钮（可选，不入库）
    data/registry.json 法规元数据覆盖表（入版本库）

可用环境变量覆盖：
    EVALKIT_STATUTES   额外法规目录，多个用系统路径分隔符连接（Windows 为 ;）
    EVALKIT_DB         指定其它 db 文件
    EVALKIT_PRESETS    指定其它 presets.json
"""
from __future__ import annotations

import json
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, "data")
OUT = os.path.join(HERE, "out")
WEB = os.path.join(HERE, "web")
SAMPLES = os.path.join(HERE, "samples")
UPLOADS = os.path.join(OUT, "uploads")

STATUTE_DIR = os.path.join(DATA, "statutes")
REGISTRY_PATH = os.path.join(DATA, "registry.json")


def db_path() -> str:
    return os.path.abspath(os.path.expanduser(
        os.environ.get("EVALKIT_DB") or os.path.join(DATA, "statutes.db")))


def presets_path() -> str:
    return os.path.abspath(os.path.expanduser(
        os.environ.get("EVALKIT_PRESETS") or os.path.join(DATA, "presets.json")))


def statute_dirs() -> list[str]:
    """法规扫描目录：环境变量里的目录在前，data/statutes 殿后，去重保序。"""
    raw = os.environ.get("EVALKIT_STATUTES", "")
    cand = [p for p in raw.split(os.pathsep) if p.strip()]
    cand.append(STATUTE_DIR)
    out, seen = [], set()
    for p in cand:
        p = os.path.abspath(os.path.expanduser(p.strip()))
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def existing_statute_dirs() -> list[str]:
    return [d for d in statute_dirs() if os.path.isdir(d)]


def presets() -> list[dict]:
    """材料目录快捷按钮。

    没写配置文件时退回仓库自带的示例材料，保证 clone 下来就能点开跑一遍。
    配置里的相对路径按仓库根目录解析；目录已失效的条目直接跳过。
    """
    sample = os.path.join(SAMPLES, "materials")
    p = presets_path()
    if not os.path.isfile(p):
        return [{"path": sample, "label": "示例材料（自带）"}] if os.path.isdir(sample) else []
    try:
        with open(p, encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return [{"path": sample, "label": "示例材料（自带）"}] if os.path.isdir(sample) else []
    items = raw.get("presets", []) if isinstance(raw, dict) else raw
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        path = str(it.get("path", "")).strip()
        if not path:
            continue
        path = os.path.expandvars(os.path.expanduser(path))
        if not os.path.isabs(path):
            path = os.path.join(HERE, path)
        if not os.path.isdir(path):
            continue
        out.append({"path": os.path.abspath(path),
                    "label": str(it.get("label") or os.path.basename(path.rstrip("/\\")))})
    return out


def ensure_dirs() -> None:
    for d in (DATA, OUT, STATUTE_DIR, UPLOADS):
        os.makedirs(d, exist_ok=True)
