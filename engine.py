# -*- coding: utf-8 -*-
"""Обратно-совместимый фасад расчётного движка СИАЛ -> sial_core."""
import json
import sys

from sial_core.calculator import Calc, F, G, run
from sial_core.gost_filter import EXCL_RULES as _EXCL_RULES, detect_non_aluminum_reason
from sial_core.nesting import nest
from sial_core.validator import _num, normalize_order, normalize_order_with_notices

__all__ = [
    "Calc",
    "F",
    "G",
    "_EXCL_RULES",
    "_num",
    "detect_non_aluminum_reason",
    "nest",
    "normalize_order",
    "normalize_order_with_notices",
    "run",
]


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else "input/order_1797.json"
    order = json.load(open(src, encoding="utf-8"))
    c, spec, cutting = run(order)
    for k, v in sorted(c.d.items()):
        print(f"{k:24s} {v:10.2f}")
    print()
    for r in spec:
        print(f"{r['art']:30s} {r['name'][:32]:32s} {r['qty']:>9} {r['unit']:7s} {r.get('bars') or '':>3} {r.get('net') or ''}")
