# -*- coding: utf-8 -*-
"""
Полный юнит- и интеграционный тест-сьют для «ИИ-конструктора СИАЛ»:
  - kb_sial.py (парсинг заполнения, подбор штапиков/термовставок, резолвер всех систем СИАЛ)
  - engine.py (геометрия КП50/КПТ74, раскрой FFD, ГОСТ-фильтр, нормализатор, разные цвета, сэндвич)
  - report.py (эскизы, Excel 4 листа, Word .docx)
  - rag_qdrant.py (санитайзер, поиск, отсутствие данных)
  - app.py (все эндпоинты, обработка отсутствия данных, анти-галлюцинационные проверки)
"""
import io, json, os, sys, zipfile
from pathlib import Path
import pytest
from docx import Document
import openpyxl
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app as web_app
import engine, kb_sial as KB, rag_qdrant, report
from reference_1797 import REF, key as ref_key

cl = TestClient(web_app.app)


# ==================== 1. kb_sial.py ====================
@pytest.mark.parametrize("raw,exp_short,exp_thick,exp_thermo,exp_bead", [
    ("4х14х4х14х4 (40мм)", "СПД 40 мм", 40, "Т50-09", "КП45416"),
    ("4х16х4 (24мм)", "СПО 24 мм", 24, "Т50-01", "КП4586"),
    ("4х10х4х10х4 (32мм)", "СПД 32 мм", 32, "Т50-02", "КПС266"),
    ("4х12х4х12х4 (36мм)", "СПД 36 мм", 36, "Т50-02", "КПС150"),
    ("6х12х4х12х4 (38мм)", "СПД 38 мм", 38, "Т50-02", "КП45419"),
    ("Сэндвич 40мм", "Сэндвич 40 мм", 40, "Т50-09", "КП45416"),
    ("4x16x4", "СПО 24 мм", 24, "Т50-01", "КП4586"),
    # 44 мм: штапика под 44 мм в КПТ74 нет; штапик 40 мм (КП45416) физически не даёт вставить 44-мм пакет,
    # поэтому берётся штапик под 46 мм (КП45505) + предупреждение BEAD_APPROX.
    ("4х16х4х16х4 (44мм)", "СПД 44 мм", 44, "Т50-09", "КП45505"),
    ("46 мм", "СПД 46 мм", 46, "Т50-09", "КП45505"),
    ("54 мм", "СПД 54 мм", 54, "Т50-09", "КПС190"),
])
def test_parse_glass(raw, exp_short, exp_thick, exp_thermo, exp_bead):
    gi = KB.parse_glass({"glass": raw})
    assert gi["short"] == exp_short
    assert gi["thick"] == exp_thick
    assert gi["thermo"] == exp_thermo
    assert gi["bead"] == exp_bead


def test_parse_glass_fallback_when_garbage():
    gi = KB.parse_glass({"glass": "без цифр"})
    assert gi["thick"] == 40 and gi["thermo"] == "Т50-09"


def test_resolve_system_profiles_all_and_unknown():
    gi = KB.parse_glass({"glass": "4х14х4х14х4 (40мм)"})
    r0, _, n0 = KB.resolve_system_profiles("СИАЛ КП50", "СИАЛ КПТ74", gi)
    assert r0["v_mullion"] == "КП45551" and r0["d_leaf"] == "КПТ7405 (6500)" and n0 == []

    r1, p1, n1 = KB.resolve_system_profiles("СИАЛ КП50К", "СИАЛ СТ71", gi)
    assert r1["v_mullion"] == "КП45366" and r1["v_light"] == "КП45369"
    assert r1["d_leaf"] == "СТ7112-1" and r1["d_shtulp"] == "СТ7114" and r1["d_pritvor"] == "КПС1458"
    assert r1["d_glass_bead"] == "КПС1428"   # «Штапик заполнения 34 (42) / 40 (48) мм» -> 40 мм для СТ71
    assert "СТ7112-1" in p1 and p1["СТ7112-1"][3] > 0 and len(n1) == 3
    # ошибки старого поиска по ключевым словам больше не воспроизводятся:
    assert "КПС1854" not in r1.values()        # «Держатель в бесштульповой двери» вместо штульпа
    assert "СТ7164" not in r1.values()         # «Рама окна…» вместо штапика

    r2, _, _ = KB.resolve_system_profiles("СИАЛ КП45", "СИАЛ ST62", gi)
    assert r2["v_mullion"] == "КП4524" and r2["d_leaf"] == "ST6219"
    assert r2["v_thermo"] is None and r2["v_holder"] is None   # холодная КП45 — без Т50 и прижима
    assert r2["d_pritvor"] is None                            # в каталоге ST62 нет нижнего притвора

    r3, _, _ = KB.resolve_system_profiles("СИАЛ КП45", "СИАЛ КП45", KB.parse_glass({"glass": "24 мм"}))
    assert r3["d_impost"] == "КП4558"          # не КП45441 из СЛ45, как давал поиск по префиксу артикула

    # Несуществующая система — честное предупреждение, не выдумывает левых артикулов
    r_bad, _, n_bad = KB.resolve_system_profiles("ВЫДУМАННАЯ_999", "НЕСУЩ_777", gi)
    assert r_bad["v_mullion"] == "КП45551" and r_bad["d_leaf"] == "КПТ7405 (6500)"
    assert len(n_bad) == 2 and "не найдена" in n_bad[0] and "не найдена" in n_bad[1]


