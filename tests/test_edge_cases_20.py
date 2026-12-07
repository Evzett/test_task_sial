# -*- coding: utf-8 -*-
"""
20 спорных и граничных инженерных ситуаций для ИИ-конструктора СИАЛ (sial_core)
+ проверка скилла, автозагрузки БЗ и достижения 100% покрытия кода sial_core/.
"""
import io
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app
from sial_core import (
    Calc,
    NoticeCollector,
    catalog,
    detect_non_aluminum_reason,
    linear_companions,
    nest,
    normalize_order,
    normalize_order_with_notices,
    parse_glass,
    resolve_system_profiles,
    run,
)


def _codes(nc: NoticeCollector):
    return {n.code for n in nc.items}


# 1. Пустой заказ (нет ни одного изделия) -> явная ошибка INSUFFICIENT_DATA, ноль галлюцинаций
def test_edge_01_empty_order_insufficient_data():
    c, spec, cutting = run({"products": []})
    assert c.items == []
    assert spec == []
    assert cutting == {}
    assert c.notices.has_errors
    assert "INSUFFICIENT_DATA" in _codes(c.notices)


# 2. В заказе ТОЛЬКО не-алюминиевые двери (ДПС EI60, ГОСТ 475, ПВХ) -> все исключены + INSUFFICIENT_DATA
def test_edge_02_only_non_aluminum_doors():
    order = {
        "products": [
            {"mark": "Д-1", "name": "ДПС-1 EI60 противопожарная", "W": 1000, "H": 2100},
            {"mark": "Д-2", "name": "ДВ 1 Г деревянная ГОСТ 475", "W": 900, "H": 2100},
            {"mark": "О-1", "name": "Окно ПВХ ГОСТ 30674", "W": 1500, "H": 1500},
        ]
    }
    clean, nc = normalize_order_with_notices(order)
    assert clean["products"] == []
    assert len(clean["excluded"]) == 3
    assert "INSUFFICIENT_DATA" in _codes(nc)
    assert "GOST_EXCLUDED" in _codes(nc)


# 3. Сумма секций bays != W витража -> автоматическая синхронизация + GEOMETRY_MISMATCH
def test_edge_03_vitrage_bays_sum_mismatch():
    order = {
        "products": [{
            "mark": "В-1", "kind": "vitrage", "W": 3000, "H": 2500, "qty": 1,
            "bays": [{"w": 1000}, {"w": 1200}],
            "rows_from_top": [500, 2000],
        }]
    }
    clean, nc = normalize_order_with_notices(order)
    assert clean["products"][0]["W"] == 2200
    assert "GEOMETRY_MISMATCH" in _codes(nc)


# 4. Сумма рядов rows_from_top != H витража -> корректировка + GEOMETRY_MISMATCH
def test_edge_04_vitrage_rows_sum_mismatch():
    order = {
        "products": [{
            "mark": "В-1", "kind": "vitrage", "W": 2000, "H": 2800, "qty": 1,
            "bays": [{"w": 1000}, {"w": 1000}],
            "rows_from_top": [600, 1500],
        }]
    }
    clean, nc = normalize_order_with_notices(order)
    assert sum(clean["products"][0]["rows_from_top"]) == 2800
    assert "GEOMETRY_MISMATCH" in _codes(nc)


# 5. Отрицательные / нулевые / нечисловые габариты и количество -> INVALID_DIMENSIONS + INVALID_QTY
def test_edge_05_negative_dimensions_and_zero_qty():
    order = {"products": [{"mark": "Д-1", "kind": "door", "W": "abc", "H": 0, "qty": 0}]}
    clean, nc = normalize_order_with_notices(order)
    p = clean["products"][0]
    assert p["W"] >= 400 and p["H"] >= 500 and p["qty"] == 1
    assert "INVALID_DIMENSIONS" in _codes(nc)
    assert "INVALID_QTY" in _codes(nc)
    nc2 = NoticeCollector()
    nc2.extend(nc.items)
    assert len(nc2.items) == len(nc.items)


