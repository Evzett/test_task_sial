# -*- coding: utf-8 -*-
"""
ETL-конвейер сборки полной базы знаний СИАЛ из официальных PDF-каталогов
ООО «ЛПЗ «СЕГАЛ» (папка catalog/).

Что парсит:
  1. catalog/profilei-sistem-SIAL_27.10.26.pdf (стр. 21–188) ->
       knowledge_base/catalog_profiles.json (все системные и комбинированные профили СИАЛ)
  2. catalog/komplektuyushchikh-07_2026.pdf (стр. 5–56) ->
       knowledge_base/catalog_accessories.json (уплотнители, пластик, термовставки, сталь)
  3. Генерирует модули Markdown с YAML Frontmatter для ИИ/RAG:
       07_catalog_kp50_all_profiles.md
       08_catalog_kpt74_all_profiles.md
       09_catalog_all_accessories.md
       10_all_sial_systems_overview.md
  4. Обновляет knowledge_base/manifest.json.

Запуск:  python build_kb.py
"""
import json, os, re
from collections import Counter
from pathlib import Path
import fitz

ROOT = Path(__file__).resolve().parent
CAT = ROOT / "catalog"
KB = ROOT / "knowledge_base"


def _clean(s):
    if not s:
        return ""
    return re.sub(r"\s+", " ", str(s)).strip()


def _num(s):
    s = _clean(s).replace(",", ".")
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None


def _parse_inertia(s):
    """Разбирает ячейку вида 'J - 16,57 / W - 7,05 / J - 12,76 / W - 4,01'."""
    out = {}
    if not s:
        return out
    t = str(s).replace(",", ".")
    # PyMuPDF часто разбивает индекс x/y на следующую строку: J - 16.57\nx
    nums = re.findall(r"([JW])\s*-\s*([0-9.]+)\s*\n?\s*([xy])?", t)
    seen = {"J": 0, "W": 0}
    for letter, val, axis in nums:
        if not axis:
            axis = "x" if seen[letter] == 0 else "y"
        seen[letter] += 1
        out[f"{letter}{axis}"] = float(val)
    return out


def parse_profiles_pdf():
    pdf_path = CAT / "profilei-sistem-SIAL_27.10.26.pdf"
    doc = fitz.open(str(pdf_path))
    profiles = []
    # стр. 21–146: системные профили (8 колонок), стр. 147–188: комбинированные (7 колонок)
    for pno in range(21, min(189, len(doc) + 1)):
        page = doc[pno - 1]
        is_combined = pno >= 147
        tabs = page.find_tables()
        for tab in tabs.tables:
            for row in tab.extract():
                if not row or len(row) < 6:
                    continue
                idx = _clean(row[0])
                if not idx.isdigit():
                    continue
                art = _clean(row[1])
                if not art or art.lower().startswith("шифр"):
                    continue
                mass = _num(row[3])
                perim = _num(row[4])
                if is_combined:
                    # 7 cols: №, Шифр, Сечение, Масса, Периметр, Назначение, Инерция
                    purpose = _clean(row[5])
                    inertia = _parse_inertia(row[6] if len(row) > 6 else "")
                    # определяем систему по префиксу шифра
                    m = re.match(r"^(КПТ\d+|ST\d+|СТ\d+|КП\d+|СЛ\d+)", art, re.I)
                    systems = m.group(1).upper() if m else "Комбинированные"
                else:
                    # 8 cols: №, Шифр, Сечение, Масса, Периметр, Системы, Назначение, Инерция
                    systems = _clean(row[5])
                    purpose = _clean(row[6]) if len(row) > 6 else ""
                    inertia = _parse_inertia(row[7] if len(row) > 7 else "")
                profiles.append({
                    "art": art,
                    "mass_kgm": mass,
                    "perimeter_mm": perim,
                    "systems": systems,
                    "purpose": purpose,
                    "combined": is_combined,
                    "page": pno,
                    **inertia,
                })
    # дедупликация по шифру с сохранением порядка
    uniq = {}
    for p in profiles:
        if p["art"] not in uniq:
            uniq[p["art"]] = p
    return list(uniq.values())


