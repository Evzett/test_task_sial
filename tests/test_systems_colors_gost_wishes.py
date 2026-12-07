# -*- coding: utf-8 -*-
"""
Регрессионные тесты по итогам аудита (декабрь 2026):
  1. Смена систем (КП50 -> КП50К/КП45/КП40, КПТ74 -> СТ71/СТ65/ST62/КПТ60/КПТ78/КП45/КП40):
     каждый профиль в заявке принадлежит выбранной системе, нет «тихих» подстановок из КПТ74.
  2. Смена заполнения 24/32/40 мм: правильный штапик для каждой системы, предупреждение,
     если штапика под толщину нет, или толщина вне диапазона системы.
  3. Цвета: точный перечень RAL Classic, стандартные покрытия СИАЛ, несуществующие коды и выдумки.
  4. ГОСТ-фильтр: все не-алюминиевые ГОСТы, конфликты признаков, отсутствие ложных срабатываний.
  5. Пожелания пользователя и их конфликты с системой -> компромисс по умолчанию + уведомление.
"""
import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sial_core import NoticeCollector, normalize_order_with_notices, run  # noqa: E402
from sial_core import catalog as KB  # noqa: E402
from sial_core import systems as SYS  # noqa: E402
from sial_core.gost_filter import detect_non_aluminum_reason, gost_conflict  # noqa: E402
from reference_1797 import REF, key as ref_key  # noqa: E402
import scenario_matrix as SM  # noqa: E402

BASE = json.loads((ROOT / "input" / "order_1797.json").read_text(encoding="utf-8"))


def _codes(c):
    return {n.code for n in c.notices.items}


def _order(vs="КП50", ds="КПТ74", glass="40 мм", **kw):
    o = copy.deepcopy(BASE)
    o.update(vitrage_system=f"СИАЛ {vs}", door_system=f"СИАЛ {ds}", glass=glass, **kw)
    return o


# ------------------------------------------------------------------ 1–2. системы × заполнение
@pytest.mark.parametrize("vs,ds", SM.PAIRS)
@pytest.mark.parametrize("glass", SM.GLASSES)
def test_matrix_invariants(vs, ds, glass):
    r = SM.check(vs, ds, glass)
    assert r["problems"] == [], r["problems"]


def test_reference_untouched_by_system_refactor():
    c, spec, _ = run(copy.deepcopy(BASE))
    ok = sum(1 for s in spec if REF.get(ref_key(s)) and abs(s["qty"] - REF[ref_key(s)]) / REF[ref_key(s)] < 0.005)
    assert ok == 55 and len(spec) == 55
    assert "ESTIMATED_GEOMETRY" not in _codes(c)


@pytest.mark.parametrize("ds,thick,bead", [
    ("КПТ74", 24, "КП4586"), ("КПТ74", 32, "КПС266"), ("КПТ74", 40, "КП45416"),
    ("КПТ60", 24, "КП45419"), ("КПТ60", 32, "КП45505"), ("КПТ60", 40, "КПС190"),
    ("СТ71", 24, "КПС1512"), ("СТ71", 32, "КПС1427"), ("СТ71", 40, "КПС1428"),
    ("СТ65", 24, "КПС1509"), ("СТ65", 32, "КПС1431"), ("СТ65", 40, "КПС1430"),
    ("ST62", 24, "КПС1385- 1"), ("ST62", 32, "КПС1367- 1"), ("ST62", 40, "КПС1364- 1"),
    ("КП45", 24, "КП4537"), ("КП40", 24, "КПС341"),
])
def test_door_bead_by_system_and_thickness(ds, thick, bead):
    assert SYS.pick_bead(SYS.DOOR_SYSTEMS[ds]["beads"], thick) == (bead, thick, True)