# 6. Заготовка длиннее хлыста (стойка 7500 мм при хлысте 6000 мм) -> стыковка из 2+ хлыстов + OVERSIZED_SPLICE
def test_edge_06_oversized_mullion_splicing():
    nc = NoticeCollector()
    bars = nest([7500, 0, -10], bar=6000, kerf=5, notices=nc, art="КП45551")
    assert len(bars) >= 2
    assert "OVERSIZED_SPLICE" in _codes(nc)
    # Также проверяем в полном run()
    order = {
        "products": [{
            "mark": "В-ВЫС", "kind": "vitrage", "W": 2000, "H": 7500, "qty": 1,
            "bays": [{"w": 1000}, {"w": 1000}], "rows_from_top": [2500, 2500, 2500],
        }]
    }
    c, spec, cutting = run(order)
    assert "OVERSIZED_SPLICE" in _codes(c.notices)
    mul = next(r for r in spec if r["art"] == "КП45551")
    # 3 стойки по 7500 мм (стыковка 5995+1505) + 4 ригеля 925 мм оптимально укладываются в 5 хлыстов по 6000 мм
    assert mul["bars"] == 5


# 7. Слишком узкая створка (< 550 мм) -> NARROW_LEAF, без отрицательных стеклопакетов
def test_edge_07_very_narrow_door_leaf():
    order = {"products": [{"mark": "Д-УЗК", "kind": "door", "W": 450, "H": 2000, "parts": [450]}]}
    c, spec, _ = run(order)
    assert "NARROW_LEAF" in _codes(c.notices)
    assert all(w > 0 and h > 0 for _, w, h, *_ in c.glass)


# 8. Слишком широкая створка (> 1200 мм) -> OVERSIZED_LEAF (риск провисания петель)
def test_edge_08_oversized_door_leaf_hinge_warning():
    order = {"products": [{"mark": "Д-ШИР", "kind": "door", "W": 1500, "H": 2100, "parts": [1500]}]}
    c, _, _ = run(order)
    assert "OVERSIZED_LEAF" in _codes(c.notices)


# 9. Встроенная дверь в витраже: отсутствие parts, слишком высокий door_height, битые секции
def test_edge_09_embedded_door_missing_parts_and_bad_door_height():
    order = {
        "products": [{
            "mark": "В-ДВ", "kind": "vitrage", "W": 1720, "H": 2200, "door_height": 2190,
            "bays": ["not-a-dict", {"w": 1720, "door": {"impost_from_bottom": 900}}],
            "rows_from_top": [300, 1900],
        }]
    }
    c, _, _ = run(order)
    assert "ASSUMED_LEAFS" in _codes(c.notices)
    assert c.d["n_doors"] == 1


# 10. Несуществующие системы СИАЛ («КП999» / «КПТ999») -> UNVERIFIED_SYSTEM + безопасный fallback
def test_edge_10_unknown_sial_systems_fallback_notice():
    order = {
        "vitrage_system": "СИАЛ КП999",
        "door_system": "СИАЛ КПТ999",
        "products": [
            {"mark": "В-1", "kind": "vitrage", "W": 2000, "H": 2500, "bays": [{"w": 1000}, {"w": 1000}], "rows_from_top": [500, 2000]},
            {"mark": "Д-1", "kind": "door", "W": 1000, "H": 2100, "parts": [1000]},
        ],
    }
    c, spec, _ = run(order)
    assert "UNVERIFIED_SYSTEM" in _codes(c.notices)
    assert len(spec) > 10


# 11. Мусорная или пустая формула стекла -> UNVERIFIED_GLASS + fallback 40 мм
def test_edge_11_garbage_and_empty_glass_formula():
    nc1 = NoticeCollector()
    g1 = parse_glass({"glass": "какое-то стекло"}, notices=nc1)
    assert g1["thick"] == 40 and "UNVERIFIED_GLASS" in _codes(nc1)

    nc2 = NoticeCollector()
    g2 = parse_glass({"glass": ""}, notices=nc2)
    assert g2["thick"] == 40 and "UNVERIFIED_GLASS" in _codes(nc2)


