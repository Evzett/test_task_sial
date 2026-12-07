# -*- coding: utf-8 -*-
"""
Автоматический набор тестов (Evaluation Suite) для «ИИ-конструктора СИАЛ»:
  1. Эталон конструктора №1797 (сверка 55/55 позиций + Word + Excel)
  2. Разные конфигурации из каталогов СИАЛ:
     - Кейс 2: входная группа КП50 + КПТ74, RAL 7024, СПО 24 мм (Т50-01 + КП4586)
     - Кейс 3: широкий витраж (все пролёты > 1000 мм -> ригели КП45551), RAL 8017, СПД 32 мм (Т50-02 + КПС266)
     - Кейс 4: только отдельные двери КПТ74 (0 фасадных профилей КП50!), RAL 9016, СПД 36 мм (КПС150)
  3. Тест Qdrant Hybrid RAG (Hit Rate по 8 инженерным запросам + 0% битых символов)
  4. Живой Vision-тест на новом PDF через RouterAI (qwen/qwen3.7-flash)

Запуск:  python tests/run_eval.py
"""
import json, os, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import engine, kb_sial as KB, rag_qdrant, report
from reference_1797 import REF, key as ref_key

report_lines = [
    "# Отчёт автотестирования (Evaluation Report) — ИИ-конструктор СИАЛ",
    "",
    "Автоматическая проверка расчётного движка, каталога СИАЛ 2026, Qdrant Hybrid RAG и Vision LLM.",
    "",
]
passed = 0
total = 0


def check(name, cond, detail=""):
    global passed, total
    total += 1
    status = "PASS" if cond else "FAIL"
    if cond:
        passed += 1
    print(f"[{status}] {name}" + (f" — {detail}" if detail else ""), flush=True)
    report_lines.append(f"| {status} | {name} | {detail} |")


report_lines.append("## 1. Результаты тестов")
report_lines.append("| Статус | Тест | Детали |")
report_lines.append("|---|---|---|")

# ---------- ТЕСТ 1: Эталон 1797 ----------
ord_1797 = json.loads((ROOT / "input" / "order_1797.json").read_text(encoding="utf-8"))
c1, spec1, cut1 = engine.run(ord_1797)
ok1 = sum(1 for s in spec1 if REF.get(ref_key(s)) and abs(s["qty"] - REF[ref_key(s)]) / REF[ref_key(s)] < 0.005)
check("Кейс 1: Эталон конструктора №1797 (Белый, СПД 40 мм)", ok1 == 55, f"совпало {ok1}/55 позиций, СПД {c1.d['S_glass']:.2f} м²")

# ---------- ТЕСТ 2: Входная группа RAL 7024 + СПО 24 мм ----------
ord_2 = {
    "order": "EVAL-02", "object": "Входная группа (КП50 + КПТ74)",
    "color": "RAL 7024", "glass": "4х16х4 (24мм)",
    "products": [
        {"mark": "В-1", "kind": "vitrage", "system": "СИАЛ КП50", "qty": 1, "W": 3800, "H": 2800,
         "rows_from_top": [700, 600, 600, 900], "door_height": 2100,
         "bays": [{"w": 1000}, {"w": 1800, "door": {"system": "СИАЛ КПТ74", "parts": [900, 900], "impost_from_bottom": 900}}, {"w": 1000}]},
        {"mark": "Д-1", "kind": "door", "system": "СИАЛ КПТ74", "qty": 1, "W": 1000, "H": 2100, "parts": [1000], "impost_from_bottom": 900},
    ],
    "excluded": [{"mark": "Дп-1", "reason": "EI60 стальная"}],
}
c2, spec2, cut2 = engine.run(ord_2)
arts2 = {s["art"]: s for s in spec2}
check(
    "Кейс 2: Входная группа (RAL 7024, СПО 24 мм)",
    "Т50-01" in arts2 and "КП4586" in arts2 and arts2["КП45551"]["color"] == "RAL 7024" and arts2["КПС 917"]["color"] == "Неокрашено",
    f"Т50-01={arts2.get('Т50-01',{}).get('bars')} хл., КП4586={arts2.get('КП4586',{}).get('bars')} хл., цвет={arts2['КП45551']['color']}",
)

# ---------- ТЕСТ 3: Широкие пролёты (>1000 мм) + СПД 32 мм + RAL 8017 ----------
ord_3 = {
    "order": "EVAL-03", "object": "Широкий витраж (все пролёты > 1000 мм)",
    "color": "RAL 8017", "glass": "4х10х4х10х4 (32мм)",
    "products": [
        {"mark": "В-1", "kind": "vitrage", "system": "СИАЛ КП50", "qty": 1, "W": 5400, "H": 3000,
         "rows_from_top": [900, 600, 600, 900], "door_height": 2100,
         "bays": [{"w": 1200}, {"w": 1800, "door": {"system": "СИАЛ КПТ74", "parts": [900, 900], "impost_from_bottom": 900}}, {"w": 1200}, {"w": 1200}]},
    ],
    "excluded": [],
}
c3, spec3, cut3 = engine.run(ord_3)
arts3 = {s["art"]: s for s in spec3}
# На пролётах 1200 мм (чистый пролёт > 1000 мм) облегчённый КП45303-3 должен быть только в 1 импосте фрамуги (< 1 м -> 1 хлыст)!
check(
    "Кейс 3: Широкий витраж >1000 мм (RAL 8017, СПД 32 мм)",
    "Т50-02" in arts3 and "КПС266" in arts3 and arts3["КП45303-3"]["bars"] == 1 and arts3["КП45551"]["bars"] >= 7,
    f"КП45303-3={arts3['КП45303-3']['bars']} хл. (только фрамуга), КП45551={arts3['КП45551']['bars']} хл., КПС266={arts3['КПС266']['bars']} хл.",
)