def test_bead_names_in_catalog_match_thickness_tables():
    """Штапик из таблицы систем действительно описан в каталоге как штапик под эту толщину."""
    idx = KB._catalog_index()
    for code, cfg in SYS.DOOR_SYSTEMS.items():
        for t, art in cfg["beads"].items():
            rec = idx.get(KB._art_key(art))
            assert rec is not None, f"{code}: {art} нет в каталоге"
            assert "штапик" in rec["purpose"].lower(), f"{code}: {art} — не штапик ({rec['purpose']})"
            if code not in ("КПТ78",):
                assert str(t) in rec["purpose"], f"{code}: {art} не упоминает {t} мм ({rec['purpose']})"


def test_every_role_article_exists_in_catalog_and_belongs_to_system():
    idx = KB._catalog_index()
    for table in (SYS.VITRAGE_SYSTEMS, SYS.DOOR_SYSTEMS):
        for code, cfg in table.items():
            if cfg.get("verified"):
                continue
            for role, art in cfg["roles"].items():
                if art is None:
                    continue
                rec = idx.get(KB._art_key(art))
                assert rec is not None, f"{code}/{role}: {art} нет в каталоге"
                owners = SYS.norm_sys_list(rec["systems"])
                assert code in owners or KB._art_key(art).startswith(code), f"{code}/{role}: {art} из {owners}"


def test_cold_vitrage_has_no_thermal_parts_and_uses_bead():
    c, spec, _ = run(_order("КП45", "КП45", "4х16х4"))
    arts = {s["art"] for s in spec}
    assert not any(a.startswith("Т50-") for a in arts)
    assert "КПС 917" not in arts and "КП45309" not in arts
    assert "КП4537" in arts and "COLD_SYSTEM" in _codes(c)


def test_missing_profile_role_is_reported_not_substituted():
    c, spec, _ = run(_order("КП50", "ST62", "24 мм"))
    arts = {s["art"] for s in spec}
    assert "КП4599" not in arts                          # притвор КПТ74 не подставляется в ST62
    assert "MISSING_PROFILE" in _codes(c)


def test_kpt74_only_accessories_dropped_with_notice_for_other_doors():
    c, spec, _ = run(_order("КП50К", "СТ71", "40 мм"))
    arts = {s["art"] for s in spec}
    assert "КПП 12" not in arts and "КПУ-06" not in arts
    assert "КПУ-263E" in arts                            # уплотнитель притвора дверей СТ71
    assert {"MISSING_ACCESSORY", "CATALOG_ACCESSORIES_RESOLVED"} <= _codes(c)


def test_no_duplicate_rows_after_accessory_substitution():
    for vs, ds in SM.PAIRS:
        _, spec, _ = run(_order(vs, ds, "24 мм"))
        keys = [(s["art"] or s["name"], s["color"], s["unit"]) for s in spec]
        assert len(keys) == len(set(keys)), f"{vs}+{ds}: дубли строк"


def test_glass_out_of_range_and_unknown_system_compromise():
    c, spec, _ = run(_order("КП45", "КП45", "40 мм"))
    assert {"INCOMPATIBLE_GLAZING", "BEAD_APPROX"} <= _codes(c) and len(spec) > 20
    c2, _, _ = run(_order("КП65", "КПТ86", "40 мм"))
    msgs = " ".join(n.message for n in c2.notices.items)
    assert "UNVERIFIED_SYSTEM" in _codes(c2) and "для окон/створок" in msgs


@pytest.mark.parametrize("raw,code", [
    ("СИАЛ КП50К", "КП50К"), ("сиал кп 50к", "КП50К"), ("KP50K", "КП50К"), ("CT71", "СТ71"),
    ("СИАЛ СТ 71", "СТ71"), ("ST62", "ST62"), ("st 62", "ST62"), ("КПТ-74", "КПТ74"), ("", ""),
])
def test_system_name_normalization(raw, code):
    assert SYS.norm_sys(raw) == code


