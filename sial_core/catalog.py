# -*- coding: utf-8 -*-
"""
Справочник и правила конструирования СИАЛ (ООО «ЛПЗ «СЕГАЛ»):
  - подбор термовставок и штапиков по толщине заполнения (24–54 мм);
  - универсальный резолвер профилей по catalog_profiles.json (1 642 позиции);
  - верифицированные вычеты ProfStroy 4.19.91 (эталон КП50 + КПТ74).
"""
import json
import re
from pathlib import Path
from typing import List, Optional, Tuple

from sial_core.notices import NoticeCollector
from sial_core import systems as SYS

_KB_DIR = Path(__file__).resolve().parent.parent / "knowledge_base"
_CATALOG_PROFILES_CACHE: Optional[List[dict]] = None
_CATALOG_ACCESSORIES_CACHE: Optional[List[dict]] = None

COLOR_TOKEN = "{COLOR}"
NE = "Неокрашено"

FACADE_PAD = "КПС 741-100"  # подкладка опорная под заполнение — одна на все толщины (эталон 1797)

# GLAZING_BY_THICKNESS (толщина -> термовставка, штапик КПТ74, подкладка) строится ниже из
# systems.py и _THERMO_BY_RANGE — единственного источника, чтобы таблицы не разошлись.

GEOM = {
    "kp50_face": 50,
    "light_rigel_max_span": 1000,
    "facade_glass_bite": 18,
    "pritvor_minus": 60,
    "door_in_vitrage_axis_minus": 25,
    "rama_leaf_h_minus": 59,
    "rama_single_leaf_w_minus": 100,
    "rama_double_leaf_w_minus": 52.5,
    "korobka_leaf_h_minus": 57,
    "korobka_single_leaf_w_minus": 96,
    "korobka_double_leaf_w_minus": 50.5,
    "leaf_face": 93,
    "leaf_glass_bite": 10,
    "leaf_impost_face": 80,
    "threshold_minus": 100,
    "leaf_bottom_gap": 15,
}

# Геометрические параметры и допустимые толщины заполнения по системам СИАЛ (из официальных каталогов)
SYSTEM_GEOM = {
    "КП50":  {"kp50_face": 50, "door_in_vitrage_axis_minus": 25},
    "КП50К": {"kp50_face": 50, "door_in_vitrage_axis_minus": 25},
    "КП45":  {
        "kp50_face": 45, "door_in_vitrage_axis_minus": 22.5,
        "rama_leaf_h_minus": 51, "rama_single_leaf_w_minus": 86, "rama_double_leaf_w_minus": 44.5,
        "korobka_leaf_h_minus": 49, "korobka_single_leaf_w_minus": 82, "korobka_double_leaf_w_minus": 42.5,
        "leaf_face": 80, "leaf_impost_face": 70, "threshold_minus": 86,
    },
    "КП40":  {
        "kp50_face": 40, "door_in_vitrage_axis_minus": 20,
        "rama_leaf_h_minus": 48, "rama_single_leaf_w_minus": 80, "rama_double_leaf_w_minus": 41.0,
        "korobka_leaf_h_minus": 46, "korobka_single_leaf_w_minus": 76, "korobka_double_leaf_w_minus": 39.0,
        "leaf_face": 76, "leaf_impost_face": 66, "threshold_minus": 80,
    },
    "КПТ74": {
        "rama_leaf_h_minus": 59, "rama_single_leaf_w_minus": 100, "rama_double_leaf_w_minus": 52.5,
        "korobka_leaf_h_minus": 57, "korobka_single_leaf_w_minus": 96, "korobka_double_leaf_w_minus": 50.5,
        "leaf_face": 93, "leaf_impost_face": 80, "threshold_minus": 100,
    },
    "СТ71":  {
        "rama_leaf_h_minus": 57, "rama_single_leaf_w_minus": 96, "rama_double_leaf_w_minus": 50.5,
        "korobka_leaf_h_minus": 55, "korobka_single_leaf_w_minus": 92, "korobka_double_leaf_w_minus": 48.5,
        "leaf_face": 90, "leaf_impost_face": 78, "threshold_minus": 96,
    },
    "ST62":  {
        "rama_leaf_h_minus": 55, "rama_single_leaf_w_minus": 92, "rama_double_leaf_w_minus": 48.5,
        "korobka_leaf_h_minus": 53, "korobka_single_leaf_w_minus": 88, "korobka_double_leaf_w_minus": 46.5,
        "leaf_face": 86, "leaf_impost_face": 74, "threshold_minus": 92,
    },
    "КПТ60": {
        "rama_leaf_h_minus": 54, "rama_single_leaf_w_minus": 90, "rama_double_leaf_w_minus": 47.5,
        "korobka_leaf_h_minus": 52, "korobka_single_leaf_w_minus": 86, "korobka_double_leaf_w_minus": 45.5,
        "leaf_face": 85, "leaf_impost_face": 72, "threshold_minus": 90,
    },
}