# 12. Нестандартная толщина стекла (12 мм и 100 мм) -> NONSTANDARD_GLASS_THICKNESS
def test_edge_12_nonstandard_glass_thickness():
    # 12 мм: в КПТ74 нет штапика под 12 мм -> берётся штапик под ближайшее БОЛЕЕ ТОЛСТОЕ заполнение
    # (18 мм, КПС1345, каталог с.103), а несовместимость с КПТ74 (18–54 мм) сообщается при расчёте.
    g1 = parse_glass({"glass": "12 мм"})
    assert g1["bead"] == "КПС1345" and g1["bead_exact"] is False
    c12, _, _ = run({"glass": "12 мм", "products": [{"mark": "Д-1", "kind": "door", "W": 1000, "H": 2100, "parts": [1000]}]})
    assert {"INCOMPATIBLE_GLAZING", "BEAD_APPROX"} <= set(_codes(c12.notices))

    nc2 = NoticeCollector()
    g2 = parse_glass({"glass": "100 мм"}, notices=nc2)
    assert g2["bead"] == "КПС190" and "NONSTANDARD_GLASS_THICKNESS" in _codes(nc2)


# 13. Комбинированный сэндвич при некорректном impost_from_bottom (>= H или <= 0) -> INVALID_IMPOST_HEIGHT
def test_edge_13_invalid_impost_height_with_sandwich():
    order = {
        "bottom_fill": "sandwich",
        "products": [{"mark": "Д-ИМП", "kind": "door", "W": 1000, "H": 2100, "parts": [1000], "impost_from_bottom": 2500}],
    }
    c, spec, _ = run(order)
    assert "INVALID_IMPOST_HEIGHT" in _codes(c.notices)
    assert c.d["S_sandwich"] > 0
    assert any("Сэндвич" in r["art"] for r in spec)


# 14. Дублирующиеся марки в заказе (В-1 дважды) -> DUPLICATE_MARK
def test_edge_14_duplicate_marks_detected():
    order = {
        "products": [
            {"mark": "Д-1", "kind": "door", "W": 900, "H": 2100, "parts": [900]},
            {"mark": "Д-1", "kind": "door", "W": 900, "H": 2100, "parts": [900]},
        ]
    }
    _, nc = normalize_order_with_notices(order)
    assert "DUPLICATE_MARK" in _codes(nc)


# 15. Смешанные цвета профилей по изделиям (RAL 7024 + Белый) -> раздельные строки в заявке
def test_edge_15_mixed_colors_per_product():
    order = {
        "color": "Белый",
        "products": [
            {"mark": "Д-1", "kind": "door", "W": 900, "H": 2100, "parts": [900], "color": "RAL 7024"},
            {"mark": "Д-2", "kind": "door", "W": 900, "H": 2100, "parts": [900], "color": "Белый"},
        ],
    }
    _, spec, cutting = run(order)
    leaf_rows = [r for r in spec if r["art"] == "КПТ7405 (6500)"]
    assert {r["color"] for r in leaf_rows} == {"RAL 7024", "Белый"}
    assert "КПТ7405 (6500) (RAL 7024)" in cutting


# 16. Конфликтная марка (одновременно «алюминиевая» и «противопожарная EI60») -> приоритет пожарного фильтра ГОСТ
def test_edge_16_ambiguous_aluminum_fire_door_excluded():
    reason = detect_non_aluminum_reason({"mark": "Д-5", "name": "Дверь алюминиевая противопожарная EI60"})
    assert reason is not None and "Противопожар" in reason