@pytest.mark.parametrize("raw,thick,short", [
    ("СПД 40", 40, "СПД 40 мм"), ("СП2 32", 32, "СПД 32 мм"), ("4-16-4", 24, "СПО 24 мм"),
    ("4М1-16Ar-И4", 24, "СПО 24 мм"), ("4М1-14Ar-4М1-14Ar-И4", 40, "СПД 40 мм"),
    ("СП3 4-12-4-12-4-12-4", 52, "СП3 52 мм"), ("Стекло 6 мм", 6, "Стекло 6 мм"),
    ("Сэндвич-панель 24 мм", 24, "Сэндвич 24 мм"), ("4/16/4", 24, "СПО 24 мм"),
])
def test_glass_formula_variants(raw, thick, short):
    g = KB.parse_glass({"glass": raw})
    assert (g["thick"], g["short"]) == (thick, short)


# ------------------------------------------------------------------ 3. цвета
@pytest.mark.parametrize("color,ok", [
    ("Белый", True), ("белый матовый", True), ("Графитовый", True), ("Чёрный муар", True),
    ("Анодированное серебро", True), ("Под дерево (золотой дуб)", True),
    ("RAL 7024", True), ("ral7024", True), ("рал 9016", True), ("RAL Classic 3020", True), ("7024", True),
    ("RAL 1008", False), ("RAL 7007", False), ("RAL 9999", False), ("RAL 6023", False),
    ("серо-буро-малиновый", False), ("небелый", False), ("Не белый, а розовый", False), ("", False),
])
def test_color_validation(color, ok):
    nc = NoticeCollector()
    assert KB.validate_color(color, notices=nc) is ok
    assert ("UNVERIFIED_COLOR" in {n.code for n in nc.items}) is (not ok)


def test_ral_classic_list_is_complete_size():
    # 213 цветов до 2020 г. + RAL 2017, 6039, 7048 (добавлены в 2020) = 216
    assert len(KB._RAL_CLASSIC) == 216
    assert {2017, 6039, 7048, 9016, 7024, 9006} <= KB._RAL_CLASSIC
    assert not ({1008, 1010, 3006, 5006, 6023, 7007, 7014, 8005, 9008} & KB._RAL_CLASSIC)


def test_unknown_color_still_calculates_and_keeps_label():
    c, spec, _ = run(_order(color="серо-буро-малиновый"))
    assert "UNVERIFIED_COLOR" in _codes(c)
    assert any(s["color"] == "серо-буро-малиновый" for s in spec)
    assert len(spec) == 55


def test_per_product_ral_color_splits_profile_rows():
    o = _order()
    o["products"][0]["color"] = "RAL 7024"
    o["products"][1]["color"] = "RAL 7007"           # несуществующий код — предупреждение по марке
    c, spec, _ = run(o)
    cols = {s["color"] for s in spec if s["art"] == "КП45551"}
    assert {"RAL 7024", "RAL 7007"} <= cols
    assert any(n.code == "UNVERIFIED_COLOR" and n.mark == "В-1" for n in c.notices.items)