def get_system_geom(vitrage_sys: str = "СИАЛ КП50", door_sys: str = "СИАЛ КПТ74") -> dict:
    """Возвращает геометрию и вычеты створок под выбранную пару систем СИАЛ."""
    g = dict(GEOM)
    vs = _norm_sys(vitrage_sys) or "КП50"
    ds = _norm_sys(door_sys) or "КПТ74"
    v_ov = SYSTEM_GEOM.get(vs, {})
    for k in ("kp50_face", "door_in_vitrage_axis_minus"):
        if k in v_ov:
            g[k] = v_ov[k]
    d_ov = SYSTEM_GEOM.get(ds, {})
    for k, v in d_ov.items():
        if k not in ("kp50_face", "door_in_vitrage_axis_minus"):
            g[k] = v
    return g


def check_glazing_compatibility(
    vitrage_sys: str,
    door_sys: str,
    glass_info: dict,
    notices: Optional[NoticeCollector] = None,
) -> None:
    """Проверяет, влезает ли выбранная толщина заполнения в выбранные системы СИАЛ (по наличию штапиков в каталоге)."""
    if notices is None:
        return
    thick = int(glass_info.get("thick") or 40)
    for label, sys_name, table in (
        ("витражей", vitrage_sys, SYS.VITRAGE_SYSTEMS),
        ("дверей", door_sys, SYS.DOOR_SYSTEMS),
    ):
        code = _norm_sys(sys_name)
        if code not in table:
            continue
        lo, hi = table[code]["glazing"]
        if thick < lo or thick > hi:
            notices.add(
                "warning",
                "INCOMPATIBLE_GLAZING",
                f"Заполнение толщиной {thick} мм не совместимо с системой {label} СИАЛ {code} "
                f"(допустимо {lo}–{hi} мм по каталогу) — выберите подходящий стеклопакет или тёплую систему.",
            )

# Стандартные покрытия СИАЛ (целые слова) + точный перечень кодов RAL Classic (213 цветов)
STANDARD_COLORS = (
    "белый", "белая", "серебро", "серебристый", "серый", "чёрный", "черный", "коричневый", "антрацит",
    "графит", "шоколад", "анод", "анодированный", "анодирование", "неокрашено", "неокрашенный",
    "без покраски", "декор", "под дерево", "бронза",
)
_RAL_CLASSIC = frozenset(
    [1000, 1001, 1002, 1003, 1004, 1005, 1006, 1007, 1011, 1012, 1013, 1014, 1015, 1016, 1017, 1018, 1019,
     1020, 1021, 1023, 1024, 1026, 1027, 1028, 1032, 1033, 1034, 1035, 1036, 1037,
     2000, 2001, 2002, 2003, 2004, 2005, 2007, 2008, 2009, 2010, 2011, 2012, 2013, 2017,
     3000, 3001, 3002, 3003, 3004, 3005, 3007, 3009, 3011, 3012, 3013, 3014, 3015, 3016, 3017, 3018, 3020,
     3022, 3024, 3026, 3027, 3028, 3031, 3032, 3033,
     4001, 4002, 4003, 4004, 4005, 4006, 4007, 4008, 4009, 4010, 4011, 4012,
     5000, 5001, 5002, 5003, 5004, 5005, 5007, 5008, 5009, 5010, 5011, 5012, 5013, 5014, 5015, 5017, 5018,
     5019, 5020, 5021, 5022, 5023, 5024, 5025, 5026]
    + list(range(6000, 6023)) + [6024, 6025, 6026, 6027, 6028, 6029, 6032, 6033, 6034, 6035, 6036, 6037, 6038, 6039]
    + [7000, 7001, 7002, 7003, 7004, 7005, 7006, 7008, 7009, 7010, 7011, 7012, 7013, 7015, 7016, 7021, 7022,
       7023, 7024, 7026, 7030, 7031, 7032, 7033, 7034, 7035, 7036, 7037, 7038, 7039, 7040, 7042, 7043, 7044,
       7045, 7046, 7047, 7048,
       8000, 8001, 8002, 8003, 8004, 8007, 8008, 8011, 8012, 8014, 8015, 8016, 8017, 8019, 8022, 8023, 8024,
       8025, 8028, 8029,
       9001, 9002, 9003, 9004, 9005, 9006, 9007, 9010, 9011, 9012, 9016, 9017, 9018, 9022, 9023]
)
_STD_RX = re.compile(
    r"(?<![а-яё])(?:бел(?:ый|ая|ое|ые)|сер(?:ый|ая|ое|ые|ебр[а-яё]*)|ч[её]рн[а-яё]*|коричнев[а-яё]*|антрацит[а-яё]*"
    r"|графит[а-яё]*|шоколад[а-яё]*|анод[а-яё]*|неокраш[а-яё]*|без покраски|декор[а-яё]*|под дерево|бронз[а-яё]*)(?![а-яё])",
    re.I,
)
_NEG_RX = re.compile(r"(?<![а-яё])не\s*(?:бел|сер|чёрн|черн|коричн)", re.I)


