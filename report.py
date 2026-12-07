# -*- coding: utf-8 -*-
"""
Формирование выходных документов:
  out/Ведомость_изделий.xlsx        — эскизы (вид изнутри), габариты, площадь
  out/Спецификация_материалов.xlsx  — «Заявка на материал» + карта раскроя + сравнение с эталоном
  out/sketch_*.png                  — эскизы изделий
Запуск:  python report.py input/order_1797.json out
"""
import json, os, sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
from openpyxl.utils import get_column_letter
from docx import Document
from docx.shared import Inches, Pt, RGBColor, Cm
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

import engine, kb_sial as KB

G = KB.GEOM
F = G["kp50_face"]
GLASS = "#8ff3f3"
BLUE = "#27272a"
THIN = Side(style="thin", color="888888")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD = PatternFill("solid", fgColor="F4F4F5")


def _fmt(v):
    return f"{v:g}".replace(".", ",")


# ---------------- эскизы ----------------
def _dim(ax, a, b, pos, text, vertical=False, color="k", ref=None, bg=None):
    """Размерная линия со стрелками и выносными полосками от ref до pos."""
    kw = dict(arrowprops=dict(arrowstyle="<|-|>", lw=0.75, color=color, mutation_scale=8), annotation_clip=False)
    bbox = dict(fc=bg, ec="none", pad=0.8) if bg else None
    if vertical:
        if ref is not None:
            ext = 25 if pos > ref else -25
            ax.plot([ref, pos + ext], [a, a], color=color, lw=0.5, clip_on=False)
            ax.plot([ref, pos + ext], [b, b], color=color, lw=0.5, clip_on=False)
        ax.annotate("", (pos, a), (pos, b), **kw)
        ax.text(pos + (18 if not bg else 0), (a + b) / 2, text, rotation=90,
                va="center", ha="center" if bg else "left", fontsize=7, color=color, bbox=bbox)
    else:
        if ref is not None:
            ext = -25 if pos < ref else 25
            ax.plot([a, a], [ref, pos + ext], color=color, lw=0.5, clip_on=False)
            ax.plot([b, b], [ref, pos + ext], color=color, lw=0.5, clip_on=False)
        ax.annotate("", (a, pos), (b, pos), **kw)
        ax.text((a + b) / 2, pos - (16 if not bg else 0), text,
                ha="center", va="center" if bg else "top", fontsize=7, color=color, bbox=bbox)


def _glass_rect(ax, x, y, w, h, label="СПД 40 мм", fs=5.8):
    is_sandwich = "сэндвич" in label.lower() or "сендвич" in label.lower()
    fc = "#e9eaec" if is_sandwich else GLASS
    ax.add_patch(Rectangle((x, y), w, h, fc=fc, ec="k", lw=0.55))
    if w > 180 and h > 180:
        txt = label.replace(" ", "\n", 1) if (w < 430 and len(label) > 9) else label
        f = 3.8 if w < 380 else (4.6 if w < 520 else fs)
        ax.text(x + w / 2, y + h / 2, txt, ha="center", va="center", fontsize=f, color="#111111")


def _handle(ax, x, y, on_left=True):
    """Схематичная дверная ручка на створке (как в ПрофСтрой)."""
    s = 1 if on_left else -1
    ax.add_patch(Rectangle((x - (0 if on_left else 36), y - 55), 36, 110, fc="white", ec="k", lw=0.75, zorder=5))
    ax.plot([x + s * 14, x + s * 14], [y - 38, y + 38], "k", lw=0.7, zorder=6)


