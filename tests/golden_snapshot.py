# -*- coding: utf-8 -*-
"""Golden-снимки расчёта: точные длины резов, стеклопакеты, счётчики и спецификация.

Эталон инженера (reference_1797.REF) задан в целых хлыстах и не видит ошибку в вычете на
десятки миллиметров. Снимок фиксирует каждую длину реза и размер стекла, поэтому любая
правка формул ловится тестом. Перегенерация — только осознанно:
    python tests/golden_snapshot.py --write
"""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from sial_core import calculator as K  # noqa: E402

GOLDEN = Path(__file__).resolve().parent / "golden"
BASE = json.load(open(ROOT / "input" / "order_1797.json", encoding="utf-8"))


def _variant(vit, door, glass, **extra):
    o = copy.deepcopy(BASE)
    o["glass"] = glass
    for p in o["products"]:
        p["system"] = door if p["kind"] == "door" else vit
        for b in p.get("bays") or []:
            if b.get("door"):
                b["door"]["system"] = door
    o.update(extra)
    return o


def _qty(k):
    o = copy.deepcopy(BASE)
    for p in o["products"]:
        p["qty"] = p["qty"] * k
    return o


SCENARIOS = {
    "1797_kp50_kpt74_40": lambda: copy.deepcopy(BASE),
    "1797_qty_x3": lambda: _qty(3),
    "kp50_kpt74_32_ral7024_sandwich": lambda: _variant("СИАЛ КП50", "СИАЛ КПТ74", "СПД 32 мм (4х10х4х10х4)",
                                                       color="RAL 7024", bottom_fill="sandwich"),
    "kp50k_st71_32": lambda: _variant("СИАЛ КП50К", "СИАЛ СТ71", "СПД 32 мм (4х10х4х10х4)"),
    "kp50_st65_40": lambda: _variant("СИАЛ КП50", "СИАЛ СТ65", "СПД 40 мм"),
    "kp50k_st62_40": lambda: _variant("СИАЛ КП50К", "СИАЛ ST62", "СПД 40 мм"),
    "kp50_kpt78_52": lambda: _variant("СИАЛ КП50", "СИАЛ КПТ78", "СП3 52 мм"),
    "kp45_kp45_24": lambda: _variant("СИАЛ КП45", "СИАЛ КП45", "СПО 24 мм (4х16х4)"),
    "kp40_kp40_6": lambda: _variant("СИАЛ КП40", "СИАЛ КП40", "Стекло 6 мм"),
    "kp40_kpt60_40_sandwich": lambda: _variant("СИАЛ КП40", "СИАЛ КПТ60", "СПД 40 мм", bottom_fill="sandwich"),
}


def snapshot(order):
    c, spec, cut = K.run(order)
    return {
        "cutting": {art: [sorted(b["cuts"]) for b in bars] for art, bars in sorted(cut.items())},
        "glass": sorted([json.dumps(g, ensure_ascii=False, sort_keys=True) for g in c.glass]),
        "counters": {k: round(v, 3) for k, v in sorted(c.d.items()) if isinstance(v, (int, float))},
        "spec": sorted([[s["art"] or s["name"], s["color"] or "", s["qty"], s["unit"], s.get("bars"),
                         s.get("mass"), s.get("net"), s.get("waste"), s.get("name") or ""] for s in spec], key=str),
        "systems_geom": {k: v for k, v in sorted(c.G.items())},
        "notices": sorted({n["code"] for n in c.notices.to_dicts()}),
    }


if __name__ == "__main__":
    if "--write" in sys.argv:
        GOLDEN.mkdir(exist_ok=True)
        for name, fn in SCENARIOS.items():
            (GOLDEN / f"{name}.json").write_text(json.dumps(snapshot(fn()), ensure_ascii=False, indent=1), encoding="utf-8")
            print("written", name)