def ral_code(color: str) -> Optional[int]:
    """Код RAL из строки: 'RAL 7024', 'рал-7024', 'ral7024 мат', '7024' -> 7024."""
    low = str(color or "").lower()
    m = re.search(r"(?:ral|рал)\s*(?:classic\s*)?[-#№:]?\s*(\d{4})(?!\d)", low)
    if not m:
        m = re.fullmatch(r"\s*(\d{4})\s*", low)
    return int(m.group(1)) if m else None


def validate_color(color: str, notices: Optional[NoticeCollector] = None, mark: Optional[str] = None) -> bool:
    """
    Проверяет цвет по точному перечню RAL Classic и стандартным покрытиям СИАЛ.
    Количество материалов от цвета не зависит, поэтому расчёт всегда выполняется (компромисс по умолчанию),
    а пользователь получает понятное предупреждение, если цвет нужно согласовать.
    """
    raw = str(color or "").strip()
    prefix = f"{mark}: " if mark else ""
    code = ral_code(raw)
    if code is not None:
        if code in _RAL_CLASSIC:
            return True
        if notices is not None:
            notices.add(
                "warning",
                "UNVERIFIED_COLOR",
                f"{prefix}Кода RAL {code} нет в палитре RAL Classic — проверьте номер цвета "
                f"(расчёт количеств выполнен, цвет в заявке оставлен как указан).",
                mark=mark,
            )
        return False
    if _STD_RX.search(raw) and not _NEG_RX.search(raw):
        return True
    if notices is not None:
        notices.add(
            "warning",
            "UNVERIFIED_COLOR",
            f"{prefix}Цвет «{raw or 'не указан'}» не найден в палитре RAL Classic и стандартных цветах СИАЛ — "
            f"требуется согласование нестандартной покраски (расчёт количеств выполнен, цвет в заявке оставлен как указан; "
            f"укажите код RAL, например RAL 9016 — белый).",
            mark=mark,
        )
    return False

from sial_core.nesting import DEFAULT_KERF as _KERF  # noqa: E402

CUT = {"kerf": _KERF}  # совместимость фасада kb_sial; раскрой берёт пропил из nesting.DEFAULT_KERF

PROFILES = {
    "КП45303-3": ("Стойка КП50", "RAL 9006", 6000, 1.205),
    "КП45309": ("Крышка горизонтальная", COLOR_TOKEN, 6000, 0.2331),
    "КП45310": ("Крышка вертикальная", COLOR_TOKEN, 6000, 0.280),
    "КП45416": ("Штапик под запол. 26 мм", COLOR_TOKEN, 6000, 0.282),
    "КП4586": ("Штапик под заполнение 24 мм в КПТ74", COLOR_TOKEN, 6000, 0.354),
    "КП45415": ("Штапик под заполнение 28 мм в КПТ74", COLOR_TOKEN, 6000, 0.341),
    "КПС266": ("Штапик под заполнение 32 мм в КПТ74", COLOR_TOKEN, 6000, 0.325),
    "КПС150": ("Штапик под заполнение 36 мм в КПТ74", COLOR_TOKEN, 6000, 0.317),
    "КП45419": ("Штапик под заполнение 38 мм в КПТ74", COLOR_TOKEN, 6000, 0.295),
    "КП45505": ("Штапик под заполнение 46 мм в КПТ74", COLOR_TOKEN, 6000, 0.256),
    "КПС190": ("Штапик под заполнение 54 мм в КПТ74", COLOR_TOKEN, 6000, 0.271),
    "КП45551": ("Стойка-ригель КП50", COLOR_TOKEN, 6000, 2.196),
    "КП4599": ("Притвор створки двери КПТ74", COLOR_TOKEN, 6000, 0.158),
    "КПС 917": ("Держатель", NE, 6000, 0.357),
    "КПТ7403 (6500)": ("Стойка-импост", COLOR_TOKEN, 6500, 1.760),
    "КПТ7405 (6500)": ("Створка", COLOR_TOKEN, 6500, 2.050),
    "КПТ7408 (6500)": ("Штульп", COLOR_TOKEN, 6500, 1.198),
    "КПТ7410 (6500)": ("Коробка", COLOR_TOKEN, 6500, 1.884),
    "КПТ7416 (6500)": ("Рама", COLOR_TOKEN, 6500, 1.925),
    "КПТ7495 (6500)": ("Порог", COLOR_TOKEN, 6500, 0.885),
    "Т50-01": ("Термовставка ПВХ (22–28 мм)", "", 6000, 0.103),
    "Т50-02": ("Термовставка ПВХ (30–36 мм)", "", 6000, 0.123),
    "Т50-04": ("Штапик", "", 6000, 0.070),
    "Т50-06": ("Термовставка", "", 6000, 0.075),
    "Т50-07": ("Термовставка", "", 6000, 0.122),
    "Т50-09": ("Термовставка", "", 6000, 0.219),
}