def parse_accessories_pdf():
    pdf_path = CAT / "komplektuyushchikh-07_2026.pdf"
    doc = fitz.open(str(pdf_path))
    items = []
    # Разделы по страницам из оглавления
    def section(pno):
        if pno <= 14: return "Уплотнительные изделия"
        if pno <= 18: return "Штучные уплотнительные изделия"
        if pno <= 34: return "Подкладки под заполнение (пластик)"
        if pno <= 38: return "Разное (пластик / уплотнитель)"
        if pno <= 48: return "Термоизоляционные изделия"
        return "Стальные детали"

    for pno in range(5, len(doc) + 1):
        page = doc[pno - 1]
        tabs = page.find_tables()
        for tab in tabs.tables:
            rows = tab.extract()
            unit = "кг/п.м." if any("п.м" in _clean(c) for r in rows[:2] for c in (r or [])) else "кг/шт."
            for row in rows:
                if not row or len(row) < 5:
                    continue
                idx = _clean(row[0])
                if not idx.isdigit():
                    continue
                art = _clean(row[1])
                if not art or art.lower().startswith("шифр"):
                    continue
                purpose = _clean(row[2])
                mass = _num(row[3])
                systems = _clean(row[-1])
                items.append({
                    "art": art,
                    "purpose": purpose,
                    "mass": mass,
                    "mass_unit": unit,
                    "systems": systems,
                    "category": section(pno),
                    "page": pno,
                })
    uniq = {}
    for x in items:
        k = (x["art"], x["category"])
        if k not in uniq:
            uniq[k] = x
    return list(uniq.values())


def _md_table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join(["---"] * len(headers)) + " |"]
    for r in rows:
        lines.append("| " + " | ".join(str(x if x is not None else "") for x in r) + " |")
    return "\n".join(lines)


def write_system_profiles_md(profiles, sys_key, doc_id, filename, title):
    matched = [p for p in profiles if re.search(rf"(?<![А-ЯA-Z0-9]){re.escape(sys_key)}(?![0-9])", p["systems"], re.I)
               or p["art"].upper().startswith(sys_key.upper())]
    rows = []
    for p in matched:
        inert = f"{p.get('Jx', '')} / {p.get('Jy', '')}" if p.get("Jx") or p.get("Jy") else ""
        rows.append([f"**{p['art']}**", p["purpose"], p["mass_kgm"] or "", p["perimeter_mm"] or "",
                     inert, p["systems"], f"с.{p['page']}"])
    content = f"""---
doc_id: "{doc_id}"
title: "{title}"
category: "official_catalog_profiles"
systems: ["СИАЛ {sys_key}"]
source_pdf: "profilei-sistem-SIAL_27.10.26.pdf"
total_profiles: {len(matched)}
version: "2.1"
last_verified: "2026-12-05"
status: "active"
tags: ["СИАЛ", "{sys_key}", "каталог профилей", "масса", "момент инерции"]
---

# {title}

Выгружено автоматически из официального каталога **«Профили систем СИАЛ»** (ООО «ЛПЗ «СЕГАЛ», ред. 27.10.2026).
Всего профилей системы **СИАЛ {sys_key}**: **{len(matched)}**.

{_md_table(["Артикул", "Назначение", "Масса, кг/м", "Периметр, мм", "Jx / Jy, см⁴", "Системы", "Стр."], rows)}
"""
    (KB / filename).write_text(content, encoding="utf-8")
    return len(matched)


def write_accessories_md(items):
    # Все комплектующие, применимые к КП50 или КПТ74
    rel = [x for x in items if re.search(r"КП50|КПТ74", x["systems"], re.I)]
    by_cat = {}
    for x in rel:
        by_cat.setdefault(x["category"], []).append(x)
    parts = [f"""---
doc_id: "kb-09"
title: "Официальный каталог комплектующих СИАЛ (КП50 + КПТ74)"
category: "official_catalog_accessories"
systems: ["СИАЛ КП50", "СИАЛ КПТ74"]
source_pdf: "komplektuyushchikh-07_2026.pdf"
total_items: {len(rel)}
version: "2.1"
last_verified: "2026-12-05"
status: "active"
tags: ["комплектующие", "ТПУ", "КПУ", "Т50", "КПП", "уплотнители", "термовставки"]
---

# Официальный каталог комплектующих СИАЛ (для КП50 и КПТ74)

Выгружено из официального каталога **«Комплектующие изделий для систем СИАЛ»** (ред. 07.2026).
Позиций, применимых к **КП50** и **КПТ74**: **{len(rel)}** (всего в каталоге: **{len(items)}**, полный список в `catalog_accessories.json`).
"""]
    for cat, lst in by_cat.items():
        rows = [[f"**{x['art']}**", x["purpose"], x["mass"] or "", x["mass_unit"], x["systems"], f"с.{x['page']}"]
                for x in lst]
        parts.append(f"\n## {cat} ({len(lst)} поз.)\n\n" +
                     _md_table(["Шифр", "Назначение / Материал", "Масса", "Ед.", "Системы СИАЛ", "Стр."], rows))
    (KB / "09_catalog_all_accessories.md").write_text("\n".join(parts), encoding="utf-8")
    return len(rel)


