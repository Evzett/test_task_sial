#!/usr/bin/env python3
"""
Авто-инициализация базы знаний СИАЛ (ООО «ЛПЗ «СЕГАЛ») для скилла sial-aluminum-calc.

Порядок работы:
  1. Если ./knowledge_base/manifest.json уже существует — ничего не перезаписывает.
  2. Если задан --url или переменная SIAL_KB_URL — скачивает sial_knowledge_base.zip и распаковывает.
  3. Если рядом есть папка catalog/ с официальными PDF СИАЛ и build_kb.py — собирает полную базу.
  4. Иначе (автономный офлайн-режим) — разворачивает минимальную БЗ из реальных артикулов эталона КП50 + КПТ74 (ГОСТ, штапики 18–54 мм).
     Это ориентир для агента, а не полный каталог: другие системы — только из полной БЗ.
"""

import argparse
import io
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
import zipfile

# Кириллица в консоли Windows (cp1251/cp866) и в логах агентов: всегда печатаем в UTF-8
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
from pathlib import Path

DEFAULT_CATALOG_PAGE = "https://www.sial-group.ru/informatsiya/katalogi/"
PDF_KEYWORDS = ("profilei", "komplektuyushch", "kp50", "kpt74", "kp45", "sial", "katalog")

# Офлайн-база: ТОЛЬКО реальные артикулы. source="catalog" — строка из официального каталога СИАЛ
# (knowledge_base/catalog_*.json, масса и страница оттуда); source="reference_1797" — позиция из
# выгрузки инженера-конструктора по эталонному заказу 1797 (в распарсенном каталоге без массы).
# Сгенерировано из sial_core (эталон КП50 + КПТ74); выдумывать артикулы здесь запрещено.
CORE_PROFILES = [
    {"art": "КП45303- 3", "purpose": "Стойка, ригель", "mass_kgm": 1.205, "systems": "КП50", "page": 30, "source": "catalog"},
    {"art": "КП45309", "purpose": "Крышка декоративная 12 мм / КП45309-1, КП45310", "mass_kgm": 0.233, "systems": "КП50, КП50К", "page": 30, "source": "catalog"},
    {"art": "КП45310", "purpose": "Крышка декоративная 17 мм / КП45310-1, КП45309", "mass_kgm": 0.288, "systems": "КП50, КП50К", "page": 30, "source": "catalog"},
    {"art": "КП45416", "purpose": "Штапик под заполнение 26 мм в КПТ60, 40 мм в КПТ74", "mass_kgm": 0.282, "systems": "КПТ60, КПТ74", "page": 35, "source": "catalog"},
    {"art": "КП4586", "purpose": "Штапик под заполнение 24 мм в КПТ74, 10 мм в КПТ60", "mass_kgm": 0.354, "systems": "КПТ74, КПТ60", "page": 26, "source": "catalog"},
    {"art": "КП45415", "purpose": "Штапик под заполнение 14 мм в КПТ60, 28 мм в КПТ74", "mass_kgm": 0.341, "systems": "КПТ60, КПТ74", "page": 35, "source": "catalog"},
    {"art": "КПС266", "purpose": "Штапик под заполнение 32 мм в КПТ74, 19 мм в КПТ60", "mass_kgm": 0.325, "systems": "КПТ60, КПТ74", "page": 53, "source": "catalog"},
    {"art": "КПС150", "purpose": "Штапик под заполнение 22 мм в КПТ60, 36 мм в КПТ74", "mass_kgm": 0.317, "systems": "КПТ60, КПТ74", "page": 48, "source": "catalog"},
    {"art": "КП45419", "purpose": "Штапик под заполнение 24 мм в КПТ60, 38 мм в КПТ74", "mass_kgm": 0.295, "systems": "КПТ74, КПТ60", "page": 36, "source": "catalog"},
    {"art": "КП45505", "purpose": "Штапик под заполнение 32 мм в КПТ60, 46 мм в КПТ74", "mass_kgm": 0.256, "systems": "КПТ60, КПТ74", "page": 38, "source": "catalog"},
    {"art": "КПС190", "purpose": "Штапик под заполнение 40 мм в КПТ60, 54 мм в КПТ74", "mass_kgm": 0.271, "systems": "КПТ60, КПТ74", "page": 51, "source": "catalog"},
    {"art": "КП45551", "purpose": "Стойка", "mass_kgm": 2.196, "systems": "КП50", "page": 40, "source": "catalog"},
    {"art": "КП4599", "purpose": "Притвор низа створки двери", "mass_kgm": 0.158, "systems": "КПТ74", "page": 26, "source": "catalog"},
    {"art": "КПС917", "purpose": "Прижим", "mass_kgm": 0.357, "systems": "КП50, КП50К", "page": 83, "source": "catalog"},
    {"art": "КПТ7403", "purpose": "Стойка, ригель", "mass_kgm": 1.76, "systems": "КПТ7403", "page": 181, "source": "catalog"},
    {"art": "КПТ7405", "purpose": "Створка двери наружного открывания", "mass_kgm": 2.05, "systems": "КПТ7405", "page": 181, "source": "catalog"},
    {"art": "КПТ7408", "purpose": "Штульп двухстворчатой двери", "mass_kgm": 1.198, "systems": "КПТ7408", "page": 182, "source": "catalog"},
    {"art": "КПТ7410", "purpose": "Рама двери наружного открывания", "mass_kgm": 1.884, "systems": "КПТ7410", "page": 182, "source": "catalog"},
    {"art": "КПТ7416", "purpose": "Адаптер для установки двери в витраж КП50, КП50К, СФ", "mass_kgm": 1.916, "systems": "КПТ7416", "page": 182, "source": "catalog"},
    {"art": "КПТ7495", "purpose": "Уменьшенный (безбарьерный) порог двери", "mass_kgm": 0.885, "systems": "КПТ7495", "page": 184, "source": "catalog"},
    {"art": "Т50-01", "purpose": "Термовставка ПВХ (22–28 мм)", "mass_kgm": 0.103, "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "Т50-02", "purpose": "Термовставка ПВХ (30–36 мм)", "mass_kgm": 0.123, "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "Т50-04", "purpose": "Штапик", "mass_kgm": 0.07, "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "Т50-06", "purpose": "Термовставка", "mass_kgm": 0.075, "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "Т50-07", "purpose": "Термовставка", "mass_kgm": 0.122, "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "Т50-09", "purpose": "Термовставка", "mass_kgm": 0.219, "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "КПС1345", "purpose": "Штапик под заполнение 4 мм в КПТ60, 18 мм в КПТ74", "mass_kgm": 0.374, "systems": "КПТ60, КПТ74", "page": 103, "source": "catalog"},
    {"art": "КПС880", "purpose": "Штапик 34 мм в КПТ60, 48мм в КПТ74, 52 м в КПТ78", "mass_kgm": 0.252, "systems": "КПТ60, КПТ74, КПТ78", "page": 82, "source": "catalog"},
]