ACCESSORIES = [
    ("3 х 7 /алюм./", "Заклёпка 3 х 7 алюминиевая", NE, "шт.", "n_double_doors", 4, 0),
    ("346.704\\0000", "Клей ALU, Cosmofen AL 1:1, А+В, (2х460 г)", NE, "мл.", "n_glued_corners", 5, 0),
    ("4,2x19\\DIN7981", "Шуруп 4,2x19 мм, DIN7981, полукр.", NE, "шт.", "n_double_doors", 5, 0),
    ("5,5x38\\DIN7981", "Шуруп 5,5x38 мм, DIN7981, полукр.", NE, "шт.", "n_doors", 4, 0),
    ("DIN 7981 A2 PZ 4,2х19", "Винт 4,2х19 Нерж. полукр.", NE, "шт.", "L_runs_and_leaves", 3.662, 0),
    ("DIN 7981 A2 PZ 5,5х55", "Винт 5,5х55", NE, "шт.", "L_pressure_plate", 4.3868, 0),
    ("DIN 7982 A2 PZ 3,5х16", "Винт 3,5х16", NE, "шт.", "n_all_panes", 4.9375, 0),
    ("DIN 7982 A2 PZ 4,8х19", "Винт 4,8х19", NE, "шт.", "n_main_verticals", 8, 0),
    ("", "Шпингалет", NE, "шт.", "n_double_doors", 2, 0),
    ("KALE 255+цилиндр 35/55", "Замок с боченком", NE, "шт.", "n_doors", 1, 0),
    ("SK 10 134", "Уплотнитель щёточный", NE, "пог.м.", "L_leaf_bottoms", 2.2, 2),
    ("d7х36", "Штифт d7х36", NE, "шт.", "n_leaves", 4, 0),
    ("Винт М6х10", "Винт М6х10 /ГОСТ 1477-93/", NE, "шт.", "n_leaf_impost_ends", 1, 0),
    ("Винт М8х14", "Винт М8х14 /ГОСТ 1477-93/", NE, "шт.", "n_leaf_impost_ends", 1, 0),
    ("КП1336-44-с", "Закладная 1336 в ригели L=44", NE, "шт.", "n_light_member_ends", 1, 0),
    ("КП1336-88-с", "Закладная 1336 в ригели L=88", NE, "шт.", "n_main_rigel_ends", 1, 0),
    ("КП45430-11,8", "Закладная 45430 L=11,8", NE, "шт.", "n_frame_corners", 1, 0),
    ("КП4584-21,5", "Закладная 4584 Т-обр.соед L=21,5", NE, "шт.", "n_leaf_impost_ends", 1, 0),
    ("КП4585-21,5", "Закладная Т-образного соединения L=21,5", NE, "шт.", "n_leaf_impost_ends", 1, 0),
    ("", "Дверная ручка СКОБА", COLOR_TOKEN, "шт.", "n_doors", 1, 0),
    ("КПП 12", "Заглушка штульпа КПТ74 /левая/", NE, "шт.", "n_double_doors", 1, 0),
    ("КПП 12-01", "Заглушка штульпа КПТ74 /правая/", NE, "шт.", "n_double_doors", 1, 0),
    ("КПП-18-2", "Подкладка под стеклопакет", NE, "шт.", "pads_2", 1, 0),
    ("КПП-18-3", "Подкладка под стеклопакет", NE, "шт.", "pads_3", 1, 0),
    ("КПП-50 (СТН-1013)", "Крышка дренажного отверстия", COLOR_TOKEN, "шт.", "n_door_panes", 2, 0),
    ("КПС 1931 (278)-11,8", "Закладная угловая L=11,8", NE, "шт.", "n_leaf_corners", 1, 0),
    ("КПС 1931 (278)-21", "Закладная угловая L=21", NE, "шт.", "n_leaf_corners", 1, 0),
    ("КПС 1931 (278)-29,6", "Закладная угловая L=29,6", NE, "шт.", "n_frame_corners", 1, 0),
    ("КПС 714-100", "Закладная 714 L=100", NE, "шт.", "n_main_verticals", 2, 0),
    ("КПС 741-100", "Подкладка опорная КПС 741 L=100 под с/п 44", NE, "шт.", "n_facade_panes", 2, 0),
    ("КПУ-06", "Уплотнитель притвора двери", NE, "пог.м.", "L_door_rebates", 1.0842, 2),
    ("Петля трехсекционная анкерная", "Петля 3-х", COLOR_TOKEN, "шт.", "n_leaves", 3, 0),
    ("{GLASS_ART}", "{GLASS_NAME}", "Прозрачное", "кв.м.", "S_glass", 1, 2),
    ("ТПУ-001ММ", "Уплотнитель", NE, "пог.м.", "L_pressure_plate", 1.8477, 2),
    ("ТПУ-002ММ", "Уплотнитель под заполнение", NE, "пог.м.", "L_door_glass_perim", 1.1214, 2),
    ("ТПУ-004ММ", "Уплотнитель расклинивающий", NE, "пог.м.", "L_door_glass_perim", 1.4769, 2),
    ("ТПУ-007ММ", "Уплотнитель", NE, "пог.м.", "L_pressure_plate", 1.8477, 2),
    ("ТПУ-6001", "Уплотнитель", NE, "пог.м.", "L_leaf_bottoms", 2.753, 2),
]

