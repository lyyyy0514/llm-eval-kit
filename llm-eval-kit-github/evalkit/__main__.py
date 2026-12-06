# -*- coding: utf-8 -*-
"""python -m evalkit  →  直接启动网页控制台"""
import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main(["serve"] + sys.argv[1:]))