def _leaf(ax, x, y, w, h, impost_z, hinge_left, lazy=False, has_handle=True, glass_label="СПД 40 мм", bottom_label=None):
    lf = 72
    ax.add_patch(Rectangle((x, y), w, h, fc="white", ec="k", lw=0.85))
    # 45-градусные стыки углов створки
    ax.plot([x, x + lf], [y, y + lf], "k", lw=0.45)
    ax.plot([x + w, x + w - lf], [y, y + lf], "k", lw=0.45)
    ax.plot([x, x + lf], [y + h, y + h - lf], "k", lw=0.45)
    ax.plot([x + w, x + w - lf], [y + h, y + h - lf], "k", lw=0.45)
    iz = impost_z
    _glass_rect(ax, x + lf, y + lf, w - 2 * lf, iz - y - lf - 36, bottom_label or glass_label)
    _glass_rect(ax, x + lf, iz + 36, w - 2 * lf, y + h - lf - iz - 36, glass_label)
    # импост
    ax.add_patch(Rectangle((x + lf, iz - 36), w - 2 * lf, 72, fc="white", ec="k", lw=0.6))
    # линии открывания
    hx = x if hinge_left else x + w
    ox = x + w if hinge_left else x
    ax.plot([hx, ox, hx], [y, y + h / 2, y + h], "k", lw=0.6)
    if has_handle and not lazy:
        _handle(ax, ox, y + h / 2, on_left=(not hinge_left))
    if lazy:
        tx, ty = x + w * 0.52, y + h * 0.54
        ax.plot([tx - 65, tx - 140], [ty, ty - 45], "#555555", lw=0.6, zorder=5)
        ax.plot(tx - 140, ty - 45, "o", ms=2.5, mfc="white", mec="#555555", zorder=6)
        ax.text(tx, ty, "Ленивая", ha="center", va="center", fontsize=6,
                bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="#666666", lw=0.6), zorder=6)


def sketch_vitrage(p, path, glass_label="СПД 40 мм", bottom_label=None, door_sys="СИАЛ КПТ74", geom=None):
    g = geom or KB.get_system_geom(p.get("system", "СИАЛ КП50"), door_sys)
    face = g["kp50_face"]
    W, H, rows, dh = p["W"], p["H"], p["rows_from_top"], p["door_height"]
    fig, ax = plt.subplots(figsize=(W / 680, H / 680 + 0.8), dpi=135)
    ax.add_patch(Rectangle((0, 0), W, H, fc="white", ec="k", lw=1))
    x = 0
    door_lh_drawn = False
    for i, b in enumerate(p["bays"]):
        w = b["w"]
        l = face if i == 0 else face / 2
        r = face if i == len(p["bays"]) - 1 else face / 2
        x0, x1 = x + l, x + w - r
        if "door" in b:
            tr_bot = dh + face / 2
            mid = (x0 + x1) / 2
            _glass_rect(ax, x0, tr_bot, (x1 - x0 - face) / 2, H - face - tr_bot, glass_label)
            _glass_rect(ax, mid + face / 2, tr_bot, (x1 - x0 - face) / 2, H - face - tr_bot, glass_label)
            ax.add_patch(Rectangle((mid - face / 2, tr_bot), face, H - face - tr_bot, fc="#b0b0b0", ec="k", lw=0.45))
            fh = dh - g["door_in_vitrage_axis_minus"]
            lh = fh - g["rama_leaf_h_minus"]
            ax.add_patch(Rectangle((x0, 0), x1 - x0, fh, fc="white", ec="k", lw=0.85))
            parts = b["door"]["parts"]
            fw = x1 - x0
            k_scale = fw / sum(parts)
            real_lws = [pt * k_scale - g["rama_double_leaf_w_minus"] for pt in parts]
            pad_x = (fw - sum(real_lws)) / 2
            lx = x0 + pad_x
            lazy_idx = 1 if b["door"].get("lazy_side") == "right" else 0
            for k, (pt, rlw) in enumerate(zip(parts, real_lws)):
                is_lazy = (k == lazy_idx and len(parts) == 2)
                _leaf(ax, lx, 15, rlw, lh, b["door"]["impost_from_bottom"],
                      hinge_left=(k == 0), lazy=is_lazy,
                      has_handle=(not is_lazy), glass_label=glass_label, bottom_label=bottom_label)
                _dim(ax, lx, lx + rlw, -85, _fmt(round(rlw, 1)), color=BLUE, ref=15, bg="#f4f4f5")
                bx0 = x + sum(parts[:k])
                _dim(ax, bx0, bx0 + pt, -210, str(pt), ref=0)
                lx += rlw
            if not door_lh_drawn:
                _dim(ax, 15, 15 + lh, W + 110, _fmt(round(lh, 1)), vertical=True, color=BLUE, ref=W, bg="#f4f4f5")
                door_lh_drawn = True
        else:
            y = H
            for k, rh in enumerate(rows):
                t = face if k == 0 else face / 2
                bt = face if k == len(rows) - 1 else face / 2
                light = 0 < k and (x1 - x0) <= g["light_rigel_max_span"]
                _glass_rect(ax, x0, y - rh + bt, x1 - x0, rh - t - bt, glass_label)
                if k > 0:
                    ax.add_patch(Rectangle((x0, y - face / 2), x1 - x0, face,
                                           fc="#b0b0b0" if light else "white", ec="k", lw=0.45))
                y -= rh
            _dim(ax, x, x + w, -210, str(w), ref=0)
        x += w
    _dim(ax, 0, W, -370, str(W), ref=0)
    y = H
    for rh in rows:
        _dim(ax, y - rh, y, W + 260, str(rh), vertical=True, ref=W)
        y -= rh
    _dim(ax, 0, H, W + 450, str(H), vertical=True, ref=W)
    ax.set_xlim(-60, W + 620); ax.set_ylim(-500, H + 120)
    ax.set_aspect("equal"); ax.axis("off")
    ax.set_title(f"{p['mark']}  —  {p['system']}, двери {door_sys} (вид изнутри)", fontsize=9)
    fig.savefig(path, bbox_inches="tight"); plt.close(fig)