PADS = {"facade": (5, 5), "door": (3, 7)}


def _load_catalog_profiles() -> List[dict]:
    global _CATALOG_PROFILES_CACHE
    if _CATALOG_PROFILES_CACHE is None:
        p = _KB_DIR / "catalog_profiles.json"
        _CATALOG_PROFILES_CACHE = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    return _CATALOG_PROFILES_CACHE


def _load_catalog_accessories() -> List[dict]:
    global _CATALOG_ACCESSORIES_CACHE
    if _CATALOG_ACCESSORIES_CACHE is None:
        p = _KB_DIR / "catalog_accessories.json"
        _CATALOG_ACCESSORIES_CACHE = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    return _CATALOG_ACCESSORIES_CACHE


def _art_key(art: str) -> str:
    return re.sub(r"[\s\-]", "", str(art or "")).upper()


_CATALOG_INDEX_CACHE: Optional[dict] = None


def _catalog_index() -> dict:
    global _CATALOG_INDEX_CACHE
    if _CATALOG_INDEX_CACHE is not None:
        return _CATALOG_INDEX_CACHE
    """Индекс каталога: нормализованный артикул -> запись (профили + комплектующие)."""
    idx = {}
    for p in _load_catalog_profiles():
        idx.setdefault(_art_key(p["art"]), {"systems": p.get("systems", ""), "purpose": p.get("purpose", ""),
                                            "mass_kgm": p.get("mass_kgm"), "kind": "profile"})
    for a in _load_catalog_accessories():
        idx.setdefault(_art_key(a["art"]), {"systems": a.get("systems", ""), "purpose": a.get("purpose", ""),
                                            "kind": "accessory"})
    _CATALOG_INDEX_CACHE = idx
    return idx


def _sys_in(code: str, systems_field: str) -> bool:
    field = SYS.norm_sys_list(systems_field)
    return code in field


def _catalog_systems_of(art: str, idx: dict) -> Optional[str]:
    """Системы СИАЛ, к которым каталог относит артикул (по полному артикулу или его основе без длины)."""
    k = _art_key(art)
    if k in idx:
        return idx[k]["systems"]
    base = _art_key(re.split(r"[(]|-\d", str(art))[0])
    if base in idx:
        return idx[base]["systems"]
    return None


# Какой системе принадлежит драйвер комплектующего: двери (d) или витражу (v); прочие — общие.
_DOOR_DRIVERS = {
    "n_double_doors", "n_doors", "L_leaf_bottoms", "n_leaves", "n_leaf_impost_ends", "n_leaf_corners",
    "L_door_rebates", "L_door_glass_perim", "n_door_panes", "n_frame_corners",
}
_VIT_DRIVERS = {"n_light_member_ends", "n_main_rigel_ends", "n_main_verticals", "n_facade_panes", "L_pressure_plate"}

# Ключевые слова назначения, по которым ищется аналог в каталоге целевой системы.
_ACC_ROLE_KW = {
    "КПУ-06": ["уплотнитель притвора дверей", "уплотнитель притвора"],
    "ТПУ-002ММ": ["наружный уплотнитель заполнения"],
    "ТПУ-004ММ": ["внутренний уплотнитель заполнения"],
    "ТПУ-6001": ["внутренний уплотнитель заполнения"],
    "ТПУ-001ММ": ["внутренний уплотнитель заполнения"],
    "ТПУ-007ММ": ["наружный уплотнитель заполнения"],
}
_PROF_ROLE_KW = {
    "КП4584-21,5": ["закладная импостная"],
    "КП4585-21,5": ["закладная импостная"],
    "КП1336-44-с": ["закладная ригельная"],
    "КП1336-88-с": ["закладная ригельная"],
    "КПС 714-100": ["закладная стоечная"],
}


