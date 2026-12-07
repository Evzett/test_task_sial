# -*- coding: utf-8 -*-
"""
Генератор 3 синтетических чертежей по нашим данным СИАЛ и их сквозной прогон
через реальную Vision LLM (qwen/qwen3.7-flash) + расчётное ядро sial_core:
  1. case1_labels_only.png  — БЕЗ таблицы, только эскизы с подписями и размерами
  2. case2_numbers_only.png — БЕЗ таблицы и БЕЗ текстовых подписей (только цифры размеров)
  3. case3_no_dims_blind.png — вообще БЕЗ подписей и БЕЗ цифр (проверка анти-галлюцинации)
"""
import asyncio
import base64
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches

import app
from sial_core import run as core_run

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "tests" / "synthetic_drawings"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def _dim(ax, x1, y1, x2, y2, text, offset=140, vertical=False):
    if not vertical:
        ax.annotate("", xy=(x1, y1 - offset), xytext=(x2, y2 - offset),
                    arrowprops=dict(arrowstyle="<->", lw=0.9, color="#111"))
        ax.plot([x1, x1], [y1, y1 - offset - 30], lw=0.5, color="#555")
        ax.plot([x2, x2], [y2, y2 - offset - 30], lw=0.5, color="#555")
        ax.text((x1 + x2) / 2, y1 - offset - 70, text, ha="center", va="top", fontsize=9, fontweight="bold")
    else:
        ax.annotate("", xy=(x1 + offset, y1), xytext=(x2 + offset, y2),
                    arrowprops=dict(arrowstyle="<->", lw=0.9, color="#111"))
        ax.plot([x1, x1 + offset + 30], [y1, y1], lw=0.5, color="#555")
        ax.plot([x2, x2 + offset + 30], [y2, y2], lw=0.5, color="#555")
        ax.text(x1 + offset + 60, (y1 + y2) / 2, text, ha="left", va="center", fontsize=9, fontweight="bold", rotation=90)