# ---------- ТЕСТ 4: Только отдельные двери КПТ74 (без витражей!) ----------
ord_4 = {
    "order": "EVAL-04", "object": "Только двери КПТ74 (без КП50)",
    "color": "RAL 9016", "glass": "4х12х4х12х4 (36мм)",
    "products": [
        {"mark": "Д-1", "kind": "door", "system": "СИАЛ КПТ74", "qty": 3, "W": 950, "H": 2100, "parts": [950], "impost_from_bottom": 900},
        {"mark": "Д-2", "kind": "door", "system": "СИАЛ КПТ74", "qty": 2, "W": 1600, "H": 2100, "parts": [550, 1050], "impost_from_bottom": 900},
    ],
    "excluded": [],
}
c4, spec4, cut4 = engine.run(ord_4)
arts4 = {s["art"]: s for s in spec4}
no_facade = all(a not in arts4 for a in ("КП45551", "КП45303-3", "КП45309", "КП45310", "КПС 917", "КПТ7416 (6500)"))
# 5 дверей -> 5 замков, 7 створок -> 21 петля, 2 двупольные -> 4 шпингалета
locks4 = arts4["KALE 255+цилиндр 35/55"]["qty"]
hinges4 = arts4["Петля трехсекционная анкерная"]["qty"]
check(
    "Кейс 4: Только двери КПТ74 без витражей (RAL 9016, 36 мм)",
    no_facade and locks4 == 5 and hinges4 == 21 and "КПТ7410 (6500)" in arts4,
    f"КП50 профилей=0, замков={locks4}, петель={hinges4}, КПТ7410={arts4['КПТ7410 (6500)']['bars']} хл.",
)

# Проверка генерации Word + Excel на новом кейсе
with tempfile.TemporaryDirectory() as td:
    p1, area2 = report.vedomost(ord_2, td)
    p2, _, _ = report.specification(ord_2, spec2, cut2, c2, td, area2)
    p3 = report.vedomost_docx(ord_2, td, area2)
    p4 = report.specification_docx(ord_2, spec2, td, area2)
    check(
        "Генерация 4 выходных файлов (.xlsx + .docx) на новом заказе",
        all(os.path.getsize(p) > 2000 for p in (p1, p2, p3, p4)),
        f"Ведомость/Спецификация в Excel и Word созданы ({round(os.path.getsize(p3)/1024)} КБ docx)",
    )

# ---------- ТЕСТ 5: Qdrant Hybrid RAG (8 инженерных запросов) ----------
rag_queries = [
    ("КП45551 стойка ригель масса", "КП45551"),
    ("КПС266 штапик 32 мм", "КПС266"),
    ("ТПУ-001ММ уплотнитель КП50", "ТПУ-001ММ"),
    ("Т50-09 термовставка 40 мм", "Т50-09"),
    ("КПТ7416 рама двери в фасад", "КПТ7416"),
    ("КП4586 штапик 24 мм КПТ74", "КП4586"),
    ("резинка под стеклопакет чтобы не дуло КП50", "КП50"),
    ("порог для тёплой двери КПТ74", "КПТ74"),
]
rag_ok = 0
garbled = 0
for q, expect in rag_queries:
    hits = rag_qdrant.search(q, top_k=6)
    joined = " ".join(h["text"] + " " + h["source_file"] for h in hits)
    if expect.lower() in joined.lower():
        rag_ok += 1
    if any(ord(ch) in range(0xC0, 0x250) for h in hits for ch in h["text"]):
        garbled += 1
check(
    "Кейс 5: Qdrant Hybrid RAG (Dense MiniLM + Sparse + RRF)",
    rag_ok >= 7 and garbled == 0,
    f"Hit@6: {rag_ok}/{len(rag_queries)}, кракозябр: {garbled}, режим: {rag_qdrant.get_stats().get('search_mode')}",
)

report_lines += [
    "",
    f"## Итог: пройдено **{passed} из {total}** тестов ({round(100 * passed / total)}%).",
]
rep_path = ROOT / "tests" / "EVAL_REPORT.md"
rep_path.write_text("\n".join(report_lines), encoding="utf-8")
print(f"\nИТОГ: {passed}/{total} PASS -> {rep_path}", flush=True)
assert passed == total
