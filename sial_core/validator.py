# -*- coding: utf-8 -*-
"""Защитная нормализация и валидация JSON-заказа с прямыми уведомлениями о проблемах."""
from typing import List, Optional, Tuple

from sial_core.gost_filter import detect_non_aluminum_reason, gost_conflict
from sial_core.notices import NoticeCollector

MIN_LEAF_WARN = 550
MAX_LEAF_WARN = 1200


def _try_num(v) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        return float(str(v).replace(",", ".").strip())
    except Exception:
        return None


def _num(v, default: float) -> float:
    parsed = _try_num(v)
    return float(default) if parsed is None else parsed


def _norm_fill(v) -> Optional[str]:
    """'sandwich' / 'сэндвич' / 'панель' / True -> 'sandwich'; 'same' / 'стекло' / False -> 'same'; пусто -> None."""
    if v is None or v == "":
        return None
    if v is True:
        return "sandwich"
    s = str(v).strip().lower()
    if any(k in s for k in ("sand", "сэнд", "сенд", "панел", "глух")):
        return "sandwich"
    return "same"


def _apply_door_wishes(mark: str, d: dict, parts: List[int], nc: NoticeCollector) -> List[int]:
    """Пожелания по двери (створки, ленивая сторона, открывание) с компромиссом по умолчанию и уведомлением."""
    if len(parts) > 2:
        total = sum(parts)
        new = [total - total // 2, total // 2]
        nc.add(
            "warning",
            "UNSUPPORTED_LEAF_COUNT",
            f"{mark}: указано {len(parts)} створки — двери СИАЛ бывают одно- или двупольными; "
            f"принята двупольная {new} (боковые глухие части задайте отдельной секцией витража).",
            mark=mark,
        )
        parts = new
    raw_lazy = str(d.get("lazy_side") or "").strip().lower()
    lazy = {"left": "left", "лев": "left", "слева": "left", "right": "right", "прав": "right", "справа": "right"}
    lazy = next((v for k, v in lazy.items() if raw_lazy.startswith(k)), None)
    if len(parts) == 1:
        if lazy:
            nc.add("info", "LAZY_SIDE_IGNORED",
                   f"{mark}: однопольная дверь — пожелание «пассивная створка {raw_lazy}» не применимо и пропущено.", mark=mark)
        d.pop("lazy_side", None)
    elif len(parts) == 2:
        auto = "right" if parts[1] < parts[0] else "left"
        if lazy is None:
            d["lazy_side"] = auto
        else:
            d["lazy_side"] = lazy
            if parts[0] != parts[1] and lazy != auto:
                nc.add("warning", "LAZY_SIDE_WIDER",
                       f"{mark}: по пожеланию пассивная створка — {'правая' if lazy == 'right' else 'левая'}, "
                       f"но она шире активной ({parts}) — выполнено как указано, проверьте по чертежу.", mark=mark)
    opening = str(d.get("opening") or "").strip().lower()
    if opening and any(k in opening for k in ("in", "внутр")) and "out" not in opening:
        nc.add("warning", "UNSUPPORTED_OPENING",
               f"{mark}: открывание внутрь в расчёте не поддерживается — посчитано как наружное (профили створки "
               f"и рамы внутреннего открывания подберите по каталогу системы).", mark=mark)
    return parts


def _check_leaf_widths(mark: str, parts: List[int], nc: NoticeCollector) -> None:
    for idx, pw in enumerate(parts, 1):
        if pw < MIN_LEAF_WARN:
            nc.add(
                "warning",
                "NARROW_LEAF",
                f"{mark}: створка №{idx} слишком узкая ({pw} мм < {MIN_LEAF_WARN} мм) — проверьте габарит проёма.",
                mark=mark,
            )
        elif pw > MAX_LEAF_WARN:
            nc.add(
                "warning",
                "OVERSIZED_LEAF",
                f"{mark}: створка №{idx} шире {MAX_LEAF_WARN} мм ({pw} мм) — повышенная нагрузка на петли, требуется проверка конструктором.",
                mark=mark,
            )


def _clamp_impost(mark: str, raw_val, height: int, nc: NoticeCollector) -> int:
    imp = int(round(_num(raw_val, 900)))
    if imp < 250 or imp >= height - 250:
        fixed = max(300, min(900, height // 2))
        nc.add(
            "warning",
            "INVALID_IMPOST_HEIGHT",
            f"{mark}: высота импоста ({imp} мм) несовместима с высотой двери ({height} мм) — скорректирована до {fixed} мм.",
            mark=mark,
        )
        return fixed
    return imp


def normalize_order_with_notices(order: dict) -> Tuple[dict, NoticeCollector]:
    """
    Валидирует и нормализует JSON заказа от ИИ.
    Всегда возвращает (clean_order, NoticeCollector) и никогда не падает на битых данных.
    """
    nc = NoticeCollector()
    if not isinstance(order, dict):
        nc.add("error", "INVALID_PAYLOAD", "Передан некорректный формат заказа (ожидался JSON-объект).")
        order = {}

    order.setdefault("order", "AI-001")
    order.setdefault("object", "Расчёт по чертежу")
    order["color"] = str(order.get("color") or "Белый").strip()
    order["glass"] = str(order.get("glass") or "4х14х4х14х4 (40мм)").strip()
    order.setdefault("excluded", [])
    order["bottom_fill"] = _norm_fill(order.get("bottom_fill")) or "same"

    clean_prods: List[dict] = []
    excl_list = list(order.get("excluded") or [])
    excl_marks = {str(e.get("mark") or "") for e in excl_list if isinstance(e, dict)}
    seen_marks: set = set()

    for idx, raw in enumerate(order.get("products") or [], 1):
        if not isinstance(raw, dict):
            continue
        p = dict(raw)
        mark = str(p.get("mark") or f"Изд-{idx}")
        p["mark"] = mark

        non_al = detect_non_aluminum_reason(p)
        if non_al:
            if mark not in excl_marks:
                excl_list.append({"mark": mark, "reason": non_al})
                excl_marks.add(mark)
            nc.add("info", "GOST_EXCLUDED", f"{mark}: автоматически исключено фильтром ГОСТ ({non_al})", mark=mark)
            continue

        conflict = gost_conflict(p)
        if conflict:
            nc.add("warning", "GOST_CONFLICT", f"{mark}: {conflict}.", mark=mark)

        if mark in seen_marks:
            nc.add("warning", "DUPLICATE_MARK", f"{mark}: марка встречается в заказе повторно — проверьте, нет ли дубля.", mark=mark)
        seen_marks.add(mark)

        kind = str(p.get("kind") or ("vitrage" if p.get("bays") else "door")).lower()
        p["kind"] = "vitrage" if "vit" in kind or "витраж" in kind else "door"

        raw_qty = _try_num(p.get("qty"))
        if raw_qty is not None and raw_qty <= 0:
            nc.add("warning", "INVALID_QTY", f"{mark}: указано некорректное количество ({raw_qty}) — принято 1 шт.", mark=mark)
        p["qty"] = max(1, int(round(raw_qty if raw_qty is not None else 1)))

        raw_w = _try_num(p.get("W"))
        raw_h = _try_num(p.get("H"))
        def_w = 1000 if p["kind"] == "door" else 3000
        def_h = 2100 if p["kind"] == "door" else 2740
        if raw_w is None or raw_w <= 0 or raw_h is None or raw_h <= 0:
            nc.add(
                "warning",
                "INVALID_DIMENSIONS",
                f"{mark}: отсутствуют или некорректны габариты (W={p.get('W')}, H={p.get('H')}) — "
                f"подставлены типовые значения, расчёт НЕДОСТОВЕРЕН до правки размеров.",
                mark=mark,
            )
        W = max(400, int(round(raw_w if (raw_w is not None and raw_w > 0) else def_w)))
        H = max(500, int(round(raw_h if (raw_h is not None and raw_h > 0) else def_h)))
        p["W"], p["H"] = W, H

        if p["kind"] == "vitrage":
            p.setdefault("system", "СИАЛ КП50")
            dh = int(round(_num(p.get("door_height"), min(2100, H - 300))))
            if dh >= H - 100:
                dh = max(1800, H - 400)
            p["door_height"] = dh

            rows = p.get("rows_from_top")
            if not isinstance(rows, list) or not rows:
                top_r = max(250, H - dh)
                rem = max(300, dh - 900)
                rows = [top_r, rem // 2, rem - rem // 2, 900] if dh > 1400 else [top_r, dh]
                nc.add(
                    "warning",
                    "ASSUMED_ROWS",
                    f"{mark}: модель не указала разбивку по высоте (rows_from_top) — применена типовая {rows}",
                    mark=mark,
                )
            else:
                rows = [max(150, int(round(_num(x, 600)))) for x in rows]
                if sum(rows) != H:
                    diff = H - sum(rows)
                    rows[0] = max(200, rows[0] + diff)
                    nc.add(
                        "warning",
                        "GEOMETRY_MISMATCH",
                        f"{mark}: сумма высот рядов скорректирована под H={H}",
                        mark=mark,
                    )
            p["rows_from_top"] = rows

            bays = p.get("bays")
            if not isinstance(bays, list) or not bays:
                bays = [{"w": W}]
                nc.add(
                    "warning",
                    "ASSUMED_BAYS",
                    f"{mark}: модель не указала секции (bays) — принято одно поле {W} мм",
                    mark=mark,
                )
            clean_bays = []
            for b in bays:
                if not isinstance(b, dict):
                    continue
                bw = max(200, int(round(_num(b.get("w"), 900))))
                nb = {"w": bw}
                if isinstance(b.get("door"), dict):
                    dd = dict(b["door"])
                    dd.setdefault("system", "СИАЛ КПТ74")
                    dd["impost_from_bottom"] = _clamp_impost(mark, dd.get("impost_from_bottom"), dh, nc)
                    parts = dd.get("parts")
                    if not isinstance(parts, list) or not parts:
                        parts = [bw // 2, bw - bw // 2] if bw >= 1200 else [bw]
                        nc.add("warning", "ASSUMED_LEAFS", f"{mark}: не указана разбивка створок встроенной двери — принято {parts}", mark=mark)
                    else:
                        parts = [max(300, int(round(_num(x, bw // 2)))) for x in parts]
                    parts = _apply_door_wishes(mark, dd, parts, nc)
                    _check_leaf_widths(mark, parts, nc)
                    dd["parts"] = parts
                    nb["door"] = dd
                clean_bays.append(nb)

            if sum(b["w"] for b in clean_bays) != W:
                old_w = W
                p["W"] = sum(b["w"] for b in clean_bays)
                nc.add(
                    "warning",
                    "GEOMETRY_MISMATCH",
                    f"{mark}: сумма секций ({p['W']}) отличалась от W ({old_w}) — W синхронизирована с секциями",
                    mark=mark,
                )
            p["bays"] = clean_bays
        else:
            p.setdefault("system", "СИАЛ КПТ74")
            p["impost_from_bottom"] = _clamp_impost(mark, p.get("impost_from_bottom"), H, nc)
            parts = p.get("parts")
            if not isinstance(parts, list) or not parts:
                parts = [W] if W <= 1200 else [500, W - 500]
                nc.add("warning", "ASSUMED_LEAFS", f"{mark}: не указана разбивка створок двери — принято {parts}", mark=mark)
            else:
                parts = [max(300, int(round(_num(x, W)))) for x in parts]
            parts = _apply_door_wishes(mark, p, parts, nc)
            if sum(parts) != W:
                if len(parts) == 1:
                    parts = [W]
                else:
                    k = W / sum(parts)
                    fixed = [int(round(parts[0] * k))]
                    fixed.append(W - fixed[0])
                    nc.add("warning", "GEOMETRY_MISMATCH",
                           f"{mark}: сумма створок {parts} = {sum(parts)} мм не равна ширине двери {W} мм — "
                           f"створки пропорционально приведены к {fixed}.", mark=mark)
                    parts = fixed
            _check_leaf_widths(mark, parts, nc)
            p["parts"] = parts
            if H > 2600:
                nc.add("warning", "OVERSIZED_LEAF_HEIGHT",
                       f"{mark}: высота двери {H} мм больше типовой (до 2600 мм) — проверьте петли и жёсткость створки, "
                       f"при необходимости вынесите верх во фрамугу.", mark=mark)

        bf = _norm_fill(p.get("bottom_fill"))
        if bf:
            p["bottom_fill"] = bf
        else:
            p.pop("bottom_fill", None)

        if p.get("note"):
            nc.add("info", "ITEM_NOTE", f"{mark}: {p['note']}", mark=mark)
        clean_prods.append(p)

    if not clean_prods:
        nc.add(
            "error",
            "INSUFFICIENT_DATA",
            "Недостаточно данных для расчёта: в заказе нет ни одной алюминиевой конструкции СИАЛ (ГОСТ 21519). "
            "Проверьте чертёж или вкладку «Исключено из расчёта».",
        )

    order["products"] = clean_prods
    order["excluded"] = excl_list
    return order, nc


def normalize_order(order: dict) -> Tuple[dict, List[str]]:
    """Обратно-совместимая обёртка: возвращает (clean_order, list[str] предупреждений)."""
    clean, nc = normalize_order_with_notices(order)
    return clean, nc.to_strings()