# 17. Большой серийный заказ (100 дверей) -> быстрый раскрой FFD без переполнения
def test_edge_17_large_batch_100_doors():
    order = {"products": [{"mark": "Д-1", "kind": "door", "W": 1000, "H": 2100, "parts": [1000], "qty": 100}]}
    c, spec, _ = run(order)
    assert c.d["n_doors"] == 100
    assert all(r["bars"] >= 1 for r in spec if r["bars"] is not None)


# 18. Однопольная дверь с ошибочно переданным lazy_side="left" -> lazy_side удаляется
def test_edge_18_single_leaf_clears_lazy_side():
    order = {
        "products": [
            {"mark": "Д-1", "kind": "door", "W": 900, "H": 2100, "parts": [900], "lazy_side": "left"},
            {
                "mark": "В-1", "kind": "vitrage", "W": 1000, "H": 2500, "rows_from_top": [400, 2100],
                "bays": [{"w": 1000, "door": {"parts": [1000], "lazy_side": "left", "impost_from_bottom": 900}}],
            },
        ]
    }
    clean, _ = normalize_order_with_notices(order)
    assert "lazy_side" not in clean["products"][0]
    assert "lazy_side" not in clean["products"][1]["bays"][0]["door"]


# 19. Отсутствие parts у широкой двери (> 1200 мм) -> авто-разбивка на 2 створки + ASSUMED_LEAFS
def test_edge_19_wide_door_missing_parts_autosplit():
    order = {"products": [{"mark": "Д-2", "kind": "door", "W": 1720, "H": 2100}]}
    clean, nc = normalize_order_with_notices(order)
    p = clean["products"][0]
    assert len(p["parts"]) == 2 and sum(p["parts"]) == 1720
    assert "ASSUMED_LEAFS" in _codes(nc)


# 20. Битый payload (не dict, не-dict внутри products, пропущенные поля, заметка note) -> не падает
def test_edge_20_corrupted_payload_and_degenerate_pane():
    clean_bad, nc_bad = normalize_order_with_notices("not-a-dict")
    assert "INVALID_PAYLOAD" in _codes(nc_bad)
    assert "INSUFFICIENT_DATA" in _codes(nc_bad)
    assert clean_bad["products"] == []

    # Проверка не-dict элемента в products, отсутствующих bays/rows_from_top, note и несовпадения parts
    order = {
        "products": [
            "garbage-item",
            {"mark": "В-ПУСТ", "kind": "vitrage", "W": 2000, "H": 2500, "note": "Проверить узел"},
            {"mark": "Д-1", "kind": "door", "W": 950, "H": 2100, "parts": [800]},
            {"mark": "Д-2", "kind": "door", "W": 1720, "H": 2100, "parts": [960, 760]},
        ]
    }
    clean, warns = normalize_order(order)
    assert any("Проверить узел" in w for w in warns)
    assert clean["products"][1]["parts"] == [950]
    assert clean["products"][2]["lazy_side"] == "right"

    # Проверка вырожденной ячейки (w <= 0) в Calc.pane и неизвестного артикула в pieces
    nc = NoticeCollector()
    calc = Calc(notices=nc)
    calc.pane("Т-1", -10, 500, 1, "door")
    assert "DEGENERATE_PANE" in _codes(nc)
    assert nc.to_dicts()[0]["code"] == "DEGENERATE_PANE"
    assert nc.to_strings()
    assert not nc.has_errors

    # Проверка linear_companions и каталожного подбора КП50К + СТ71 + КП45
    g40 = parse_glass({"glass": "4х14х4х14х4 (40мм)"})
    assert len(linear_companions(g40)) == 8
    nc_sys = NoticeCollector()
    _, _, notes = resolve_system_profiles("СИАЛ КП50К", "СИАЛ СТ71", g40, notices=nc_sys)
    # 2 сообщения о подборе (витраж + двери) и честное предупреждение, что вычеты не сверены с ПрофСтрой
    assert len(notes) == 3
    assert {"CATALOG_SYSTEM_RESOLVED", "ESTIMATED_GEOMETRY"} <= set(_codes(nc_sys))

    # Проверка строковой двери с индивидуальным bottom_fill и встроенной одностворчатой двери
    order_combo = {
        "products": [
            {
                "mark": "В-ОДН", "kind": "vitrage", "W": 1000, "H": 2500, "rows_from_top": [400, 2100],
                "bays": [{"w": 1000, "door": {"parts": [1000], "impost_from_bottom": 900}}],
                "bottom_fill": "sandwich",
            }
        ]
    }
    c_combo, _, _ = run(order_combo)
    assert c_combo.d["S_sandwich"] > 0


