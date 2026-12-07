# -*- coding: utf-8 -*-
"""
Расчётный движок СИАЛ: валидация заказа -> расчёт геометрии (ПрофСтрой 4.19.91) ->
раскрой хлыстов FFD -> заявка на материал + уведомления пользователю.
"""
import math
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from sial_core import catalog as KB
from sial_core.nesting import nest
from sial_core.notices import NoticeCollector
from sial_core.validator import normalize_order_with_notices

G = KB.GEOM
F = G["kp50_face"]


class Calc:
    """Аккумулятор раскроя профилей, стеклопакетов и драйверов комплектующих."""

    def __init__(
        self,
        role_art: Optional[dict] = None,
        bottom_fill: str = "same",
        default_color: str = "Белый",
        notices: Optional[NoticeCollector] = None,
        geom: Optional[dict] = None,
    ) -> None:
        self.R = role_art or {}
        self.G = geom if geom is not None else dict(G)
        self.F = self.G["kp50_face"]
        self.bottom_fill = bottom_fill
        self.default_color = default_color
        self.cur_color = default_color
        self.notices = notices if notices is not None else NoticeCollector()
        self.sys_notes: List[str] = []
        self.pieces: Dict[Tuple[str, str], List[float]] = defaultdict(list)
        self.d: Dict[str, float] = defaultdict(float)
        self.glass: List[tuple] = []
        self.items: List[dict] = []
        self.lin: Dict[Tuple[str, str], List[float]] = defaultdict(list)

    def _r(self, role: str, fallback: str) -> Optional[str]:
        # None в справочнике = профиль роли отсутствует в каталоге системы (о чём уже сообщено пользователю)
        return self.R.get(role, fallback)

    def add(self, art: Optional[str], length: float, n: int = 1, group: Optional[str] = None) -> None:
        for _ in range(int(n)):
            if art:
                self.pieces[(art, self.cur_color)].append(round(length, 1))
            if group:
                self.lin[(group, self.cur_color)].append(round(length, 1))

    def pane(self, mark: str, w: float, h: float, n: int, kind: str, is_sandwich: bool = False) -> None:
        if w <= 0 or h <= 0:
            self.notices.add(
                "warning",
                "DEGENERATE_PANE",
                f"{mark}: расчётный размер заполнения оказался ≤ 0 мм ({round(w)}×{round(h)}) — ячейка пропущена, проверьте размеры.",
                mark=mark,
            )
            return
        self.glass.append((mark, round(w), round(h), n, kind, is_sandwich))
        # погонаж кромок заполнения — для штапиков холодных систем и дверей не-КПТ74
        self.lin[(f"{kind}_glass_edges", self.cur_color)] += [round(w, 1), round(w, 1), round(h, 1), round(h, 1)] * n
        if kind == "facade":
            self.d["n_facade_panes"] += n
            self.d["L_facade_glass_perim"] += 2 * (w + h) / 1000 * n
        else:
            self.d["n_door_panes"] += n
            self.d["L_door_glass_perim"] += 2 * (w + h) / 1000 * n

    def door(
        self,
        mark: str,
        fw: float,
        fh: float,
        parts: List[float],
        impost_z: float,
        frame: str,
        n: int,
    ) -> Tuple[List[float], float]:
        """Расчёт двери (встроенная в раму или отдельностоящая в коробке) по геометрии выбранной системы."""
        g = self.G
        art_frame = self._r("d_rama", "КПТ7416 (6500)") if frame == "рама" else self._r("d_korobka", "КПТ7410 (6500)")
        grp = "rama_frames" if frame == "рама" else "korobka_frames"
        self.add(art_frame, fh, 2 * n, grp)
        self.add(art_frame, fw, 1 * n, grp)
        self.lin[("door_frames", self.cur_color)] += [fh, fh, fw] * n
        self.add(self._r("d_threshold", "КПТ7495 (6500)"), max(100.0, fw - g["threshold_minus"]), n)

        if frame == "рама":
            lh = fh - g["rama_leaf_h_minus"]
            if len(parts) == 1:
                leaves = [fw - g["rama_single_leaf_w_minus"]]
            else:
                k = fw / sum(parts)
                leaves = [p * k - g["rama_double_leaf_w_minus"] for p in parts]
        else:
            lh = fh - g["korobka_leaf_h_minus"]
            if len(parts) == 1:
                leaves = [fw - g["korobka_single_leaf_w_minus"]]
            else:
                leaves = [p - g["korobka_double_leaf_w_minus"] for p in parts]

        for lw in leaves:
            self.add(self._r("d_leaf", "КПТ7405 (6500)"), lh, 2 * n)
            self.add(self._r("d_leaf", "КПТ7405 (6500)"), lw, 2 * n)
            self.add(self._r("d_impost", "КПТ7403 (6500)"), max(50.0, lw - 2 * g["leaf_face"] + 2 * 23), n)
            gw = lw - 2 * (g["leaf_face"] - g["leaf_glass_bite"])
            z0 = g["leaf_bottom_gap"]
            half = g["leaf_impost_face"] / 2 - g["leaf_glass_bite"]
            edge = g["leaf_face"] - g["leaf_glass_bite"]
            h_low = impost_z - z0 - edge - half
            h_up = (z0 + lh) - impost_z - edge - half
            self.pane(mark, gw, h_up, n, "door", is_sandwich=False)
            self.pane(mark, gw, h_low, n, "door", is_sandwich=(self.bottom_fill == "sandwich"))
            self.d["L_leaf_bottoms"] += lw / 1000 * n
            self.d["L_door_rebates"] += 2 * (lw + lh) / 1000 * n

        if len(leaves) == 2:
            self.add(self._r("d_shtulp", "КПТ7408 (6500)"), lh, n)
            self.add(self._r("d_pritvor", "КП4599"), max(50.0, lh - g["pritvor_minus"]), n)
            self.d["n_double_doors"] += n

        self.d["L_door_rebates"] += (2 * fh + fw) / 1000 * n
        nl = len(leaves)
        self.d["n_doors"] += n
        self.d["n_leaves"] += nl * n
        self.d["n_leaf_corners"] += 4 * nl * n
        self.d["n_leaf_impost_ends"] += 2 * nl * n
        self.d["n_frame_corners"] += 2 * n
        self.d["L_leaf_perim"] += sum(2 * (lw + lh) for lw in leaves) / 1000 * n
        return leaves, lh

    def vitrage(self, p: dict) -> None:
        """Расчёт фасадного витража (включая встроенные двери и фрамуги) по геометрии выбранной системы."""
        g, face = self.G, self.F
        n, H = p["qty"], p["H"]
        rows = p["rows_from_top"]
        bays = p["bays"]
        mark = p["mark"]
        a_mul = self._r("v_mullion", "КП45551")
        a_lgt = self._r("v_light", "КП45303-3")

        self.add(a_mul, H, (len(bays) + 1) * n, "pressure_plate")
        self.lin[("vert_caps", self.cur_color)] += [H] * (len(bays) + 1) * n
        self.lin[("facade_perimeter", self.cur_color)] += [H] * 2 * n
        self.d["n_main_verticals"] += (len(bays) + 1) * n

        for i, b in enumerate(bays):
            l_off = face if i == 0 else face / 2
            r_off = face if i == len(bays) - 1 else face / 2
            s = b["w"] - l_off - r_off
            if "door" in b:
                dh = p["door_height"]
                tr = H - dh
                self.add(a_mul, s, 2 * n, "pressure_plate")
                self.lin[("hor_caps", self.cur_color)] += [s] * 2 * n
                self.lin[("facade_perimeter", self.cur_color)] += [s] * n
                self.d["n_main_rigel_ends"] += 4 * n

                th = tr - face - face / 2
                self.add(a_lgt, th, n, "pressure_plate")
                self.lin[("hor_caps", self.cur_color)] += [th] * n
                self.d["n_light_member_ends"] += 2 * n
                self.d["vert_light"] += th * n

                pw = (s - face) / 2
                bite = g["facade_glass_bite"]
                self.pane(mark, pw + 2 * bite, th + 2 * bite, 2 * n, "facade")

                fh = dh - g["door_in_vitrage_axis_minus"]
                self.door(mark, s, fh, b["door"]["parts"], b["door"]["impost_from_bottom"], "рама", n)
            else:
                levels = len(rows) + 1
                for k in range(levels):
                    edge = k in (0, levels - 1)
                    self.lin[("hor_caps", self.cur_color)] += [s] * n
                    if edge:
                        self.lin[("facade_perimeter", self.cur_color)] += [s] * n
                    if edge or s > g["light_rigel_max_span"]:
                        self.add(a_mul, s, n, "pressure_plate")
                        self.d["n_main_rigel_ends"] += 2 * n
                    else:
                        self.add(a_lgt, s, n, "pressure_plate")
                        self.d["n_light_member_ends"] += 2 * n
                for k, rh in enumerate(rows):
                    t_off = face if k == 0 else face / 2
                    bt_off = face if k == len(rows) - 1 else face / 2
                    ch = rh - t_off - bt_off
                    bite = g["facade_glass_bite"]
                    self.pane(mark, s + 2 * bite, ch + 2 * bite, n, "facade")
        self.items.append(p)

    def standalone_door(self, p: dict) -> None:
        self.door(p["mark"], p["W"], p["H"], p["parts"], p["impost_from_bottom"], "коробка", p["qty"])
        self.items.append(p)

    def finish(self, glass_info: dict) -> None:
        d = self.d
        d["n_all_panes"] = d["n_facade_panes"] + d["n_door_panes"]
        d["n_glued_corners"] = d["n_leaf_corners"] + d["n_frame_corners"]
        d["L_pressure_plate"] = sum(L for (g, _), lst in self.lin.items() if g == "pressure_plate" for L in lst) / 1000
        d["L_runs_and_leaves"] = d["L_pressure_plate"] + d["L_leaf_perim"]
        d["S_glass"] = sum(w * h * n for _, w, h, n, _, sw in self.glass if not sw) / 1e6
        d["S_sandwich"] = sum(w * h * n for _, w, h, n, _, sw in self.glass if sw) / 1e6
        pf, pd = KB.PADS["facade"], KB.PADS["door"]
        d["pads_2"] = d["n_facade_panes"] * pf[0] + d["n_door_panes"] * pd[0]
        d["pads_3"] = d["n_facade_panes"] * pf[1] + d["n_door_panes"] * pd[1]

        thermal = self.R.get("thermal_facade", True)
        companions = [
            (self._r("v_cap_v", "КП45310"), "vert_caps"),
            (self._r("v_cap_h", "КП45309"), "hor_caps"),
            (self._r("v_holder", "КПС 917"), "pressure_plate"),
            (self._r("v_thermo", glass_info["thermo"]), "pressure_plate"),
            (self._r("v_bead", glass_info["bead"]), "pressure_plate"),
            (self._r("v_facade_bead", None), "facade_glass_edges"),
            (self._r("d_glass_bead", None), "door_glass_edges"),
        ]
        if thermal:
            companions += [("Т50-06", "facade_perimeter"), ("Т50-07", "facade_perimeter"), ("Т50-04", "rama_frames")]
        for art, grp in companions:
            if not art:
                continue
            for (g, col), lst in list(self.lin.items()):
                if g == grp:
                    self.pieces[(art, col)].extend(lst)