def resolve_system_accessories(
    vitrage_sys: str,
    door_sys: str,
    notices: Optional[NoticeCollector] = None,
) -> List[tuple]:
    """
    Комплектующие под выбранную пару систем.
    КП50 + КПТ74 — эталонный откалиброванный список (55/55).
    Для других систем: каждая системная позиция проверяется по каталогу; если она не относится
    к выбранной системе — подбирается аналог того же назначения из каталога этой системы,
    а если аналога нет — позиция убирается из заявки с явным предупреждением (без выдумывания).
    Крепёж, фурнитура и стеклопакет — общие и остаются.
    """
    vs = _norm_sys(vitrage_sys) or "КП50"
    ds = _norm_sys(door_sys) or "КПТ74"
    if vs not in SYS.VITRAGE_SYSTEMS:
        vs = "КП50"
    if ds not in SYS.DOOR_SYSTEMS:
        ds = "КПТ74"
    if vs == "КП50" and ds == "КПТ74":
        return list(ACCESSORIES)

    idx = _catalog_index()
    cat_acc = _load_catalog_accessories()
    cat_prof = _load_catalog_profiles()

    def _find(sys_code: str, kws: List[str], pool: List[dict]) -> Optional[Tuple[str, str]]:
        cands = [a for a in pool if _sys_in(sys_code, a.get("systems", ""))]
        for kw in kws:
            for a in cands:
                if a.get("purpose", "").lower().startswith(kw):
                    return a["art"], a["purpose"]
            for a in cands:
                if kw in a.get("purpose", "").lower():
                    return a["art"], a["purpose"]
        return None

    out, replaced, dropped = [], [], []
    for row in ACCESSORIES:
        art, name, col, unit, drv, norm, rnd = row
        target = ds if drv in _DOOR_DRIVERS else (vs if drv in _VIT_DRIVERS else None)
        systems = _catalog_systems_of(art, idx) if art and target else None
        if not target or systems is None or _sys_in(target, systems):
            out.append(row)
            continue
        hit = None
        if art in _ACC_ROLE_KW:
            hit = _find(target, _ACC_ROLE_KW[art], cat_acc)
        elif art in _PROF_ROLE_KW:
            hit = _find(target, _PROF_ROLE_KW[art], cat_prof)
        if hit:
            out.append((hit[0], hit[1][:48], col, unit, drv, norm, rnd))
            replaced.append(f"{art} → {hit[0]} ({target})")
        else:
            dropped.append(f"{art} «{name}»")

    if notices is not None:
        if replaced:
            notices.add(
                "info",
                "CATALOG_ACCESSORIES_RESOLVED",
                "Комплектующие заменены на аналоги из каталога выбранной системы: " + "; ".join(replaced) + ".",
            )
        if dropped:
            notices.add(
                "warning",
                "MISSING_ACCESSORY",
                "Для выбранной системы в каталоге СИАЛ нет аналога позиций: " + "; ".join(dropped)
                + " — они исключены из заявки, подберите их вручную по каталогу системы.",
            )
    return out


def _norm_sys(name: str) -> str:
    return SYS.norm_sys(name)


_THERMO_BY_RANGE = (  # термовставки фасада КП50/КП50К по толщине заполнения (каталог Т50)
    (22, 28, "Т50-01"),
    (29, 38, "Т50-02"),
    (39, 56, "Т50-09"),
)

GLAZING_BY_THICKNESS = {
    t: (next(a for lo, hi, a in _THERMO_BY_RANGE if lo <= t <= hi), art, FACADE_PAD)
    for t, art in SYS.DOOR_SYSTEMS["КПТ74"]["beads"].items() if t >= 22
}


def _parse_thickness(raw: str) -> Tuple[Optional[int], int]:
    """Толщина заполнения и число слоёв. '4х14х4х14х4' -> (40, 5); '4М1-16Ar-И4' -> (24, 3); '40 мм' -> (40, 0)."""
    m = re.search(r"(\d{1,3}(?:[.,]\d)?)\s*мм", raw, re.I)
    layers = 0
    body = re.sub(r"(?i)(?<![а-яa-z])с\s*п\s*[одт23]?(?![а-яa-z])", " ", raw)   # «СПО», «СПД», «СП3» — не цифры слоёв
    segs = [s for s in re.split(r"\s*[хx×*\-/+]\s*", body.lower()) if s.strip()]
    nums = []
    for s in segs:
        mm = re.search(r"(\d{1,2})", s)
        if mm:
            nums.append(int(mm.group(1)))
    if 2 <= len(nums) <= 7:
        layers = len(nums)
    if m:
        return int(round(float(m.group(1).replace(",", ".")))), layers
    if layers and 8 <= sum(nums) <= 70:
        return sum(nums), layers
    single = [int(x) for x in re.findall(r"\d+", body)]
    if len(single) == 1 and 4 <= single[0] <= 70:
        return single[0], 0
    return None, 0