CORE_ACCESSORIES = [
    {"art": "3 х 7 /алюм./", "purpose": "Заклёпка 3 х 7 алюминиевая", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "346.704\\0000", "purpose": "Клей ALU, Cosmofen AL 1:1, А+В, (2х460 г)", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "4,2x19\\DIN7981", "purpose": "Шуруп 4,2x19 мм, DIN7981, полукр.", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "5,5x38\\DIN7981", "purpose": "Шуруп 5,5x38 мм, DIN7981, полукр.", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "DIN 7981 A2 PZ 4,2х19", "purpose": "Винт 4,2х19 Нерж. полукр.", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "DIN 7981 A2 PZ 5,5х55", "purpose": "Винт 5,5х55", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "DIN 7982 A2 PZ 3,5х16", "purpose": "Винт 3,5х16", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "DIN 7982 A2 PZ 4,8х19", "purpose": "Винт 4,8х19", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "", "purpose": "Шпингалет", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "KALE 255+цилиндр 35/55", "purpose": "Замок с боченком", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "SK 10 134", "purpose": "Уплотнитель щёточный", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "d7х36", "purpose": "Штифт d7х36", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "Винт М6х10", "purpose": "Винт М6х10 /ГОСТ 1477-93/", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "Винт М8х14", "purpose": "Винт М8х14 /ГОСТ 1477-93/", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "КП1336-44-с", "purpose": "Закладная 1336 в ригели L=44", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "КП1336-88-с", "purpose": "Закладная 1336 в ригели L=88", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "КП45430-11,8", "purpose": "Закладная 45430 L=11,8", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "КП4584-21,5", "purpose": "Закладная 4584 Т-обр.соед L=21,5", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "КП4585-21,5", "purpose": "Закладная Т-образного соединения L=21,5", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "КПП 12", "purpose": "Заглушка штульпа КПТ74 /левая/", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "КПП 12-01", "purpose": "Заглушка штульпа КПТ74 /правая/", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "КПП-18-2", "purpose": "ПВХ", "systems": "КП50, КП50К, КПТ86, CO, СФ", "page": 22, "source": "catalog"},
    {"art": "КПП-18-3", "purpose": "ПВХ", "systems": "КП50, КП50К, КПТ86, CO, СФ", "page": 22, "source": "catalog"},
    {"art": "КПП-50 (СТН-1013)", "purpose": "Крышка дренажного отверстия", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "КПС 1931 (278)-11,8", "purpose": "Закладная угловая L=11,8", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "КПС 1931 (278)-21", "purpose": "Закладная угловая L=21", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "КПС 1931 (278)-29,6", "purpose": "Закладная угловая L=29,6", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "КПС 714-100", "purpose": "Закладная 714 L=100", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "КПС 741-100", "purpose": "Подкладка опорная КПС 741 L=100 под с/п 44", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "КПУ-06", "purpose": "Уплотнитель притвора дверей", "systems": "КП45, КПТ74", "page": 7, "source": "catalog"},
    {"art": "Петля трехсекционная анкерная", "purpose": "Петля 3-х", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "{GLASS_ART}", "purpose": "{GLASS_NAME}", "systems": "КП50, КПТ74", "page": None, "source": "reference_1797"},
    {"art": "ТПУ-001ММ", "purpose": "Внутренний уплотнитель заполнения", "systems": "КП50, КП50К, КП68, КПТ86, НФС КП", "page": 6, "source": "catalog"},
    {"art": "ТПУ-002ММ", "purpose": "Наружный уплотнитель заполнения", "systems": "КП45, КПТ78, КПТ78EI, КПТ74", "page": 6, "source": "catalog"},
    {"art": "ТПУ-004ММ", "purpose": "Внутренний уплотнитель заполнения", "systems": "КП68, КПТ86, КПТ74, КПТ78, КПТ78EI, КП40, КП45", "page": 6, "source": "catalog"},
    {"art": "ТПУ-007ММ", "purpose": "Наружный уплотнитель заполнения", "systems": "КП50, КП50К", "page": 6, "source": "catalog"},
    {"art": "ТПУ-6001", "purpose": "Внутренний уплотнитель заполнения", "systems": "КП50, КП50К, КПТ86", "page": 6, "source": "catalog"},
]