def sketch_door(p, path, glass_label="СПД 40 мм", bottom_label=None, geom=None):
    g = geom or KB.get_system_geom("СИАЛ КП50", p.get("system", "СИАЛ КПТ74"))
    W, H = p["W"], p["H"]
    fig, ax = plt.subplots(figsize=(W / 550 + 1.1, H / 550 + 0.9), dpi=135)
    ax.add_patch(Rectangle((0, 0), W, H, fc="white", ec="k", lw=1))
    parts = p["parts"]
    lh = H - g["korobka_leaf_h_minus"]
    if len(parts) == 1:
        real_lws = [W - g["korobka_single_leaf_w_minus"]]
    else:
        real_lws = [pt - g["korobka_double_leaf_w_minus"] for pt in parts]
    pad_x = (W - sum(real_lws)) / 2
    lx = pad_x
    bx = 0
    lazy_idx = 1 if p.get("lazy_side") == "right" else 0
    for k, (pt, rlw) in enumerate(zip(parts, real_lws)):
        hinge_left = (k == 0) if len(parts) == 2 else False
        is_lazy = (k == lazy_idx and len(parts) == 2)
        _leaf(ax, lx, 15, rlw, lh, p["impost_from_bottom"],
              hinge_left=hinge_left, lazy=is_lazy,
              has_handle=(not is_lazy), glass_label=glass_label, bottom_label=bottom_label)
        _dim(ax, lx, lx + rlw, -85, _fmt(round(rlw, 1)), color=BLUE, ref=15, bg="#f4f4f5")
        if len(parts) > 1:
            _dim(ax, bx, bx + pt, -210, str(pt), ref=0)
        lx += rlw
        bx += pt
    _dim(ax, 0, W, -340 if len(parts) > 1 else -210, str(W), ref=0)
    _dim(ax, 15, 15 + lh, W + 95, _fmt(round(lh, 1)), vertical=True, color=BLUE, ref=W, bg="#f4f4f5")
    _dim(ax, 0, p["impost_from_bottom"], W + 230, str(p["impost_from_bottom"]), vertical=True, ref=W)
    _dim(ax, p["impost_from_bottom"], H, W + 230, str(H - p["impost_from_bottom"]), vertical=True, ref=W)
    _dim(ax, 0, H, W + 380, str(H), vertical=True, ref=W)
    ax.set_xlim(-60, W + 520); ax.set_ylim(-470 if len(parts) > 1 else -340, H + 120)
    ax.set_aspect("equal"); ax.axis("off")
    ax.set_title(f"{p['mark']}  —  {p['system']}", fontsize=9)
    fig.savefig(path, bbox_inches="tight"); plt.close(fig)