# ------------------------------------------------------------------ 4. ГОСТ
@pytest.mark.parametrize("item,excluded", [
    ({"mark": "Дп-1", "name": "ДПС 01 2100 950 EI30"}, True),
    ({"mark": "Д-10", "name": "Дверь алюминиевая EI30 ГОСТ 23747"}, True),
    ({"mark": "Д-11", "name": "Дверь ГОСТ Р 53307"}, True),
    ({"mark": "Д-3", "gost": "ГОСТ 475-2016", "name": "ДВ 2 Г 2100х1500"}, True),
    ({"mark": "Д-3б", "name": "Дверь деревянная внутренняя"}, True),
    ({"mark": "Д-3в", "name": "ДГ 21-9"}, True),
    ({"mark": "О-3", "name": "ОДО ГОСТ 11214"}, True),
    ({"mark": "О-4", "name": "Окно ГОСТ 24700"}, True),
    ({"mark": "О-2", "name": "Окно деревоалюминиевое ГОСТ 25097"}, True),
    ({"mark": "Д-4", "name": "Дверь стальная ДСН ГОСТ 31173"}, True),
    ({"mark": "Д-4б", "name": "Металлическая дверь в тех. помещение"}, True),
    ({"mark": "Д-13", "name": "Дверь алюминиевая", "gost": "ГОСТ 31173"}, True),
    ({"mark": "О-1", "name": "Окно ПВХ ГОСТ 30674"}, True),
    ({"mark": "О-1б", "name": "Пластиковое окно"}, True),
    ({"mark": "Д-6", "name": "ДПВ ГОСТ 30970"}, True),
    ({"mark": "В-5", "name": "Ворота секционные ГОСТ 31174"}, True),
    ({"mark": "Л-1", "name": "Люк ревизионный"}, True),
    ({"mark": "Д-12", "name": "Цельностеклянная дверь"}, True),
    ({"mark": "В-1", "gost": "ГОСТ 21519-2022", "name": "ОАК СПД Фр 2740x5000"}, False),
    ({"mark": "Д-1", "gost": "ГОСТ 21519-2022", "name": "ДАН Г Оп Бпр Р"}, False),
    ({"mark": "Д-7", "name": "ДАН 21-15 ГОСТ 23747", "note": "стальной порог"}, False),
    ({"mark": "Д-8", "name": "Дверь алюминиевая", "note": "металлический доводчик"}, False),
    ({"mark": "Д-14", "name": "Дверь наружная", "note": "пластиковая ручка"}, False),
    ({"mark": "Д-15", "name": "Дверь входная", "note": "ручка из массива дуба"}, False),
    ({"mark": "Д-2", "name": "Дверь двупольная", "system": "СИАЛ КПТ74"}, False),
])
def test_gost_filter_cases(item, excluded):
    assert (detect_non_aluminum_reason(item) is not None) is excluded


def test_gost_conflict_kept_with_warning():
    it = {"mark": "Д-8б", "name": "Дверь алюминиевая ГОСТ 23747", "note": "дверь стальная в тамбуре"}
    assert detect_non_aluminum_reason(it) is None and gost_conflict(it)
    o, nc = normalize_order_with_notices({"products": [dict(it, kind="door", W=1000, H=2100)]})
    assert o["products"] and "GOST_CONFLICT" in {n.code for n in nc.items}


def test_plain_aluminum_door_has_no_conflict():
    assert gost_conflict({"mark": "Д-1", "name": "Дверь алюминиевая ДАН 21-10"}) is None


def test_system_field_does_not_rescue_wooden_door():
    """Веб-сервис ставит system=СИАЛ КПТ74 всем изделиям — это не должно спасать деревянную дверь."""
    assert detect_non_aluminum_reason({"mark": "Д-3", "gost": "ГОСТ 475-2016", "system": "СИАЛ КПТ74"})


# ------------------------------------------------------------------ 5. пожелания и компромиссы
def _norm(products, **order):
    o, nc = normalize_order_with_notices(dict(order, products=products))
    return o, {n.code for n in nc.items}


def test_lazy_side_on_single_leaf_ignored_with_notice():
    o, codes = _norm([{"mark": "Д-1", "kind": "door", "W": 950, "H": 2100, "parts": [950], "lazy_side": "справа"}])
    assert "lazy_side" not in o["products"][0] and "LAZY_SIDE_IGNORED" in codes


def test_lazy_side_on_wider_leaf_kept_but_warned():
    o, codes = _norm([{"mark": "Д-2", "kind": "door", "W": 1530, "H": 2100, "parts": [1030, 500], "lazy_side": "left"}])
    assert o["products"][0]["lazy_side"] == "left" and "LAZY_SIDE_WIDER" in codes


def test_double_leaf_sum_mismatch_scaled_to_width():
    o, codes = _norm([{"mark": "Д-2", "kind": "door", "W": 1530, "H": 2100, "parts": [500, 900]}])
    assert sum(o["products"][0]["parts"]) == 1530 and "GEOMETRY_MISMATCH" in codes


def test_three_leaves_become_double_door():
    o, codes = _norm([{"mark": "Д-3", "kind": "door", "W": 1800, "H": 2100, "parts": [600, 600, 600]}])
    assert o["products"][0]["parts"] == [900, 900] and "UNSUPPORTED_LEAF_COUNT" in codes