def parse_glass(order: dict, notices: Optional[NoticeCollector] = None) -> dict:
    """Извлекает толщину и формулу заполнения; при нетиповом/непонятном вводе явно уведомляет."""
    raw = str(order.get("glass") or "").strip()
    unverified = False
    layers = 0
    if not raw:
        raw = "СПД 40 мм"
        thick = 40
        unverified = True
    else:
        t, layers = _parse_thickness(raw)
        if t is None:
            thick = 40
            unverified = True
        else:
            thick = t

    if unverified and notices is not None:
        notices.add(
            "warning",
            "UNVERIFIED_GLASS",
            f"Формула заполнения «{raw}» не распознана — временно принято базовое заполнение 40 мм (проверьте штапик и термовставку).",
        )

    if (thick < 4 or thick > 56) and notices is not None:
        notices.add(
            "warning",
            "NONSTANDARD_GLASS_THICKNESS",
            f"Нестандартная толщина заполнения ({thick} мм, системы СИАЛ принимают 4–56 мм) — "
            f"подобран ближайший штапик, требуется проверка конструктором.",
        )

    short = order.get("glass_short")
    if not short:
        low = raw.lower()
        if "сэндвич" in low or "сендвич" in low or "панел" in low:
            short = f"Сэндвич {thick} мм"
        elif "спо" in low or layers == 3:
            short = f"СПО {thick} мм"
        elif "спд" in low or layers == 5:
            short = f"СПД {thick} мм"
        elif layers == 7:
            short = f"СП3 {thick} мм"
        elif thick <= 12 and "сп" not in low:
            short = f"Стекло {thick} мм"
        else:
            short = f"СПД {thick} мм"

    pad = FACADE_PAD
    thermo = next((a for lo, hi, a in _THERMO_BY_RANGE if lo <= thick <= hi), "Т50-01" if thick < 22 else "Т50-09")
    bead, bead_t, exact = SYS.pick_bead(SYS.DOOR_SYSTEMS["КПТ74"]["beads"], thick)
    return {"raw": raw, "short": short, "thick": thick, "thermo": thermo, "bead": bead,
            "bead_for": bead_t, "bead_exact": exact, "pad": pad}


def _profile_entry(art: str, bar: int) -> tuple:
    rec = _catalog_index().get(_art_key(art)) or {}
    name = (rec.get("purpose") or art).split("/")[0].strip()[:48]
    return (name, COLOR_TOKEN, bar, float(rec.get("mass_kgm") or 0.0))


_REF_ROLES = {
    "v_mullion": "КП45551", "v_light": "КП45303-3", "v_cap_h": "КП45309", "v_cap_v": "КП45310",
    "v_holder": "КПС 917",
    "d_rama": "КПТ7416 (6500)", "d_korobka": "КПТ7410 (6500)", "d_leaf": "КПТ7405 (6500)",
    "d_impost": "КПТ7403 (6500)", "d_shtulp": "КПТ7408 (6500)", "d_threshold": "КПТ7495 (6500)",
    "d_pritvor": "КП4599",
}