# ---------------- Excel ----------------
def _hdr(ws, row, cols):
    for j, c in enumerate(cols, 1):
        cell = ws.cell(row=row, column=j, value=c)
        cell.font = Font(bold=True); cell.fill = HEAD; cell.border = BOX
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def vedomost(order, out):
    wb = Workbook(); ws = wb.active; ws.title = "Ведомость изделий"
    prods = order["products"]
    total_area = sum(p["W"] * p["H"] * p["qty"] for p in prods) / 1e6
    total_qty = sum(p["qty"] for p in prods)
    ws["A1"] = f"Техническое задание № {order['order']}"; ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = f"Объект: {order['object']}"
    ws["A3"] = f"Кол-во изделий: {total_qty}    Общая площадь изделий, кв.м: {total_area:.2f}    Вид всех изделий изнутри"
    ws["A4"] = f"Цвет профиля: {order['color']}.  Заполнение: {order['glass']}"
    _hdr(ws, 6, ["№", "Марка", "Система", "Габарит Ш×В, мм", "Кол-во", "Площадь ед., м²",
                 "Площадь всего, м²", "Остекление", "Фурнитура / примечание", "Эскиз"])
    widths = [5, 8, 22, 16, 8, 12, 12, 14, 40, 90]
    for j, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    gi = KB.parse_glass(order)
    glass_short = gi["short"]
    bottom_label = f"Сэндвич {gi['thick']} мм" if order.get("bottom_fill") == "sandwich" else None
    door_sys = order.get("door_system") or "СИАЛ КПТ74"
    r = 7
    for i, p in enumerate(prods, 1):
        png = os.path.join(out, f"sketch_{p['mark']}.png")
        if p["kind"] == "vitrage":
            sketch_vitrage(p, png, glass_short, bottom_label=bottom_label, door_sys=door_sys)
        else:
            sketch_door(p, png, glass_short, bottom_label=bottom_label)
        a = p["W"] * p["H"] / 1e6
        if p["kind"] == "vitrage":
            nd = sum(1 for b in p["bays"] if "door" in b)
            sysname = f"{p['system']} + двери {door_sys}"
            note = f"Встроено {nd} двупольн. дверей {door_sys}; ручка-скоба, замок KALE 255"
        else:
            sysname = p["system"]
            note = ("Одностворчатая" if len(p["parts"]) == 1 else "Двупольная") + \
                   " (коробка КПТ7410, порог КПТ7495); ручка-скоба, замок KALE 255"
            if p.get("note"):
                note += ". " + p["note"]
        vals = [i, p["mark"], sysname, f"{p['W']}×{p['H']}", p["qty"], round(a, 3),
                round(a * p["qty"], 3), glass_short, note]
        for j, v in enumerate(vals, 1):
            c = ws.cell(row=r, column=j, value=v); c.border = BOX
            c.alignment = Alignment(vertical="top", wrap_text=True)
        img = XLImage(png)
        scale = 560 / img.width
        img.width, img.height = img.width * scale, img.height * scale
        ws.add_image(img, f"J{r}")
        ws.row_dimensions[r].height = img.height * 0.78
        r += 1
    r += 1
    ws.cell(row=r, column=1, value="Не входят в расчёт (не алюминиевые конструкции):").font = Font(bold=True)
    for e in order["excluded"]:
        r += 1; ws.cell(row=r, column=2, value=e["mark"]); ws.cell(row=r, column=3, value=e["reason"])
    path = os.path.join(out, "Ведомость_изделий.xlsx"); wb.save(path)
    return path, total_area