# ==================== 2. engine.py (расчёты, раскрой, ГОСТ-фильтр) ====================
def test_reference_1797_exact_55_of_55():
    ord_ = json.loads((ROOT / "input" / "order_1797.json").read_text(encoding="utf-8"))
    c, spec, cut = engine.run(ord_)
    ok = sum(1 for s in spec if REF.get(ref_key(s)) and abs(s["qty"] - REF[ref_key(s)]) / REF[ref_key(s)] < 0.005)
    assert ok == 55 and len(spec) == 55
    assert round(c.d["S_glass"], 2) == 29.57
    assert c.d["n_doors"] == 7 and c.d["n_leaves"] == 12 and c.d["n_double_doors"] == 5


def test_door_leaf_deductions_exact():
    # Проверка точных вычетов ПрофСтрой 4.19.91
    c = engine.Calc()
    # Однопольная в коробке КПТ7410: 950x2100 -> створка 854x2043
    lws, lh = c.door("Д-1", 950, 2100, [950], 900, "коробка", 1)
    assert lws == [854] and lh == 2043
    # Двупольная в коробке: 1530 (500+1030) -> 449.5 и 979.5 x 2043
    lws2, lh2 = c.door("Д-2", 1530, 2100, [500, 1030], 900, "коробка", 1)
    assert lws2 == [449.5, 979.5] and lh2 == 2043
    # Двупольная в витраже (рама КПТ7416): проём 1670 x 2075 -> 782.5 x 2016
    lws3, lh3 = c.door("В-1", 1670, 2075, [860, 860], 900, "рама", 1)
    assert lws3 == [782.5, 782.5] and lh3 == 2016
    # Однопольная в витраже (рама КПТ7416)
    lws4, lh4 = c.door("В-3", 1000, 2075, [1000], 900, "рама", 1)
    assert lws4 == [900] and lh4 == 2016


def test_nest_ffd_kerf():
    # 2 куска по 2996 мм с kerf=5: 2996+5 + 2996+5 = 6002 > 6000 -> нужно 2 хлыста!
    assert len(engine.nest([2996, 2996], 6000, kerf=5)) == 2
    # 2 куска по 2995 мм с kerf=5: 2995+5 + 2995+5 = 6000 -> 1 хлыст!
    assert len(engine.nest([2995, 2995], 6000, kerf=5)) == 1


@pytest.mark.parametrize("item,should_exclude", [
    ({"mark": "Дп-1", "name": "ДПС 01 2100 950 EI30"}, True),
    ({"mark": "Д-9", "name": "ДПМ-1 EI60 противопожарная"}, True),
    ({"mark": "Д-3", "gost": "ГОСТ 475-2016", "name": "ДВ 2 Г 2100х1500"}, True),
    ({"mark": "Д-4", "name": "Дверь стальная ДСН ГОСТ 31173"}, True),
    ({"mark": "О-1", "name": "Окно ПВХ ГОСТ 30674"}, True),
    ({"mark": "В-1", "gost": "ГОСТ 21519-2022", "name": "ОАК СПД Фр 2740x5000"}, False),
    ({"mark": "Д-1", "gost": "ГОСТ 21519-2022", "name": "ДАН Г Оп Бпр Р"}, False),
])
def test_deterministic_gost_filter(item, should_exclude):
    reason = engine.detect_non_aluminum_reason(item)
    assert (reason is not None) == should_exclude


def test_normalize_order_recovers_broken_json_and_filters():
    broken = {
        "products": [
            "not_a_dict",
            {"mark": "Дп-1", "kind": "door", "name": "ДПС EI30", "W": 950, "H": 2100},
            {"mark": "Д-3", "kind": "door", "gost": "ГОСТ 475-2016", "W": 900, "H": 2100},
            {"mark": "В-1", "kind": "vitrage", "W": "5000", "H": "2700", "qty": "0",
             "bays": [{"w": "1000"}, {"w": 1800, "door": {"parts": [1100, 700]}}]},
            {"mark": "Д-1", "kind": "door", "W": "1530", "H": "2100", "parts": [1030, 500], "note": "проверка"},
        ]
    }
    clean, warns = engine.normalize_order(broken)
    marks = [p["mark"] for p in clean["products"]]
    excl_marks = [e["mark"] for e in clean["excluded"]]
    assert marks == ["В-1", "Д-1"]
    assert "Дп-1" in excl_marks and "Д-3" in excl_marks
    assert clean["products"][0]["W"] == 2800  # синхронизировано с sum(bays)
    assert clean["products"][0]["qty"] == 1
    assert clean["products"][0]["bays"][1]["door"]["lazy_side"] == "right"
    assert clean["products"][1]["lazy_side"] == "right"
    assert len(warns) >= 4