def draw_case1_labels_only() -> Path:
    """Чертёж БЕЗ таблицы: витраж В-1 (3200x2600, 2 шт., встроенная дверь 1600x2100) + дверь Д-1 (1000x2100, 1 шт.)."""
    fig, ax = plt.subplots(figsize=(11, 5.2), dpi=150)
    ax.set_aspect("equal")
    ax.axis("off")

    # В-1: x=0..3200, y=0..2600
    W, H = 3200, 2600
    bays = [800, 1600, 800]
    rows_b = [900, 600, 600, 500]  # снизу вверх
    ax.add_patch(patches.Rectangle((0, 0), W, H, fill=True, facecolor="#dff7ff", edgecolor="#111", lw=2))
    x = 0
    for i, bw in enumerate(bays):
        if i > 0:
            ax.plot([x, x], [0, H], color="#111", lw=1.6)
        if i == 1:
            # Встроенная двупольная дверь 1600x2100 (800+800)
            ax.add_patch(patches.Rectangle((x + 30, 0), bw - 60, 2100, fill=True, facecolor="#c8f0ff", edgecolor="#111", lw=1.8))
            ax.plot([x + bw / 2, x + bw / 2], [0, 2100], color="#111", lw=1.5)
            ax.plot([x + 30, x + bw - 30], [900, 900], color="#111", lw=1.2)
            # Диагонали открывания
            ax.plot([x + 30, x + bw / 2, x + 30], [0, 1050, 2100], color="#333", lw=0.7)
            ax.plot([x + bw - 30, x + bw / 2, x + bw - 30], [0, 1050, 2100], color="#333", lw=0.7)
            ax.plot([x, x + bw], [2100, 2100], color="#111", lw=1.6)
            ax.plot([x + bw / 2, x + bw / 2], [2100, H], color="#111", lw=1.2)
            _dim(ax, x, 0, x + bw / 2, 0, "800", offset=130)
            _dim(ax, x + bw / 2, 0, x + bw, 0, "800", offset=130)
        else:
            y = 0
            for rh in rows_b[:-1]:
                y += rh
                ax.plot([x, x + bw], [y, y], color="#111", lw=1.2)
            _dim(ax, x, 0, x + bw, 0, str(bw), offset=130)
        x += bw
    _dim(ax, 0, 0, W, 0, "3200", offset=340)
    y = 0
    for rh in rows_b:
        _dim(ax, W, y, W, y + rh, str(rh), offset=110, vertical=True)
        y += rh
    _dim(ax, W, 0, W, H, "2600", offset=300, vertical=True)
    ax.text(W / 2, H + 140, "В-1 — Витраж СИАЛ КП50 + дверь КПТ74, 2 шт. (СПД 40 мм)", ha="center", fontsize=11, fontweight="bold")

    # Д-1: x=4200..5200, y=0..2100
    dx, dw, dh = 4200, 1000, 2100
    ax.add_patch(patches.Rectangle((dx, 0), dw, dh, fill=True, facecolor="#c8f0ff", edgecolor="#111", lw=2))
    ax.plot([dx, dx + dw], [900, 900], color="#111", lw=1.4)
    ax.plot([dx, dx + dw, dx], [0, dh / 2, dh], color="#333", lw=0.8)
    _dim(ax, dx, 0, dx + dw, 0, "1000", offset=180)
    _dim(ax, dx + dw, 0, dx + dw, 900, "900", offset=110, vertical=True)
    _dim(ax, dx + dw, 900, dx + dw, dh, "1200", offset=110, vertical=True)
    _dim(ax, dx + dw, 0, dx + dw, dh, "2100", offset=280, vertical=True)
    ax.text(dx + dw / 2, dh + 140, "Д-1 — Дверь алюминиевая\nСИАЛ КПТ74, 1 шт.", ha="center", fontsize=10, fontweight="bold")

    ax.set_xlim(-250, 5800)
    ax.set_ylim(-550, 3050)
    out = OUT_DIR / "case1_labels_only.png"
    fig.savefig(out, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out


def draw_case2_numbers_only() -> Path:
    """Чертёж БЕЗ таблицы и БЕЗ текстовых подписей/марок — только голые эскизы с цифрами размеров."""
    fig, ax = plt.subplots(figsize=(10, 4.8), dpi=150)
    ax.set_aspect("equal")
    ax.axis("off")

    # Безымянный витраж 2400x2400 (3 секции по 800, ряды снизу 900+900+600)
    W, H = 2400, 2400
    ax.add_patch(patches.Rectangle((0, 0), W, H, fill=True, facecolor="#f4f4f5", edgecolor="#111", lw=2))
    for x in (800, 1600):
        ax.plot([x, x], [0, H], color="#111", lw=1.5)
    for y in (900, 1800):
        ax.plot([0, W], [y, y], color="#111", lw=1.3)
    for x in (0, 800, 1600):
        _dim(ax, x, 0, x + 800, 0, "800", offset=120)
    _dim(ax, 0, 0, W, 0, "2400", offset=310)
    for y1, y2, lbl in [(0, 900, "900"), (900, 1800, "900"), (1800, 2400, "600")]:
        _dim(ax, W, y1, W, y2, lbl, offset=110, vertical=True)
    _dim(ax, W, 0, W, H, "2400", offset=290, vertical=True)

    # Безымянная дверь 900x2100
    dx, dw, dh = 3300, 900, 2100
    ax.add_patch(patches.Rectangle((dx, 0), dw, dh, fill=True, facecolor="#f4f4f5", edgecolor="#111", lw=2))
    ax.plot([dx, dx + dw], [900, 900], color="#111", lw=1.4)
    ax.plot([dx, dx + dw, dx], [0, dh / 2, dh], color="#333", lw=0.8)
    _dim(ax, dx, 0, dx + dw, 0, "900", offset=160)
    _dim(ax, dx + dw, 0, dx + dw, 900, "900", offset=110, vertical=True)
    _dim(ax, dx + dw, 900, dx + dw, dh, "1200", offset=110, vertical=True)
    _dim(ax, dx + dw, 0, dx + dw, dh, "2100", offset=280, vertical=True)

    ax.set_xlim(-200, 4800)
    ax.set_ylim(-500, 2700)
    out = OUT_DIR / "case2_numbers_only.png"
    fig.savefig(out, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out


def draw_case3_no_dims_blind() -> Path:
    """«Слепой» эскиз: просто сетка без единой цифры и без подписей."""
    fig, ax = plt.subplots(figsize=(6, 4), dpi=150)
    ax.set_aspect("equal")
    ax.axis("off")
    ax.add_patch(patches.Rectangle((0, 0), 300, 200, fill=False, edgecolor="#111", lw=2))
    for x in (100, 200):
        ax.plot([x, x], [0, 200], color="#111", lw=1.4)
    for y in (70, 140):
        ax.plot([0, 300], [y, y], color="#111", lw=1.4)
    ax.set_xlim(-30, 330)
    ax.set_ylim(-30, 230)
    out = OUT_DIR / "case3_no_dims_blind.png"
    fig.savefig(out, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out


async def main():
    p1 = draw_case1_labels_only()
    p2 = draw_case2_numbers_only()
    p3 = draw_case3_no_dims_blind()

    base_url, key, _ = app._resolve_provider("routerai", "server", "")
    assert key, "ROUTERAI_API_KEY не найден в .env"

    cases = [
        ("Кейс 1: Без таблицы (подписи + размеры)", p1),
        ("Кейс 2: Без таблицы и без подписей (только цифры)", p2),
        ("Кейс 3: Без таблицы, без подписей и без цифр", p3),
    ]
    report_lines = [
        "# Отчёт прогона синтетических чертежей (без таблицы / без подписей / без размеров)",
        "",
        "Модель Vision LLM: `qwen/qwen3.7-flash` (RouterAI) + ядро `sial_core`.",
        "",
    ]

    for title, path in cases:
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        order = await app._call_llm(
            base_url, key, "qwen/qwen3.7-flash", [b64], "",
            "Белый", "4х14х4х14х4 (40мм)", "СИАЛ КП50", "СИАЛ КПТ74", ""
        )
        c, spec, _ = core_run(order)
        prods = [(p["mark"], p["kind"], f"{p['W']}x{p['H']}", p["qty"]) for p in c.items]
        codes = [n.code for n in c.notices.items]
        print(f"\n=== {title} ===")
        print("  Products:", prods)
        print("  Spec positions:", len(spec), "| Notices:", codes)
        if c.notices.items:
            for n in c.notices.items[:4]:
                print(f"    [{n.level}] {n.code}: {n.message}")

        report_lines += [
            f"## {title}",
            f"- Файл: `{path.name}`",
            f"- Извлечённые изделия: `{prods}`",
            f"- Позиций в спецификации: **{len(spec)}**",
            f"- Уведомления ядра: `{codes}`",
            "",
        ]
        for n in c.notices.items:
            report_lines.append(f"  - `[{n.level}] {n.code}`: {n.message}")
        report_lines.append("")

    out_md = ROOT / "tests" / "SYNTHETIC_DRAWINGS_REPORT.md"
    out_md.write_text("\n".join(report_lines), encoding="utf-8")
    print("\nSaved report:", out_md)


if __name__ == "__main__":
    asyncio.run(main())