def specification(order, spec, cutting, c, out, area):
    from reference_1797 import REF, key
    wb = Workbook(); ws = wb.active; ws.title = "Заявка на материал"
    ws["A1"] = "ЗАЯВКА НА МАТЕРИАЛ"; ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = f"ЗАКАЗ № {order['order']},  {area:.2f} м²"
    cols = ["Артикул", "Название", "Текстура", "Кол-во", "Ед.изм.", "Масса, кг",
            "Длина 1 хлыста, мм", "Кол-во хлыстов", "Чистая длина, м", "Отход, %"]
    _hdr(ws, 4, cols)
    for j, w in enumerate([24, 44, 13, 10, 9, 10, 12, 10, 12, 9], 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    r = 5
    for s in spec:
        vals = [s["art"], s["name"], s["color"], s["qty"], s["unit"], s["mass"], s["bar"], s["bars"],
                s.get("net"), s.get("waste")]
        for j, v in enumerate(vals, 1):
            cell = ws.cell(row=r, column=j, value=v)
            cell.border = BOX
        r += 1
    ws.cell(row=r + 1, column=2, value="Итого масса профиля, кг").font = Font(bold=True)
    ws.cell(row=r + 1, column=6, value=round(sum(s["mass"] or 0 for s in spec), 2)).font = Font(bold=True)

    # карта раскроя
    wc = wb.create_sheet("Карта раскроя")
    _hdr(wc, 1, ["Артикул", "Хлыст №", "Длина хлыста", "Резы, мм", "Остаток, мм"])
    for j, w in enumerate([18, 9, 12, 80, 12], 1):
        wc.column_dimensions[get_column_letter(j)].width = w
    r = 2
    bar_map = {s["art"]: s["bar"] for s in spec if s.get("bar")}
    for art, bars in cutting.items():
        L = bar_map.get(art, 6000)
        for i, b in enumerate(bars, 1):
            for j, v in enumerate([art, i, L, " + ".join(f"{x:g}" for x in b["cuts"]), round(b["free"])], 1):
                wc.cell(row=r, column=j, value=v)
            r += 1

    # стеклопакеты
    wg = wb.create_sheet("Стеклопакеты")
    _hdr(wg, 1, ["Изделие", "Ширина, мм", "Высота, мм", "Кол-во", "Площадь, м²", "Заполнение / где"])
    agg = {}
    for row_g in c.glass:
        m, w, h, n, kind = row_g[:5]
        sw = row_g[5] if len(row_g) > 5 else False
        agg[(m, w, h, kind, sw)] = agg.get((m, w, h, kind, sw), 0) + n
    r = 2
    for (m, w, h, kind, sw), n in agg.items():
        lbl = "Сэндвич (низ двери)" if sw else ("витраж" if kind == "facade" else "створка двери")
        for j, v in enumerate([m, w, h, n, round(w * h * n / 1e6, 3), lbl], 1):
            wg.cell(row=r, column=j, value=v)
        r += 1
    wg.cell(row=r, column=4, value="Итого"); wg.cell(row=r, column=5, value=round(c.d["S_glass"], 2))

    # сравнение с эталоном
    wv = wb.create_sheet("Сравнение с конструктором")
    _hdr(wv, 1, ["Артикул", "Название", "Ед.", "ИИ", "Конструктор", "Откл., %", "Статус"])
    for j, w in enumerate([24, 44, 8, 10, 12, 10, 12], 1):
        wv.column_dimensions[get_column_letter(j)].width = w
    r, ok = 2, 0
    green, red = PatternFill("solid", fgColor="C6EFCE"), PatternFill("solid", fgColor="FFC7CE")
    for s in spec:
        ref = REF.get(key(s))
        dev = None if not ref else round((s["qty"] - ref) / ref * 100, 2)
        st = "совпадает" if dev is not None and abs(dev) < 0.5 else "расхождение"
        ok += st == "совпадает"
        for j, v in enumerate([s["art"], s["name"], s["unit"], s["qty"], ref, dev, st], 1):
            cell = wv.cell(row=r, column=j, value=v); cell.border = BOX
        wv.cell(row=r, column=7).fill = green if st == "совпадает" else red
        r += 1
    wv.cell(row=r + 1, column=2, value=f"Совпало позиций: {ok} из {len(spec)}").font = Font(bold=True)
    path = os.path.join(out, "Спецификация_материалов.xlsx"); wb.save(path)
    return path, ok, len(spec)


# ---------------- Word (.docx), как у конструктора ----------------
def _shade_cell(cell, hex_color):
    cell._tc.get_or_add_tcPr().append(parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>'))


def vedomost_docx(order, out, area):
    doc = Document()
    for sec in doc.sections:
        sec.top_margin = sec.bottom_margin = Cm(1.2)
        sec.left_margin = sec.right_margin = Cm(1.2)
    prods = order["products"]
    glass_short = KB.parse_glass(order)["short"]
    total_qty = sum(p["qty"] for p in prods)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(f"Техническое задание № {order.get('order', '1797')}")
    r.bold = True; r.font.size = Pt(14)

    hdr_tbl = doc.add_table(rows=1, cols=4)
    hdr_tbl.style = "Table Grid"
    for j, txt in enumerate([
        f"Кол-во изделий: {total_qty}",
        f"Общая площадь изделий, кв.м.: {area:.2f}".replace(".", ","),
        f"Цвет: {order.get('color', 'Белый')}",
        "Вид всех изделий изнутри",
    ]):
        c = hdr_tbl.rows[0].cells[j]
        c.paragraphs[0].add_run(txt).font.size = Pt(9)

    doc.add_paragraph().paragraph_format.space_after = Pt(4)
    tbl = doc.add_table(rows=1, cols=3)
    tbl.style = "Table Grid"
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    for j, title in enumerate(["№", "ЭСКИЗ", "Особые указания"]):
        cell = tbl.rows[0].cells[j]
        _shade_cell(cell, "F4F4F5")
        run = cell.paragraphs[0].add_run(title)
        run.bold = True; run.font.size = Pt(9.5)

    for i, item in enumerate(prods, 1):
        row = tbl.add_row().cells
        row[0].width = Cm(1.0)
        row[1].width = Cm(11.8)
        row[2].width = Cm(5.6)
        row[0].paragraphs[0].add_run(str(i)).bold = True
        png = os.path.join(out, f"sketch_{item['mark']}.png")
        if os.path.exists(png):
            w_in = 4.4 if item["kind"] == "vitrage" else 2.2
            row[1].paragraphs[0].add_run().add_picture(png, width=Inches(w_in))
        info = row[2].paragraphs[0]
        lines = [
            f"Примечание: {item['mark']}",
            f"Кол-во: {item['qty']}",
            f"Габарит: {item['W']}×{item['H']} мм",
            f"Система: {item.get('system', '')}",
            f"Остекление:\n • {glass_short}",
            "Ручка:\n • Дверная ручка СКОБА",
        ]
        if item.get("note"):
            lines.append(f"Замечание: {item['note']}")
        run = info.add_run("\n".join(lines))
        run.font.size = Pt(8.5)

    if order.get("excluded"):
        ep = doc.add_paragraph()
        ep.paragraph_format.space_before = Pt(8)
        ep.add_run("Исключено из расчёта (не алюминий СИАЛ):").bold = True
        for e in order["excluded"]:
            bp = doc.add_paragraph(f"• {e['mark']} — {e['reason']}")
            bp.paragraph_format.space_after = Pt(1)
            for run in bp.runs:
                run.font.size = Pt(8.5)

    path = os.path.join(out, "Ведомость_изделий.docx")
    doc.save(path)
    return path


def specification_docx(order, spec, out, area):
    doc = Document()
    for sec in doc.sections:
        sec.top_margin = sec.bottom_margin = Cm(1.2)
        sec.left_margin = sec.right_margin = Cm(1.2)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("ЗАЯВКА НА МАТЕРИАЛ")
    r.bold = True; r.font.size = Pt(13)

    p2 = doc.add_paragraph(f"ЗАКАЗ № {order.get('order', '1797')}    |    {area:.2f} м²    |    Цвет: {order.get('color', 'Белый')}".replace(".", ","))
    p2.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p2.runs[0].font.size = Pt(9.5)

    cols = ["Артикул", "Название", "Текстура", "Кол-во", "Ед.изм.", "Масса, кг", "Длина хлыста, мм", "Кол-во хлыстов"]
    tbl = doc.add_table(rows=1, cols=len(cols))
    tbl.style = "Table Grid"
    for j, h in enumerate(cols):
        c = tbl.rows[0].cells[j]
        _shade_cell(c, "F4F4F5")
        run = c.paragraphs[0].add_run(h)
        run.bold = True; run.font.size = Pt(8)

    for s in spec:
        row = tbl.add_row().cells
        vals = [
            s["art"] or "", s["name"], s["color"] or "",
            f"{s['qty']:.2f}".replace(".", ",") if isinstance(s["qty"], float) else str(s["qty"]),
            s["unit"],
            f"{s['mass']:.2f}".replace(".", ",") if s.get("mass") is not None else "",
            str(s["bar"]) if s.get("bar") else "",
            str(s["bars"]) if s.get("bars") else "",
        ]
        for j, v in enumerate(vals):
            run = row[j].paragraphs[0].add_run(v)
            run.font.size = Pt(8)

    tot_mass = round(sum(s["mass"] or 0 for s in spec), 2)
    tp = doc.add_paragraph(f"Итого масса алюминиевого профиля: {tot_mass:.2f} кг".replace(".", ","))
    tp.paragraph_format.space_before = Pt(6)
    tp.runs[0].bold = True; tp.runs[0].font.size = Pt(9)

    path = os.path.join(out, "Спецификация_материалов.docx")
    doc.save(path)
    return path


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else "input/order_1797.json"
    out = sys.argv[2] if len(sys.argv) > 2 else "out"
    os.makedirs(out, exist_ok=True)
    order = json.load(open(src, encoding="utf-8"))
    c, spec, cutting = engine.run(order)
    p1, area = vedomost(order, out)
    p2, ok, n = specification(order, spec, cutting, c, out, area)
    p3 = vedomost_docx(order, out, area)
    p4 = specification_docx(order, spec, out, area)
    print(p1); print(p2); print(p3); print(p4)
    print(f"Площадь изделий {area:.2f} м2; стеклопакеты {c.d['S_glass']:.2f} м2; совпадение с эталоном {ok}/{n}")