def test_multi_color_and_combined_sandwich():
    ord_ = json.loads((ROOT / "input" / "order_1797.json").read_text(encoding="utf-8"))
    ord_["bottom_fill"] = "sandwich"
    for p in ord_["products"]:
        p["color"] = "RAL 7024" if p["kind"] == "vitrage" else "Белый"
    c, spec, _ = engine.run(ord_)
    assert c.d["S_sandwich"] > 5.0 and c.d["S_glass"] < 25.0
    assert abs((c.d["S_glass"] + c.d["S_sandwich"]) - 29.574) < 0.05
    stv = [s for s in spec if s["art"] == "КПТ7405 (6500)"]
    assert len(stv) == 2 and {s["color"] for s in stv} == {"RAL 7024", "Белый"}
    assert any(s["art"] == "Сэндвич 40 мм" for s in spec)


# ==================== 3. report.py (Excel + Word + эскизы) ====================
def test_reports_excel_and_docx(tmp_path):
    ord_ = json.loads((ROOT / "input" / "order_1797.json").read_text(encoding="utf-8"))
    ord_["bottom_fill"] = "sandwich"
    c, spec, cut = engine.run(ord_)
    p1, area = report.vedomost(ord_, str(tmp_path))
    p2, ok, n = report.specification(ord_, spec, cut, c, str(tmp_path), area)
    p3 = report.vedomost_docx(ord_, str(tmp_path), area)
    p4 = report.specification_docx(ord_, spec, str(tmp_path), area)
    assert all(Path(p).stat().st_size > 2000 for p in (p1, p2, p3, p4))
    wb = openpyxl.load_workbook(p2)
    assert set(wb.sheetnames) >= {"Заявка на материал", "Карта раскроя", "Стеклопакеты", "Сравнение с конструктором"}
    doc = Document(p4)
    assert len(doc.tables[0].rows) > 40


# ==================== 4. rag_qdrant.py + app.py (отсутствие данных / анти-галлюцинации) ====================
def test_rag_sanitizer_removes_mojibake():
    dirty = "ШИФР\nÁΛ9E2e2şçş□7şRΛ2\nТПУ-001ММ\nУплотнитель КП50"
    cleaned = rag_qdrant._sanitize_text(dirty)
    assert "ÁΛ" not in cleaned and "ТПУ-001ММ" in cleaned


def test_api_no_data_never_hallucinates():
    # 1. Пустой заказ (или все двери деревянные/противопожарные) -> честный 422, не выдумывает!
    only_wood = {
        "order": {"products": [{"mark": "Д-3", "kind": "door", "gost": "ГОСТ 475-2016", "W": 900, "H": 2100}]}
    }
    r = cl.post("/api/recalculate", json=only_wood)
    assert r.status_code == 422 and "не найдено алюминиевых конструкций" in r.json()["detail"].lower()

    # 2. Запрос без файла и без demo_mode -> честный 400
    r2 = cl.post("/api/calculate", data={"demo_mode": "false"})
    assert r2.status_code == 400

    # 3. Пустой вопрос в RAG -> честное сообщение, не галлюцинирует
    r3 = cl.post("/api/rag/ask", json={"question": "   "})
    assert r3.status_code == 200 and r3.json()["hits"] == []

    # 4. Бессмысленный запрос в RAG (несуществующий артикул) -> без галлюцинаций
    r4 = cl.post("/api/rag/ask", json={"question": "ZZZZZ_999999_НЕСУЩЕСТВУЕТ", "system_filter": "КП50", "api_key": "", "key_mode": "custom"})
    assert r4.status_code == 200


def test_api_endpoints_health_kb_downloads():
    assert cl.get("/").status_code == 200
    assert cl.get("/api/health").json()["status"] == "ok"
    assert len(cl.get("/api/kb").json()["documents"]) >= 10
    s = cl.get("/api/kb/search?q=КПС266").json()
    assert s["total_profiles"] == 1642 and len(s["results"]) >= 1
    assert cl.get("/api/download/prompt").status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(cl.get("/api/download/manual-pack").content))
    names = zf.namelist()
    assert "engine.py" in names and "kb_sial.py" in names and "01_system_prompt.md" in names
    assert "sial_core/catalog.py" in names and "sial_core/wishes.py" in names
    assert "knowledge_base/catalog_profiles.json" in names
    assert not any(n.startswith(("catalog/", "runs/")) or ".env" in n or "qdrant" in n for n in names)


def test_manual_pack_runs_standalone(tmp_path):
    """Ручной способ: архив распакован в пустую папку — report.py считает 1797 без доступа к репозиторию."""
    import subprocess
    import sys as _sys
    zf = zipfile.ZipFile(io.BytesIO(cl.get("/api/download/manual-pack").content))
    zf.extractall(tmp_path)
    src = Path(__file__).resolve().parent.parent / "input" / "order_1797.json"
    (tmp_path / "order.json").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONIOENCODING"] = "utf-8"
    r = subprocess.run([_sys.executable, "report.py", "order.json", "out"], cwd=tmp_path,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    produced = {p.name for p in (tmp_path / "out").iterdir()}
    assert any(n.endswith(".xlsx") for n in produced) and any(n.endswith(".docx") for n in produced)