def test_inward_opening_and_tall_door_warned():
    o, codes = _norm([{"mark": "Д-4", "kind": "door", "W": 1000, "H": 2900, "parts": [1000], "opening": "внутрь"}])
    assert {"UNSUPPORTED_OPENING", "OVERSIZED_LEAF_HEIGHT"} <= codes


@pytest.mark.parametrize("val,exp", [("sandwich", "sandwich"), ("сэндвич", "sandwich"), ("Сендвич-панель", "sandwich"),
                                     (True, "sandwich"), ("same", "same"), ("стекло", "same"), (None, "same")])
def test_bottom_fill_wish_normalized(val, exp):
    o, _ = _norm([{"mark": "Д-1", "kind": "door", "W": 1000, "H": 2100, "parts": [1000]}], bottom_fill=val)
    assert o["bottom_fill"] == exp


def test_sandwich_wish_on_one_door_only():
    o = _order()
    o["products"][2]["bottom_fill"] = "сэндвич"     # только Д-1 (2 шт.)
    c, spec, _ = run(o)
    assert 0 < c.d["S_sandwich"] < 2.0
    assert abs(c.d["S_glass"] + c.d["S_sandwich"] - 29.574) < 0.05


# ------------------------------------------------------------------ 6. детерминированные пожелания (демо и страховка ИИ)
from sial_core.wishes import apply_wishes  # noqa: E402


def _wish(text):
    o, nc = apply_wishes(copy.deepcopy(BASE), text)
    return o, {n.code for n in nc.items}, {p["mark"]: p for p in o["products"]}


def test_wish_colors_by_mark_and_kind():
    _, codes, p = _wish("В-1 в RAL 7024, а Д-1 цвет антрацит")
    assert p["В-1"]["color"] == "RAL 7024" and p["Д-1"]["color"] == "Антрацит" and "color" not in p["В-2"]
    _, _, p = _wish("все витражи RAL 9016, двери чёрные")
    assert p["В-1"]["color"] == p["В-2"]["color"] == "RAL 9016"
    assert p["Д-1"]["color"] == "Чёрные" and p["Д-2"]["color"] == "Чёрные"


def test_wish_unknown_color_goes_through_validator():
    o, _, p = _wish("серо-буро-малиновый цвет для В-2")
    assert p["В-2"]["color"] == "Серо-буро-малиновый"
    c, _, _ = run(o)
    assert any(n.code == "UNVERIFIED_COLOR" and n.mark == "В-2" for n in c.notices.items)


def test_wish_sandwich_lazy_inherit_marks():
    _, _, p = _wish("Д-1 и Д-2 цвет графит, пассивная створка слева. Сэндвич внизу Д-2")
    assert p["Д-2"]["lazy_side"] == "left" and p["Д-2"]["bottom_fill"] == "sandwich"
    assert p["Д-1"]["lazy_side"] == "left"        # однопольная — валидатор потом снимет с уведомлением
    o, _, _ = _wish("во всех дверях низ сэндвич")
    assert all(x.get("bottom_fill") == "sandwich" for x in o["products"])


def test_wish_exclude_qty_glass_opening():
    o, codes, p = _wish("исключить Д-1. Д-2 — 3 шт. Стеклопакет 4х16х4. Открывание внутрь у Д-2")
    assert "Д-1" not in p and any(e["mark"] == "Д-1" for e in o["excluded"])
    assert p["Д-2"]["qty"] == 3 and p["Д-2"]["opening"] == "inward"
    assert KB.parse_glass(o)["thick"] == 24 and "WISH_APPLIED" in codes


def test_wish_unknown_mark_and_unparsed_are_reported():
    _, codes, _ = _wish("В-7 в RAL 3020. Сделайте красиво и подешевле")
    assert {"WISH_UNKNOWN_MARK", "WISH_UNPARSED"} <= codes
    o, codes, _ = _wish("")
    assert codes == set()