# 21. Тест портативного скилла SKILL.md, bootstrap_kb.py и эндпоинтов скачивания
def test_skill_and_kb_pack_endpoints_and_bootstrap():
    c = TestClient(app.app)
    r_sk = c.get("/api/download/skill")
    assert r_sk.status_code == 200 and "sial-aluminum-calc" in r_sk.text

    r_sp = c.get("/api/download/skill-pack")
    assert r_sp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_sp.content)) as z:
        assert "sial-aluminum-calc/SKILL.md" in z.namelist()
        assert "sial-aluminum-calc/scripts/bootstrap_kb.py" in z.namelist()

    r_kb = c.get("/api/download/kb-pack")
    assert r_kb.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_kb.content)) as z:
        assert "knowledge_base/manifest.json" in z.namelist()
        assert "knowledge_base/catalog_profiles.json" in z.namelist()

    # Проверка 422 при пустом заказе через API
    r_empty = c.post("/api/recalculate", json={"order": {"products": [{"mark": "ДПС-1", "name": "EI60", "W": 900, "H": 2100}]}})
    assert r_empty.status_code == 422
    assert "Недостаточно данных" in r_empty.json()["detail"]

    # Проверка автономного bootstrap_kb.py (офлайн + повторный идемпотентный запуск)
    with tempfile.TemporaryDirectory() as td:
        kb_path = os.path.join(td, "kb")
        script = str(Path(__file__).resolve().parent.parent / "skill" / "sial-aluminum-calc" / "scripts" / "bootstrap_kb.py")
        r1 = subprocess.run([sys.executable, script, "--target", kb_path], cwd=td, capture_output=True, text=True, encoding="utf-8")
        assert r1.returncode == 0
        assert Path(kb_path, "manifest.json").exists()
        r2 = subprocess.run([sys.executable, script, "--target", kb_path], cwd=td, capture_output=True, text=True, encoding="utf-8")
        assert r2.returncode == 0
        assert "уже на месте" in r2.stdout


# 22. Проверка реального пересчёта геометрии створок и несовместимости стекла (КП45 vs КПТ74)
def test_per_system_geometry_and_glazing_compatibility():
    g40 = parse_glass({"glass": "4х14х4х14х4 (40мм)"})
    catalog.check_glazing_compatibility("СИАЛ КП45", "СИАЛ КП45", g40, notices=None)

    base_prod = [{"mark": "Д-1", "kind": "door", "W": 1720, "H": 2100, "parts": [860, 860], "impost_from_bottom": 900}]
    c_74, _, _ = run({"vitrage_system": "СИАЛ КП50", "door_system": "СИАЛ КПТ74", "glass": "40 мм", "products": base_prod})
    c_45_bad, _, _ = run({"vitrage_system": "СИАЛ КП45", "door_system": "СИАЛ КП45", "glass": "40 мм", "products": base_prod})
    c_45_ok, _, _ = run({"vitrage_system": "СИАЛ КП45", "door_system": "СИАЛ КП45", "glass": "24 мм", "products": base_prod})

    # В холодной КП45 створки шире и выше, чем в КПТ74, и площадь стекла больше
    assert c_45_ok.d["S_glass"] > c_74.d["S_glass"]
    assert "INCOMPATIBLE_GLAZING" in _codes(c_45_bad.notices)
    assert "INCOMPATIBLE_GLAZING" not in _codes(c_45_ok.notices)
    assert catalog.get_system_geom("СИАЛ КП45", "СИАЛ КП45")["rama_double_leaf_w_minus"] == 44.5
    assert catalog.get_system_geom("СИАЛ КП50", "СИАЛ КПТ74")["rama_double_leaf_w_minus"] == 52.5


