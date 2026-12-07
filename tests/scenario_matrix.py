# -*- coding: utf-8 -*-
"""
Независимая матрица сценариев расчёта (не повторяет юнит-тесты, проверяет инварианты):
  * каждый профиль в заявке принадлежит выбранной системе витража/двери по каталогу СИАЛ;
  * нет профилей с нулевой массой и нет пустых/отрицательных количеств;
  * в холодных системах нет термовставок Т50 и прижимов;
  * при толщине вне диапазона системы — предупреждение INCOMPATIBLE_GLAZING;
  * для систем без эталона — предупреждение ESTIMATED_GEOMETRY.
Запуск:  python tests/scenario_matrix.py   (печатает отчёт и пишет tests/SCENARIO_MATRIX_REPORT.md)
"""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sial_core import run  # noqa: E402
from sial_core import catalog as KB  # noqa: E402
from sial_core import systems as SYS  # noqa: E402

BASE = json.loads((ROOT / "input" / "order_1797.json").read_text(encoding="utf-8"))
IDX = KB._catalog_index()
GENERIC_PROFILE_PREFIX = ("Т50-",)  # термовставки Т50 — общие для КП50/КП50К

PAIRS = [
    ("КП50", "КПТ74"), ("КП50К", "СТ71"), ("КП45", "КП45"), ("КП40", "КПТ60"),
    ("КП50", "ST62"), ("КП50К", "КПТ60"), ("КП50", "СТ65"), ("КП40", "КП40"),
    ("КП50", "КПТ78"), ("КП45", "КПТ74"),
]
GLASSES = ["4х16х4 (24мм)", "4х10х4х10х4 (32мм)", "СПД 40 мм (4х14х4х14х4)"]


def profile_owner_ok(art: str, allowed: set) -> bool:
    if art.startswith(GENERIC_PROFILE_PREFIX):
        return True
    rec = IDX.get(KB._art_key(art)) or IDX.get(KB._art_key(art.split("(")[0]))
    if rec is None:
        return False
    return bool(SYS.norm_sys_list(rec["systems"]) & allowed) or any(
        KB._art_key(art).startswith(s) for s in allowed
    )


def check(vs: str, ds: str, glass: str) -> dict:
    o = copy.deepcopy(BASE)
    o["vitrage_system"], o["door_system"], o["glass"] = f"СИАЛ {vs}", f"СИАЛ {ds}", glass
    c, spec, _ = run(o)
    codes = [n.code for n in c.notices.items]
    problems = []
    allowed = {vs, ds}
    for s in spec:
        if s.get("unit") == "пог.м.":
            if s.get("mass") is not None and s["mass"] <= 0:
                problems.append(f"нулевая масса {s['art']}")
            if s.get("bars") is not None and not profile_owner_ok(s["art"], allowed):
                problems.append(f"профиль чужой системы {s['art']} «{s['name']}»")
        if not s["qty"] or s["qty"] <= 0:
            problems.append(f"пустое кол-во {s['art']}")
    cold = not SYS.VITRAGE_SYSTEMS[vs]["thermal"]
    if cold and any(s["art"].startswith("Т50-") or s["art"].replace(" ", "") == "КПС917" for s in spec):
        problems.append("в холодной системе есть Т50/прижим")
    gi = KB.parse_glass(o)
    lo_v, hi_v = SYS.VITRAGE_SYSTEMS[vs]["glazing"]
    lo_d, hi_d = SYS.DOOR_SYSTEMS[ds]["glazing"]
    out_of_range = not (lo_v <= gi["thick"] <= hi_v and lo_d <= gi["thick"] <= hi_d)
    if out_of_range and "INCOMPATIBLE_GLAZING" not in codes:
        problems.append("нет предупреждения о несовместимой толщине")
    if (vs, ds) != ("КП50", "КПТ74") and "ESTIMATED_GEOMETRY" not in codes:
        problems.append("нет предупреждения о несверенной геометрии")
    return {"vs": vs, "ds": ds, "glass": gi["thick"], "positions": len(spec),
            "S_glass": round(c.d["S_glass"], 2), "codes": sorted(set(codes)), "problems": problems,
            "beads": [s["art"] for s in spec if "штапик" in s["name"].lower()]}


def main() -> int:
    rows, bad = [], 0
    for vs, ds in PAIRS:
        for g in GLASSES:
            r = check(vs, ds, g)
            rows.append(r)
            bad += bool(r["problems"])
            flag = "OK " if not r["problems"] else "ERR"
            print(f"{flag} {vs:6} + {ds:6} {r['glass']:>2} мм | поз.{r['positions']:>3} | стекло {r['S_glass']:>6} м² | "
                  f"штапики {r['beads']} | {', '.join(r['codes'])}")
            for p in r["problems"]:
                print("      !!", p)
    md = ["# Матрица сценариев: системы × заполнение", "",
          "| Витраж | Двери | Стекло, мм | Позиций | Стекло, м² | Штапики | Уведомления | Проблемы |",
          "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['vs']} | {r['ds']} | {r['glass']} | {r['positions']} | {r['S_glass']} | "
                  f"{', '.join(r['beads'])} | {', '.join(r['codes'])} | {'; '.join(r['problems']) or '—'} |")
    md += ["", f"Итого: {len(rows)} сценариев, с проблемами: {bad}."]
    (ROOT / "tests" / "SCENARIO_MATRIX_REPORT.md").write_text("\n".join(md), encoding="utf-8")
    print(f"\nИтого {len(rows)} сценариев, с проблемами: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