def write_overview_md(profiles, accessories):
    sys_cnt = Counter()
    for p in profiles:
        for tok in re.findall(r"(?:КПТ\d+[A-ZА-Я]*|КП\d+[A-ZА-Я]*|СТ\d+[A-ZА-Я]*|ST\d+[A-ZА-Я]*|СЛ\d+[A-ZА-Я]*|НФС|СФ\w*)", p["systems"], re.I):
            sys_cnt[tok.upper()] += 1
    sys_rows = [[f"**{k}**", v] for k, v in sys_cnt.most_common(30)]
    pdfs = sorted(CAT.glob("*.pdf"))
    pdf_rows = [[p.name, round(p.stat().st_size / 1e6, 1)] for p in pdfs]
    content = f"""---
doc_id: "kb-10"
title: "Сводный индекс всех систем и PDF-каталогов СИАЛ"
category: "catalog_index"
version: "2.1"
last_verified: "2026-12-05"
status: "active"
tags: ["индекс", "системы СИАЛ", "каталоги"]
---

# Сводный индекс всех систем и каталогов СИАЛ

- **Всего профилей в `catalog_profiles.json`:** {len(profiles)}
- **Всего комплектующих в `catalog_accessories.json`:** {len(accessories)}
- **PDF-каталогов в архиве `catalog/`:** {len(pdfs)}

## Распределение профилей по системам (ТОП-30)
{_md_table(["Система СИАЛ", "Кол-во профилей"], sys_rows)}

## Исходные PDF-каталоги производителя (ООО «ЛПЗ «СЕГАЛ»)
{_md_table(["Файл каталога", "Размер, МБ"], pdf_rows)}
"""
    (KB / "10_all_sial_systems_overview.md").write_text(content, encoding="utf-8")


def update_manifest(n_prof, n_acc, n_kp50, n_kpt74, n_rel_acc):
    mf_path = KB / "manifest.json"
    mf = json.loads(mf_path.read_text(encoding="utf-8"))
    mf["kb_version"] = "2.1"
    mf["stats"] = {
        "total_catalog_profiles": n_prof,
        "total_catalog_accessories": n_acc,
        "kp50_profiles": n_kp50,
        "kpt74_profiles": n_kpt74,
        "kp50_kpt74_accessories": n_rel_acc,
    }
    extra = [
        {"id": "kb-07", "file": "07_catalog_kp50_all_profiles.md",
         "title": f"Полный каталог профилей СИАЛ КП50 ({n_kp50} поз.)",
         "category": "official_catalog_profiles", "priority": 7, "load_in_prompt": False},
        {"id": "kb-08", "file": "08_catalog_kpt74_all_profiles.md",
         "title": f"Полный каталог профилей СИАЛ КПТ74 ({n_kpt74} поз.)",
         "category": "official_catalog_profiles", "priority": 8, "load_in_prompt": False},
        {"id": "kb-09", "file": "09_catalog_all_accessories.md",
         "title": f"Полный каталог комплектующих КП50/КПТ74 ({n_rel_acc} поз.)",
         "category": "official_catalog_accessories", "priority": 9, "load_in_prompt": False},
        {"id": "kb-10", "file": "10_all_sial_systems_overview.md",
         "title": "Сводный индекс всех систем и PDF-каталогов СИАЛ",
         "category": "catalog_index", "priority": 10, "load_in_prompt": False},
    ]
    base = [d for d in mf["documents"] if d["id"] not in {e["id"] for e in extra}]
    mf["documents"] = base + extra
    mf_path.write_text(json.dumps(mf, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    print("1/3 Парсинг профилей (profilei-sistem-SIAL_27.10.26.pdf)...")
    profiles = parse_profiles_pdf()
    (KB / "catalog_profiles.json").write_text(json.dumps(profiles, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"    -> извлечено профилей: {len(profiles)}")

    print("2/3 Парсинг комплектующих (komplektuyushchikh-07_2026.pdf)...")
    accessories = parse_accessories_pdf()
    (KB / "catalog_accessories.json").write_text(json.dumps(accessories, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"    -> извлечено комплектующих: {len(accessories)}")

    print("3/3 Генерация Markdown-модулей и обновление manifest.json...")
    n_kp50 = write_system_profiles_md(profiles, "КП50", "kb-07", "07_catalog_kp50_all_profiles.md",
                                      "Полный каталог профилей СИАЛ КП50")
    n_kpt74 = write_system_profiles_md(profiles, "КПТ74", "kb-08", "08_catalog_kpt74_all_profiles.md",
                                       "Полный каталог профилей СИАЛ КПТ74")
    n_rel_acc = write_accessories_md(accessories)
    write_overview_md(profiles, accessories)
    update_manifest(len(profiles), len(accessories), n_kp50, n_kpt74, n_rel_acc)
    print(f"ГОТОВО! Профилей КП50: {n_kp50}, КПТ74: {n_kpt74}, комплектующих КП50/КПТ74: {n_rel_acc}")