def run(order: dict) -> Tuple[Calc, List[dict], Dict[str, List[dict]]]:
    """Точка входа расчётного движка: возвращает (Calc, spec, cutting) с полными уведомлениями."""
    order, nc = normalize_order_with_notices(order)
    color = order.get("color") or "Белый"
    KB.validate_color(color, notices=nc)
    glass_info = KB.parse_glass(order, notices=nc)
    v_sys = order.get("vitrage_system") or next((p.get("system") for p in order["products"] if p["kind"] == "vitrage"), "СИАЛ КП50")
    d_sys = order.get("door_system") or next((p.get("system") for p in order["products"] if p["kind"] == "door"), "СИАЛ КПТ74")
    KB.check_glazing_compatibility(v_sys, d_sys, glass_info, notices=nc)
    geom = KB.get_system_geom(v_sys, d_sys)
    role_art, dyn_profiles, sys_notes = KB.resolve_system_profiles(v_sys, d_sys, glass_info, notices=nc)
    bottom_fill = order.get("bottom_fill", "same")

    c = Calc(role_art=role_art, bottom_fill=bottom_fill, default_color=color, notices=nc, geom=geom)
    c.sys_notes = sys_notes

    for p in order["products"]:
        c.cur_color = str(p.get("color") or color).strip()
        if p.get("color"):
            KB.validate_color(c.cur_color, notices=nc, mark=p["mark"])
        old_bf = c.bottom_fill
        if p.get("bottom_fill"):
            c.bottom_fill = p["bottom_fill"]
        if p["kind"] == "vitrage":
            c.vitrage(p)
        else:
            c.standalone_door(p)
        c.bottom_fill = old_bf

    c.cur_color = color
    c.finish(glass_info)

    grouped: Dict[Tuple[str, str], List[float]] = defaultdict(list)
    for (art, prod_col), pcs in c.pieces.items():
        if pcs and art not in dyn_profiles:
            # Страховка: отрезанный профиль не может молча пропасть из заявки
            dyn_profiles[art] = KB._profile_entry(art, 6000)
            nc.add("warning", "PROFILE_NOT_IN_REFERENCE",
                   f"Профиль {art} не входит в справочник расчёта — строка добавлена по каталогу СИАЛ "
                   f"(хлыст 6000 мм, масса {dyn_profiles[art][3]} кг/м), проверьте.")
        if art in dyn_profiles and pcs:
            _, col_tpl, _, _ = dyn_profiles[art]
            final_col = prod_col if col_tpl == KB.COLOR_TOKEN else col_tpl
            grouped[(art, final_col)].extend(pcs)

    spec: List[dict] = []
    cutting: Dict[str, List[dict]] = {}
    for art, (name, col_tpl, bar, kgm) in dyn_profiles.items():
        col_keys = [k for k in grouped.keys() if k[0] == art]
        for _, col_out in col_keys:
            pcs = grouped[(art, col_out)]
            bars = nest(pcs, bar, notices=nc, art=art)
            qty = len(bars) * bar / 1000
            net = sum(pcs) / 1000
            cut_key = f"{art} ({col_out})" if len(col_keys) > 1 else art
            cutting[cut_key] = bars
            spec.append(dict(
                art=art, name=name, color=col_out, qty=round(qty, 2), unit="пог.м.",
                mass=round(qty * kgm, 2), bar=bar, bars=len(bars), net=round(net, 2),
                waste=round(100 * (1 - net / qty), 1),
            ))

    accessories_list = KB.resolve_system_accessories(v_sys, d_sys, notices=nc)
    acc_rows: Dict[Tuple[str, str, str], dict] = {}
    for art, name, col, unit, drv, norm, rnd in accessories_list:
        v = c.d.get(drv, 0) * norm
        if v <= 0:
            continue
        v = round(v, rnd) if rnd else int(math.ceil(v - 1e-6))
        art_out = glass_info["short"] if art == "{GLASS_ART}" else art
        name_out = f"Стеклопакет {glass_info['thick']}мм" if name == "{GLASS_NAME}" else name
        col_out = color if col == KB.COLOR_TOKEN else col
        k = (art_out, col_out, unit) if art_out else (name_out, col_out, unit)
        if k in acc_rows:
            # одна и та же позиция после подбора аналогов по системе — суммируем, а не дублируем строку
            prev = acc_rows[k]
            prev["qty"] = round(prev["qty"] + v, rnd) if rnd else prev["qty"] + v
            continue
        row = dict(
            art=art_out, name=name_out, color=col_out, qty=v, unit=unit,
            mass=None, bar=None, bars=None, is_glass=(art == "{GLASS_ART}"),
        )
        acc_rows[k] = row
        spec.append(row)

    if c.d.get("S_sandwich", 0) > 0:
        spec.append(dict(
            art=f"Сэндвич {glass_info['thick']} мм",
            name=f"Сэндвич-панель {glass_info['thick']}мм (низ дверных створок)",
            color=color, qty=round(c.d["S_sandwich"], 2), unit="кв.м.",
            mass=None, bar=None, bars=None, is_glass=True,
        ))

    return c, spec, cutting