GOST_MD = """---
title: Правила фильтрации по ГОСТ (СИАЛ)
---
# Фильтрация конструкций по ГОСТ
- **Берём в расчёт (алюминий):** витражи В-…, ОАК, двери ДАН/ДАВ/ДАГ — ГОСТ 21519, 23747, 22233, 33079.
- **Исключаем:**
  - противопожарные (ДПС, ДПМ, EI/EIS, «противопожарн», «огнестойк») — ГОСТ Р 57327, 53307, 30247;
  - деревоалюминиевые — ГОСТ 25097;
  - деревянные (ДГ, ДО, ДВ, ОДО, МДФ, массив) — ГОСТ 475, 6629, 24698, 11214, 24700, 30734;
  - стальные (ДС…, «стальная/металлическая дверь») — ГОСТ 31173;
  - ПВХ (ДПВ, ПВХ, металлопласт) — ГОСТ 30674, 30970;
  - специальные (ДРЗ, ЛП, рентгенозащитные, ворота, рольставни, люки, цельностеклянные, маятниковые) — ГОСТ 31174, 31471.
- Материал учитывается только рядом со словом дверь/окно/блок («пластиковая ручка» не делает дверь ПВХ).
"""

GLAZING_MD = """---
title: Таблица подбора штапиков и термовставок СИАЛ (эталон КП50 + КПТ74)
---
# Подбор заполнения
Термовставка КП50: 22–28 мм — Т50-01; 29–38 мм — Т50-02; 39–56 мм — Т50-09.
Штапик КПТ74 (диапазон 18–54 мм). Нет точной толщины — ближайший больший штапик с предупреждением.

| Толщина, мм | Штапик КПТ74 |
|---:|---|
| 18 | КПС1345 |
| 24 | КП4586 |
| 28 | КП45415 |
| 32 | КПС266 |
| 36 | КПС150 |
| 38 | КП45419 |
| 40 | КП45416 |
| 44 | КП45505 (ближайший больший, 46 мм) |
| 46 | КП45505 |
| 48 | КПС880 |
| 54 | КПС190 |

Таблицы для КП45, КП40, СТ71, СТ65, ST62, КПТ60, КПТ78 — в SKILL.md, раздел 3.2.
"""


