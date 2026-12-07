# -*- coding: utf-8 -*-
"""Блочный монолит ИИ-конструктора СИАЛ (sial_core)."""
from sial_core.notices import Notice, NoticeCollector
from sial_core.gost_filter import detect_non_aluminum_reason
from sial_core.catalog import (
    ACCESSORIES,
    COLOR_TOKEN,
    CUT,
    GEOM,
    GLAZING_BY_THICKNESS,
    NE,
    PADS,
    PROFILES,
    SYSTEM_GEOM,
    check_glazing_compatibility,
    get_system_geom,
    linear_companions,
    parse_glass,
    resolve_system_accessories,
    resolve_system_profiles,
    validate_color,
)
from sial_core.nesting import nest
from sial_core.validator import normalize_order, normalize_order_with_notices
from sial_core.calculator import Calc, run

__all__ = [
    "ACCESSORIES",
    "COLOR_TOKEN",
    "CUT",
    "Calc",
    "GEOM",
    "GLAZING_BY_THICKNESS",
    "NE",
    "Notice",
    "NoticeCollector",
    "PADS",
    "PROFILES",
    "detect_non_aluminum_reason",
    "linear_companions",
    "nest",
    "normalize_order",
    "normalize_order_with_notices",
    "parse_glass",
    "resolve_system_profiles",
    "run",
]