def resolve_system_profiles(
    vitrage_sys: str,
    door_sys: str,
    glass_info: dict,
    notices: Optional[NoticeCollector] = None,
) -> Tuple[dict, dict, List[str]]:
    """
    Подбор профилей по проверенному справочнику систем (sial_core/systems.py).
    Роль без профиля в каталоге системы -> None + явное предупреждение MISSING_PROFILE.
    Неизвестная система -> базовая КП50/КПТ74 + предупреждение UNVERIFIED_SYSTEM.
    """
    vs = _norm_sys(vitrage_sys) or "КП50"
    ds = _norm_sys(door_sys) or "КПТ74"
    thick = int(glass_info.get("thick") or 40)

    role_art = dict(_REF_ROLES)
    role_art["v_thermo"] = glass_info["thermo"]
    role_art["v_bead"] = glass_info["bead"]   # эталонная привязка штапика КПТ74 к погонажу фасада
    role_art["v_facade_bead"] = None
    role_art["d_glass_bead"] = None
    role_art["thermal_facade"] = True
    dyn_profiles = dict(PROFILES)
    notes: List[str] = []

    def _say(level: str, code: str, msg: str) -> None:
        notes.append(msg)
        if notices is not None:
            notices.add(level, code, msg)

    # ---------------- витраж
    if vs in SYS.VITRAGE_SYSTEMS:
        cfg = SYS.VITRAGE_SYSTEMS[vs]
        if vs != "КП50":
            role_art.update(cfg["roles"])
            for r, art in cfg["roles"].items():
                if art and art not in dyn_profiles:
                    dyn_profiles[art] = _profile_entry(art, 6000)
            _say("info", "CATALOG_SYSTEM_RESOLVED",
                 f"Витраж {cfg['title']}: стойка {role_art['v_mullion']}, ригель {role_art['v_light']} — артикулы из каталога СИАЛ.")
        if not cfg["thermal"]:
            role_art["thermal_facade"] = False
            role_art["v_thermo"] = None
            role_art["v_bead"] = None
            fb, fb_t, exact = SYS.pick_bead(cfg["facade_beads"], thick)
            role_art["v_facade_bead"] = fb
            if fb not in dyn_profiles:
                e = _profile_entry(fb, 6000)
                dyn_profiles[fb] = (f"Штапик витража под заполнение {fb_t} мм", e[1], e[2], e[3])
            _say("info", "COLD_SYSTEM",
                 f"{vs} — холодная система: стекло крепится штапиком {fb}, термовставки Т50 и прижимные планки не применяются.")
            if not exact:
                _say("warning", "BEAD_APPROX",
                     f"Витраж {vs}: штапика под {thick} мм нет в каталоге — принят штапик {fb} под {fb_t} мм, проверьте посадку стекла.")
    else:
        _say("warning", "UNVERIFIED_SYSTEM",
             f"Система витражей «{vitrage_sys}» не найдена в каталоге СИАЛ — использован базовый КП50 (расчёт ориентировочный).")

    # ---------------- двери
    if ds in SYS.DOOR_SYSTEMS:
        cfg = SYS.DOOR_SYSTEMS[ds]
        if ds != "КПТ74":
            role_art.update(cfg["roles"])
            for r, art in cfg["roles"].items():
                if art and art not in dyn_profiles:
                    dyn_profiles[art] = _profile_entry(art, cfg["bar"])
            missing = [SYS.ROLE_TITLES[r] for r, a in cfg["roles"].items() if not a]
            _say("info", "CATALOG_SYSTEM_RESOLVED",
                 f"Двери {cfg['title']}: рама {role_art['d_korobka']}, створка {role_art['d_leaf']} — артикулы из каталога СИАЛ.")
            if missing:
                _say("warning", "MISSING_PROFILE",
                     f"В каталоге {ds} не найден профиль: {', '.join(missing)} — позиция не включена в заявку, подберите её вручную.")
        if ds != "КПТ74" or not role_art["thermal_facade"]:
            role_art["v_bead"] = None
            db, db_t, exact = SYS.pick_bead(cfg["beads"], thick)
            role_art["d_glass_bead"] = db
            if db not in dyn_profiles or db == role_art.get("v_facade_bead"):
                e = _profile_entry(db, 6000)
                label = "Штапик" if db == role_art.get("v_facade_bead") else "Штапик створки"
                dyn_profiles[db] = (f"{label} под заполнение {db_t} мм", e[1], e[2], e[3])
        else:
            db_t, exact, db = glass_info.get("bead_for"), glass_info.get("bead_exact", True), glass_info["bead"]
            if db and db not in dyn_profiles:  # штапик КПТ74 вне эталона 1797 (18, 48 мм) — строка из каталога
                e = _profile_entry(db, 6000)
                dyn_profiles[db] = (f"Штапик под заполнение {db_t} мм в КПТ74", e[1], e[2], e[3])
        if not exact:
            _say("warning", "BEAD_APPROX",
                 f"Двери {ds}: штапика под {thick} мм нет в каталоге — принят штапик {db} под {db_t} мм, проверьте посадку стекла.")
    elif ds in SYS.NON_DOOR_SYSTEMS:
        _say("warning", "UNVERIFIED_SYSTEM",
             f"«{door_sys}» — система СИАЛ для окон/створок, а не для дверей — двери рассчитаны в базовой КПТ74 (уточните систему дверей).")
    else:
        _say("warning", "UNVERIFIED_SYSTEM",
             f"Система дверей «{door_sys}» не найдена в каталоге СИАЛ — использован базовый КПТ74 (расчёт ориентировочный).")

    ref_v = SYS.VITRAGE_SYSTEMS.get(vs, {}).get("verified", True)
    ref_d = SYS.DOOR_SYSTEMS.get(ds, {}).get("verified", True)
    if not (ref_v and ref_d):
        not_ref = [s for s, ok in ((vs, ref_v), (ds, ref_d)) if not ok]
        _say("warning", "ESTIMATED_GEOMETRY",
             f"Для {', '.join(not_ref)} артикулы взяты из каталога СИАЛ, но вычеты на створки и стекло не сверены "
             f"с ПрофСтрой (эталон сверен только для КП50 + КПТ74) — размеры заготовок проверить конструктором.")

    return role_art, dyn_profiles, notes


def linear_companions(glass_info: dict) -> List[Tuple[str, str]]:
    """Погонажные профили-спутники с учётом выбранной толщины заполнения."""
    return [
        ("КП45310", "vert_caps"),
        ("КП45309", "hor_caps"),
        ("КПС 917", "pressure_plate"),
        (glass_info["thermo"], "pressure_plate"),
        (glass_info["bead"], "pressure_plate"),
        ("Т50-06", "facade_perimeter"),
        ("Т50-07", "facade_perimeter"),
        ("Т50-04", "rama_frames"),
    ]