def download_kb(url: str, kb_dir: Path) -> bool:
    print(f"[bootstrap] Загружаю базу знаний СИАЛ из {url} ...")
    req = urllib.request.Request(url, headers={"User-Agent": "sial-aluminum-calc/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read()
    kb_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            target = kb_dir / Path(member.filename).name
            if member.filename.startswith("knowledge_base/"):
                rel = Path(member.filename).relative_to("knowledge_base")
                target = kb_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(member.filename))
    print(f"[bootstrap] База знаний успешно распакована в {kb_dir}")
    return True


def create_offline_kb(kb_dir: Path) -> None:
    kb_dir.mkdir(parents=True, exist_ok=True)
    (kb_dir / "01_gost_and_filtering.md").write_text(GOST_MD, encoding="utf-8")
    (kb_dir / "04_glazing_seals_colors.md").write_text(GLAZING_MD, encoding="utf-8")
    (kb_dir / "catalog_profiles.json").write_text(
        json.dumps(CORE_PROFILES, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (kb_dir / "catalog_accessories.json").write_text(
        json.dumps(CORE_ACCESSORIES, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    manifest = {
        "kb_version": "2.1-bootstrap",
        "source": "offline_verified_core",
        "documents": [
            {"file": "01_gost_and_filtering.md", "topic": "gost_filtering"},
            {"file": "04_glazing_seals_colors.md", "topic": "glazing_seals"},
        ],
    }
    (kb_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[bootstrap] Создана автономная верифицированная база знаний в {kb_dir}")


def scrape_sial_catalogs(page_url: str, catalog_dir: Path, max_files: int = 12) -> int:
    """Парсит указанную веб-страницу каталогов СИАЛ и скачивает официальные PDF в catalog/."""
    print(f"[bootstrap] Парсю страницу официальных каталогов СИАЛ: {page_url} ...")
    req = urllib.request.Request(page_url, headers={"User-Agent": "Mozilla/5.0 sial-aluminum-calc/1.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        html = resp.read().decode("utf-8", errors="ignore")
    hrefs = re.findall(r'href=["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\']', html, flags=re.I)
    urls = []
    seen = set()
    for h in hrefs:
        full = urllib.parse.urljoin(page_url, h)
        low = full.lower()
        if full not in seen and any(kw in low for kw in PDF_KEYWORDS):
            seen.add(full)
            urls.append(full)
    if not urls:
        return 0
    catalog_dir.mkdir(parents=True, exist_ok=True)
    downloaded = 0
    for u in urls[:max_files]:
        fname = Path(urllib.parse.urlparse(u).path).name or f"sial_catalog_{downloaded + 1}.pdf"
        dst = catalog_dir / fname
        if not dst.exists():
            try:
                r = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 sial-aluminum-calc/1.0"})
                with urllib.request.urlopen(r, timeout=45) as pdf_resp:
                    dst.write_bytes(pdf_resp.read())
                downloaded += 1
                print(f"[bootstrap] Скачан каталог: {fname}")
            except Exception as exc:
                print(f"[bootstrap] Пропуск {fname}: {exc}")
    return downloaded


def check_required_scripts(work_dir: Path) -> list:
    """Возвращает список отсутствующих расчётных скриптов, которые агент должен создать по SKILL.md."""
    required = ["kb_sial.py", "engine.py", "report.py"]
    return [name for name in required if not (work_dir / name).exists()]


def main() -> int:
    ap = argparse.ArgumentParser(description="Bootstrap SIAL knowledge base")
    ap.add_argument("--target", default="knowledge_base", help="Целевая папка для базы знаний")
    ap.add_argument("--url", default=os.environ.get("SIAL_KB_URL", ""), help="URL на sial_knowledge_base.zip")
    ap.add_argument(
        "--catalog-page",
        default=os.environ.get("SIAL_CATALOG_PAGE", ""),
        help=f"URL страницы каталогов СИАЛ для авто-парсинга PDF (например, {DEFAULT_CATALOG_PAGE})",
    )
    ap.add_argument("--force", action="store_true", help="Пересоздать, даже если база уже есть")
    args = ap.parse_args()

    kb_dir = Path(args.target).resolve()
    work_dir = Path.cwd()
    missing_scripts = check_required_scripts(work_dir)
    if missing_scripts:
        print(f"[bootstrap] Отсутствуют скрипты (агент должен создать их по SKILL.md): {', '.join(missing_scripts)}")

    if not args.force and (kb_dir / "manifest.json").exists() and (kb_dir / "catalog_profiles.json").exists():
        print(f"[bootstrap] База знаний уже на месте: {kb_dir}")
        return 0

    if args.url:
        try:
            if download_kb(args.url, kb_dir):
                return 0
        except Exception as exc:
            print(f"[bootstrap] Не удалось скачать по URL ({exc}), перехожу к следующему шагу...")

    if args.catalog_page and not any(Path("catalog").glob("*.pdf")):
        try:
            scrape_sial_catalogs(args.catalog_page, Path("catalog"))
        except Exception as exc:
            print(f"[bootstrap] Авто-парсинг {args.catalog_page} недоступен ({exc}), перехожу к автономной БЗ...")

    if Path("build_kb.py").exists() and Path("catalog").is_dir() and any(Path("catalog").glob("*.pdf")):
        print("[bootstrap] Найдены официальные PDF в catalog/, запускаю build_kb.py ...")
        res = subprocess.run([sys.executable, "build_kb.py"], check=False)
        if res.returncode == 0 and (kb_dir / "manifest.json").exists():
            return 0

    create_offline_kb(kb_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