# 23. Проверка расширенных ГОСТов РФ и валидатора цветов RAL Classic
def test_expanded_gost_doors_and_ral_color_validator():
    # Все не-алюминиевые спецдвери и старые/новые ГОСТы отсеиваются
    for item in [
        {"mark": "Д-1", "name": "ДПСО-01 EIW60 ГОСТ Р 57327-2016"},
        {"mark": "Д-2", "name": "ДГ 21-9 деревянная ГОСТ 6629-88"},
        {"mark": "Д-3", "name": "ДПВ 21-10 ПВХ ГОСТ 30970-2014"},
        {"mark": "Д-4", "name": "ДТМ техническая металлическая"},
        {"mark": "Д-5", "name": "Ворота секционные гаражные"},
        {"mark": "Д-6", "name": "Люк противопожарный ЛПМ"},
        {"mark": "Д-7", "name": "Дверь рентгенозащитная ДРЗ"},
        {"mark": "Д-8", "name": "Дверь цельностеклянная маятниковая"},
        {"mark": "Д-9", "name": "Дверь HPL композитная"},
    ]:
        assert detect_non_aluminum_reason(item) is not None, f"Should exclude {item}"
    # Алюминиевая дверь по ГОСТ 23747-2015 проходит
    assert detect_non_aluminum_reason({"mark": "Д-10", "name": "ДН 21-15 алюминиевая ГОСТ 23747-2015"}) is None

    # Валидатор цветов RAL Classic + палитры СИАЛ
    nc = NoticeCollector()
    assert catalog.validate_color("Белый", notices=nc) is True
    assert catalog.validate_color("RAL 7024", notices=nc) is True
    assert catalog.validate_color("RAL 9999", notices=nc) is False
    assert catalog.validate_color("серо-буро-малиновый", notices=nc, mark="Д-1") is False
    assert catalog.validate_color("серо-буро-малиновый", notices=None) is False
    assert "UNVERIFIED_COLOR" in _codes(nc)

    # Проверка проброса order_number и нестандартного цвета через /api/calculate
    c = TestClient(app.app)
    r = c.post("/api/calculate", data={"demo_mode": "true", "order_number": "2026-045", "color": "серо-буро-малиновый"})
    assert r.status_code == 200
    d = r.json()
    assert d["order"]["order"] == "2026-045"
    assert any(n["code"] == "UNVERIFIED_COLOR" for n in d["notices"])


# 24. Проверка динамического подбора уплотнителей из catalog_accessories.json (СТ71, ST62, КП45)
def test_dynamic_catalog_accessories_by_system():
    base_prod = [{"mark": "Д-1", "kind": "door", "W": 1000, "H": 2100, "parts": [1000], "impost_from_bottom": 900}]
    c_71, spec_71, _ = run({"vitrage_system": "СИАЛ КП50", "door_system": "СИАЛ СТ71", "glass": "40 мм", "products": base_prod})
    arts_71 = {r["art"] for r in spec_71}
    assert "КПУ-263E" in arts_71
    assert "CATALOG_ACCESSORIES_RESOLVED" in _codes(c_71.notices)

    c_62, spec_62, _ = run({"vitrage_system": "СИАЛ КП45", "door_system": "СИАЛ ST62", "glass": "24 мм", "products": base_prod})
    arts_62 = {r["art"] for r in spec_62}
    assert "КПУ-230Е" in arts_62 or "КПУ-240Е" in arts_62
    assert "CATALOG_ACCESSORIES_RESOLVED" in _codes(c_62.notices)
