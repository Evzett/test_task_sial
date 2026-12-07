# -*- coding: utf-8 -*-
"""Каждая длина реза, размер стекла и счётчик совпадают со снимком (см. golden_snapshot.py)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import golden_snapshot as GS  # noqa: E402


@pytest.mark.parametrize("name", sorted(GS.SCENARIOS))
def test_golden_snapshot(name):
    want = json.loads((GS.GOLDEN / f"{name}.json").read_text(encoding="utf-8"))
    got = json.loads(json.dumps(GS.snapshot(GS.SCENARIOS[name]()), ensure_ascii=False))
    for part in ("cutting", "glass", "counters", "spec", "notices", "systems_geom"):
        assert got[part] == want[part], f"{name}: расходится раздел {part}"


def test_golden_hand_checked_values():
    """Значения, пересчитанные вручную по формулам SKILL.md §4 (не только снимок)."""
    g = json.loads((GS.GOLDEN / "1797_kp50_kpt74_40.json").read_text(encoding="utf-8"))
    leaf = {c for b in g["cutting"]["КПТ7405 (6500)"] for c in b}
    assert {782.5, 2016.0, 854.0, 2043.0, 449.5, 979.5} <= leaf
    assert 642.5 in {c for b in g["cutting"]["КПТ7403 (6500)"] for c in b}


def test_reference_1797_masses_match_engineer():
    """Масса каждого профиля = масса в заявке инженера (reference_1797.REF_MASS), до 0.01 кг."""
    sys.path.insert(0, str(GS.ROOT))
    from reference_1797 import REF_MASS, REF
    from sial_core import calculator as K
    c, spec, _ = K.run(GS.SCENARIOS["1797_kp50_kpt74_40"]())
    got = {r["art"]: r["mass"] for r in spec if r["art"] in REF_MASS}
    assert got == REF_MASS
    qty = {(r["art"] or r["name"]): r["qty"] for r in spec}
    assert all(abs(qty[k] - v) <= 0.05 for k, v in REF.items() if k in qty and k != "СПД 40 мм")
    assert abs(qty["СПД 40 мм"] - REF["СПД 40 мм"]) <= 0.05


def test_derived_tables_have_single_source():
    from sial_core import catalog as C, nesting as N, systems as S
    assert C.CUT["kerf"] == N.DEFAULT_KERF
    beads = S.DOOR_SYSTEMS["КПТ74"]["beads"]
    for t, (thermo, bead, pad) in C.GLAZING_BY_THICKNESS.items():
        assert bead == beads[t] and pad == C.FACADE_PAD
        pg = C.parse_glass({"glass": f"СПД {t} мм"})
        assert (pg["thermo"], pg["bead"], pg["pad"]) == (thermo, bead, pad)


@pytest.mark.parametrize("k", [2, 3, 7])
def test_quantities_scale_linearly_with_qty(k):
    """Инвариант: все счётчики, площади и метраж резов растут ровно в k раз при qty × k."""
    from sial_core import calculator as K
    c1, s1, cut1 = K.run(GS.SCENARIOS["1797_kp50_kpt74_40"]())
    ck, sk, cutk = K.run(GS._qty(k))
    for key, v in c1.d.items():
        assert ck.d[key] == pytest.approx(k * v, rel=1e-9, abs=1e-9), key
    net1 = {a: sum(sum(b["cuts"]) for b in bars) for a, bars in cut1.items()}
    netk = {a: sum(sum(b["cuts"]) for b in bars) for a, bars in cutk.items()}
    assert netk == pytest.approx({a: k * v for a, v in net1.items()})
    sq = lambda spec: {(r["art"] or r["name"], r["color"]): r["qty"] for r in spec if r["unit"] in ("кв.м.", "шт.")}
    q1, qk = sq(s1), sq(sk)
    for key, v in q1.items():
        assert qk[key] == pytest.approx(k * v, abs=0.02 * k), key


@pytest.mark.parametrize("thick", sorted(__import__("sial_core.systems", fromlist=["x"]).DOOR_SYSTEMS["КПТ74"]["beads"]))
def test_kpt74_bead_mass_matches_catalog(thick):
    """Масса 1 п.м. каждого штапика КПТ74 в спецификации = масса из каталога СИАЛ (независимый источник)."""
    import json as _j
    from sial_core import calculator as K, systems as S
    cat = {r["art"].replace(" ", ""): r["mass_kgm"]
           for r in _j.load(open(GS.ROOT / "knowledge_base" / "catalog_profiles.json", encoding="utf-8"))}
    o = GS.SCENARIOS["1797_kp50_kpt74_40"]()
    o["glass"] = f"СПД {thick} мм"
    _, spec, _ = K.run(o)
    art = S.DOOR_SYSTEMS["КПТ74"]["beads"][thick]
    rows = [r for r in spec if r["art"] == art]
    assert rows, art
    for r in rows:
        assert r["mass"] == pytest.approx(r["qty"] * cat[art.replace(" ", "")], abs=0.011), (art, r)


@pytest.mark.parametrize("thick,thermo", [(24, "Т50-01"), (32, "Т50-02"), (40, "Т50-09")])
def test_kp50_thermo_mass_matches_catalog(thick, thermo):
    import json as _j
    from sial_core import calculator as K
    cat = {r["art"]: r["mass"] for r in _j.load(open(GS.ROOT / "knowledge_base" / "catalog_accessories.json", encoding="utf-8"))}
    o = GS.SCENARIOS["1797_kp50_kpt74_40"]()
    o["glass"] = f"СПД {thick} мм"
    _, spec, _ = K.run(o)
    r = next(r for r in spec if r["art"] == thermo)
    assert r["mass"] == pytest.approx(r["qty"] * cat[thermo], abs=0.011)


def test_cut_profile_never_silently_dropped(monkeypatch):
    """Если профиль отрезан, но его нет в справочнике расчёта — строка всё равно в заявке + предупреждение."""
    from sial_core import calculator as K, catalog as C
    real = C.resolve_system_profiles

    def lossy(*a, **kw):
        roles, dyn, notes = real(*a, **kw)
        dyn = dict(dyn); dyn.pop("КП45416")
        return roles, dyn, notes
    monkeypatch.setattr(C, "resolve_system_profiles", lossy)
    c, spec, _ = K.run(GS.SCENARIOS["1797_kp50_kpt74_40"]())
    assert any(r["art"] == "КП45416" and r["qty"] > 0 and r["mass"] > 0 for r in spec)
    assert "PROFILE_NOT_IN_REFERENCE" in {n["code"] for n in c.notices.to_dicts()}


def _all_pairs():
    from sial_core import systems as S
    vits = list(S.VITRAGE_SYSTEMS)
    return [(vits[i % len(vits)], d) for i, d in enumerate(S.DOOR_SYSTEMS)] + [(v, "КПТ74") for v in vits]


@pytest.mark.parametrize("vit,door", _all_pairs())
def test_every_thickness_every_system_no_lost_profiles(vit, door):
    """4–56 мм для каждой системы: каждая отрезанная деталь есть в заявке, масса профилей > 0."""
    from sial_core import calculator as K
    for t in range(4, 57):
        o = GS._variant(f"СИАЛ {vit}", f"СИАЛ {door}", f"СПД {t} мм")
        c, spec, _ = K.run(o)
        codes = {n["code"] for n in c.notices.to_dicts()}
        assert "PROFILE_NOT_IN_REFERENCE" not in codes, (vit, door, t)
        arts = {r["art"] for r in spec}
        assert {a for (a, _), p in c.pieces.items() if p} <= arts, (vit, door, t)
        assert all((r["mass"] or 0) > 0 for r in spec if r.get("bars")), (vit, door, t, [r["art"] for r in spec if r.get("bars") and not r["mass"]])


@pytest.mark.parametrize("span,light", [(1000, True), (1001, False)])
def test_light_rigel_boundary_exactly_1000(span, light):
    """Облегчённый ригель КП45303-3 — при чистом пролёте ≤ 1000 мм (граница включительно), иначе КП45551."""
    from sial_core import calculator as K
    mid = span + 50  # среднее поле: чистый пролёт = w − 25 − 25
    order = {"order": "T", "color": "Белый", "glass": "СПД 40 мм", "products": [
        {"mark": "В-1", "kind": "vitrage", "system": "СИАЛ КП50", "qty": 1, "W": 600 + mid + 600, "H": 2000,
         "rows_from_top": [1000, 1000], "door_height": 2000, "bays": [{"w": 600}, {"w": mid}, {"w": 600}]}]}
    c, _, _ = K.run(order)
    cuts = {a: [round(x, 1) for x in p] for (a, _), p in c.pieces.items()}
    # верхний и нижний ригели всегда основные; облегчённым может быть только средний
    assert cuts.get("КП45303-3", []).count(float(span)) == (1 if light else 0)
    assert cuts.get("КП45551", []).count(float(span)) == (2 if light else 3)


def test_zero_size_pane_is_reported_not_added():
    from sial_core.calculator import Calc
    c = Calc({}, {}, 50)
    c.pane("В-9", 0, 500, 1, "facade")
    assert c.glass == [] and "DEGENERATE_PANE" in {n["code"] for n in c.notices.to_dicts()}
