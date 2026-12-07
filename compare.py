# -*- coding: utf-8 -*-
"""Сравнение результата движка с эталоном конструктора."""
import json, sys
import engine
from reference_1797 import REF, key

src = sys.argv[1] if len(sys.argv) > 1 else "input/order_1797.json"
c, spec, cut = engine.run(json.load(open(src, encoding="utf-8")))


def compare(spec):
    rows = []
    for r in spec:
        k = key(r)
        ref = REF.get(k)
        dev = None if ref in (None, 0) else (r["qty"] - ref) / ref * 100
        rows.append((k, r["name"], r["unit"], r["qty"], ref, dev))
    return rows


if __name__ == "__main__":
    for k in ["L_facade_glass_perim", "L_door_glass_perim", "L_door_rebates", "L_pressure_plate",
              "L_runs_and_leaves", "S_glass", "L_leaf_bottoms"]:
        print(k, round(c.d[k], 3))
    rows = compare(spec)
    exact = 0
    for k, n, u, q, ref, dev in rows:
        flag = "OK" if dev is not None and abs(dev) < 0.5 else "<<"
        exact += flag == "OK"
        print(f"{k[:30]:30s} {q:>9} {ref!s:>9} {'' if dev is None else round(dev, 1):>6} {flag}")
    print(f"\nСовпало (откл. < 0.5%): {exact} из {len(rows)}")