def test_api_demo_applies_wishes():
    from fastapi.testclient import TestClient
    import app as web_app
    r = TestClient(web_app.app).post("/api/calculate", data={
        "demo_mode": "true", "custom_prompt": "В-1 в RAL 7024. Сэндвич внизу Д-2. Исключить В-9",
    })
    assert r.status_code == 200
    codes = {n["code"] for n in r.json()["notices"]}
    assert {"WISH_APPLIED", "WISH_UNKNOWN_MARK"} <= codes
    assert any(s["color"] == "RAL 7024" for s in r.json()["spec"])


def test_wish_vitrage_embedded_doors_and_mixed_clause():
    _, _, p = _wish("В-1 пассивная створка справа")
    assert all(b["door"]["lazy_side"] == "right" for b in p["В-1"]["bays"] if "door" in b)
    _, _, p = _wish("Д-2 сэндвич и цвет белый")
    assert p["Д-2"]["bottom_fill"] == "sandwich" and p["Д-2"]["color"] == "Белый"
    _, _, p = _wish("Д-2 сэндвич, цвет RAL 7016")
    assert p["Д-2"]["color"] == "RAL 7016"


def test_wish_vitrage_embedded_doors_and_mixed_clause():
    _, _, p = _wish("В-1 пассивная створка справа")
    assert all(b["door"]["lazy_side"] == "right" for b in p["В-1"]["bays"] if "door" in b)
    _, _, p = _wish("Д-2 сэндвич и цвет белый")
    assert p["Д-2"]["bottom_fill"] == "sandwich" and p["Д-2"]["color"] == "Белый"
    _, _, p = _wish("Д-2 сэндвич, цвет RAL 7016")
    assert p["Д-2"]["color"] == "RAL 7016"


def test_skill_offline_kb_has_no_invented_articles():
    """Офлайн-база скилла: каждый артикул — из каталога СИАЛ или из эталонной выгрузки инженера 1797."""
    import importlib.util, json as _j, re as _re
    from pathlib import Path as _P
    from sial_core import catalog as _C
    root = _P(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("bk", root / "skill" / "sial-aluminum-calc" / "scripts" / "bootstrap_kb.py")
    bk = importlib.util.module_from_spec(spec); spec.loader.exec_module(bk)
    norm = lambda a: _re.sub(r"\s*\(\d+\)$", "", a).replace(" ", "")
    cat_p = {norm(r["art"]): r for r in _j.load(open(root / "knowledge_base" / "catalog_profiles.json", encoding="utf-8"))}
    cat_a = {norm(r["art"]) for r in _j.load(open(root / "knowledge_base" / "catalog_accessories.json", encoding="utf-8"))}
    ref = {norm(a) for a in _C.PROFILES} | {norm(r[0]) for r in _C.ACCESSORIES}
    for r in bk.CORE_PROFILES:
        k = norm(r["art"])
        assert (k in cat_p) == (r["source"] == "catalog"), r
        if r["source"] == "catalog":
            assert r["mass_kgm"] == cat_p[k]["mass_kgm"], r
        else:
            assert k in ref, r
    for r in bk.CORE_ACCESSORIES:
        k = norm(r["art"])
        assert k in (cat_a if r["source"] == "catalog" else ref), r


def test_api_glass_info_follows_selected_systems():
    """Шапка результата не показывает КПТ74-штапик и Т50 для холодной КП45 + СТ71."""
    from fastapi.testclient import TestClient
    import app as _app
    d = TestClient(_app.app).post("/api/calculate", data={
        "demo_mode": "true", "vitrage_system": "СИАЛ КП45", "door_system": "СИАЛ СТ71", "glass": "4х16х4 (24мм)"}).json()
    gi = d["glass_info"]
    assert "КП4586" not in gi["bead"] and "КП4537" in gi["bead"] and "КПС1512" in gi["bead"]
    assert gi["thermo"].startswith("нет")
    d = TestClient(_app.app).post("/api/calculate", data={"demo_mode": "true"}).json()
    assert d["glass_info"]["bead"] == "КП45416" and d["glass_info"]["thermo"] == "Т50-09"
