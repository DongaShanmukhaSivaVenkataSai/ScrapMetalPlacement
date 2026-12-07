"""
Charge recipe optimizer (Problem 3: "a desired chemistry followed in furnace").

Given a furnace profile and the material available in the yard, find the
cheapest charge (sponge iron, scrap grades, cast/pig iron) that taps the
furnace's liquid tonnage with a chemistry inside the steel specification.

Method: linear program (core/lp.py). With the liquid tonnage fixed, every
constraint is linear in the tonnes charged per grade:
- liquid:      sum(t_g * yield_g)                              = tap_tons
- chemistry:   sum(t_g * yield_g * c_g,el * recovery_el)       <= max_el * tap_tons  (>= for min)
- max share:   t_g                                             <= share_g * sum(t)
- stock:       t_g                                             <= on hand
and minimizing total cost is the same as minimizing cost per liquid tonne.

If the yard cannot supply a compliant charge, the optimizer re-solves with
outside material allowed: first maximizing the use of yard stock (least liquid
steel from outside material), then minimizing cost, and reports the per-grade
shortfall.
"""

from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from problem2.core.furnace_specs import (
    COMBINED_ELEMENTS,
    ELEMENT_RECOVERY,
    ELEMENTS,
    SCRAP_GRADES,
    FurnaceProfile,
)
from problem2.core.lp import solve_lp
from problem2.core.models import YardState

_EPS = 1e-9
_MIN_COMPONENT_TONS = 0.01
# Solve slightly inside each limit (wt%) so rounding tonnes to 0.01 t can't push a heat off spec.
_SPEC_MARGIN = 1e-4
_OUTSIDE_PENALTY = 1e6  # Rs per liquid tonne from outside the yard (>> any price difference)


class RecipeComponent(BaseModel):
    grade: str
    tons: float
    fraction: float
    cost: float


class SpecCheck(BaseModel):
    element: str
    value: float
    min: Optional[float] = None
    max: Optional[float] = None
    ok: bool


class Recipe(BaseModel):
    furnace_id: str
    steel_grade: str
    tap_tons: float = Field(..., description="Liquid steel the charge is solved for")
    charge_tons: float = Field(0.0, description="Total material charged")
    feasible: bool = Field(..., description="True if the yard stock can supply a compliant charge")
    components: List[RecipeComponent] = Field(default_factory=list)
    liquid_tons: float = 0.0
    chemistry: Dict[str, float] = Field(default_factory=dict)
    spec_checks: List[SpecCheck] = Field(default_factory=list)
    cost_total: float = 0.0
    cost_per_liquid_ton: float = 0.0
    shortfall: Dict[str, float] = Field(default_factory=dict, description="Grade -> tonnes missing from the yard")
    notes: List[str] = Field(default_factory=list)


def yard_availability(yard_state: YardState) -> Dict[str, float]:
    """Tonnes on hand per grade across all accessible bays."""
    stock: Dict[str, float] = {}
    for bay in yard_state.bays:
        if not bay.is_aisle_accessible:
            continue
        for b in bay.batches:
            stock[b.grade] = stock.get(b.grade, 0.0) + b.weight_tons
    return stock


class GradeProps(BaseModel):
    """Measured/estimated properties of the stock of one grade (overrides the furnace_specs averages)."""
    chemistry: Dict[str, float] = Field(default_factory=dict, description="Element -> wt% (missing = grade average)")
    metallic_yield: Optional[float] = Field(default=None, gt=0, le=1)


GradeOverrides = Optional[Dict[str, GradeProps]]


def stock_overrides(yard_state: YardState) -> Dict[str, GradeProps]:
    """
    Tonnage-weighted chemistry/yield of the stock of each grade, for grades where at least one
    accessible batch carries a gate-grading estimate (other batches count at the grade average).
    """
    acc: Dict[str, Dict] = {}
    for bay in yard_state.bays:
        if not bay.is_aisle_accessible:
            continue
        for b in bay.batches:
            if b.grade not in SCRAP_GRADES:
                continue
            spec = SCRAP_GRADES[b.grade]
            a = acc.setdefault(b.grade, {"t": 0.0, "measured": False, "chem": {}, "yield": 0.0})
            chem = {**spec.chemistry, **(b.estimated_chemistry or {})}
            a["measured"] |= bool(b.estimated_chemistry or b.estimated_yield)
            a["t"] += b.weight_tons
            a["yield"] += b.weight_tons * (b.estimated_yield or spec.metallic_yield)
            for el in ELEMENTS:
                a["chem"][el] = a["chem"].get(el, 0.0) + b.weight_tons * chem.get(el, 0.0)
    return {
        g: GradeProps(chemistry={el: v / a["t"] for el, v in a["chem"].items()}, metallic_yield=a["yield"] / a["t"])
        for g, a in acc.items() if a["measured"] and a["t"] > 0
    }


def _props(grade: str, overrides: GradeOverrides = None) -> Tuple[Dict[str, float], float]:
    spec = SCRAP_GRADES[grade]
    o = overrides.get(grade) if overrides else None
    if o is None:
        return spec.chemistry, spec.metallic_yield
    return {**spec.chemistry, **o.chemistry}, (o.metallic_yield or spec.metallic_yield)


def _element_coeff(grade: str, el: str, overrides: GradeOverrides = None) -> float:
    """Liquid-steel mass of `el` per tonne of `grade` charged (in % x t)."""
    chem, yld = _props(grade, overrides)
    parts = COMBINED_ELEMENTS.get(el, (el,))
    return sum(yld * chem.get(p, 0.0) * ELEMENT_RECOVERY.get(p, 1.0) for p in parts)


def _yield(grade: str, overrides: GradeOverrides = None) -> float:
    return _props(grade, overrides)[1]


def compute_chemistry(blend_tons: Dict[str, float], overrides: GradeOverrides = None) -> Tuple[Dict[str, float], float]:
    """Returns (liquid chemistry in wt%, liquid tonnes) for a charge of grade -> tonnes."""
    liquid = sum(t * _yield(g, overrides) for g, t in blend_tons.items())
    if liquid <= 0:
        return {}, 0.0
    chem = {el: sum(t * _element_coeff(g, el, overrides) for g, t in blend_tons.items()) / liquid
            for el in ELEMENTS}
    for key, parts in COMBINED_ELEMENTS.items():
        chem[key] = sum(chem[p] for p in parts)
    return chem, liquid


def check_spec(chemistry: Dict[str, float], profile: FurnaceProfile) -> List[SpecCheck]:
    checks = []
    for el, (lo, hi) in profile.spec.items():
        v = chemistry.get(el)
        if v is None:
            v = sum(chemistry.get(p, 0.0) for p in COMBINED_ELEMENTS.get(el, (el,)))
        ok = (lo is None or v >= lo - 1e-6) and (hi is None or v <= hi + 1e-6)
        checks.append(SpecCheck(element=el, value=round(v, 4), min=lo, max=hi, ok=ok))
    return checks


def chargeable_grades(profile: FurnaceProfile) -> List[str]:
    """Allowed grades that have chemistry data and may enter a steel furnace (never non-ferrous)."""
    return [g for g in profile.allowed_grades if g in SCRAP_GRADES and SCRAP_GRADES[g].chargeable]


def _solve_blocks(
    blocks: List[Tuple[FurnaceProfile, List[str], float]],
    available: Optional[Dict[str, float]],
    allow_outside: bool,
    safety_margin: float = 0.0,
    overrides: GradeOverrides = None,
) -> Optional[List[Dict[str, Tuple[float, float]]]]:
    """
    One LP over several charges that share the yard stock. Each block is
    (profile, grades, liquid tonnes); a block's chemistry/share limits apply to
    its own total. Returns per block: grade -> (tonnes from yard, tonnes from
    outside), or None if infeasible.
    """
    limited = available is not None
    outside = allow_outside and limited
    index: List[Tuple[int, str, bool]] = []  # (block, grade, is_outside)
    for b, (_, grades, _) in enumerate(blocks):
        index += [(b, g, False) for g in grades]
        if outside:
            index += [(b, g, True) for g in grades]
    nv = len(index)

    def row(fn) -> List[float]:
        return [fn(b, g, out) for b, g, out in index]

    rows = []
    for bi, (profile, grades, liquid) in enumerate(blocks):
        rows.append((row(lambda b, g, o: _yield(g, overrides) if b == bi else 0.0), "=", liquid))
        for el, (lo, hi) in profile.spec.items():
            coeffs = row(lambda b, g, o, el=el: _element_coeff(g, el, overrides) if b == bi else 0.0)
            if hi is not None:
                rows.append((coeffs, "<=", (hi * (1 - safety_margin) - _SPEC_MARGIN) * liquid))
            if lo is not None:
                rows.append((coeffs, ">=", (lo * (1 + safety_margin) + _SPEC_MARGIN) * liquid))
        for g in grades:
            share = profile.allowed_grades[g]
            if share < 1.0:
                rows.append((row(lambda b, h, o, g=g, share=share: ((1.0 if h == g else 0.0) - share) if b == bi else 0.0),
                             "<=", 0.0))
    if limited:
        for g in sorted({g for _, grades, _ in blocks for g in grades}):
            rows.append((row(lambda b, h, o, g=g: 1.0 if (h == g and not o) else 0.0), "<=",
                         max(0.0, available.get(g, 0.0))))

    # Outside material first minimizes the liquid steel it supplies (use as much yard stock as the
    # spec allows; minimizing outside *tonnes* would wrongly favour high-yield grades), then cost.
    # One weighted objective: the penalty per outside liquid tonne exceeds any price difference.
    penalty = _OUTSIDE_PENALTY if outside else 0.0
    result = solve_lp(row(lambda b, g, o: SCRAP_GRADES[g].price_per_ton + (penalty * _yield(g, overrides) if o else 0.0)),
                      rows)
    if result is None:
        return None
    out: List[Dict[str, List[float]]] = [{g: [0.0, 0.0] for g in grades} for _, grades, _ in blocks]
    for (b, g, is_out), v in zip(index, result[0]):
        out[b][g][1 if is_out else 0] += v
    return [{g: (y, o) for g, (y, o) in d.items()} for d in out]


def recipe_from_blend(
    profile: FurnaceProfile,
    tap: float,
    solution: Dict[str, Tuple[float, float]],
    feasible: bool,
    notes: Optional[List[str]] = None,
    overrides: GradeOverrides = None,
) -> Recipe:
    """Builds a Recipe from grade -> (yard tonnes, outside tonnes)."""
    shortfall = {g: round(o, 2) for g, (_, o) in solution.items() if o > _MIN_COMPONENT_TONS}
    blend = {g: y + o for g, (y, o) in solution.items() if y + o > _MIN_COMPONENT_TONS}
    chem, liquid = compute_chemistry(blend, overrides)
    charge = sum(blend.values())
    cost = sum(t * SCRAP_GRADES[g].price_per_ton for g, t in blend.items())
    components = [
        RecipeComponent(
            grade=g, tons=round(t, 2), fraction=round(t / charge, 4),
            cost=round(t * SCRAP_GRADES[g].price_per_ton, 2),
        )
        for g, t in sorted(blend.items(), key=lambda kv: -kv[1])
    ]
    return Recipe(
        furnace_id=profile.furnace_id,
        steel_grade=profile.steel_grade,
        tap_tons=tap,
        charge_tons=round(charge, 2),
        feasible=feasible,
        components=components,
        liquid_tons=round(liquid, 2),
        chemistry={el: round(v, 4) for el, v in chem.items()},
        spec_checks=check_spec(chem, profile),
        cost_total=round(cost, 2),
        cost_per_liquid_ton=round(cost / liquid, 2) if liquid else 0.0,
        shortfall=shortfall,
        notes=list(notes or []),
    )


def optimize_recipe(
    profile: FurnaceProfile,
    available: Optional[Dict[str, float]],
    tap_tons: Optional[float] = None,
    safety_margin: float = 0.0,
    overrides: GradeOverrides = None,
) -> Recipe:
    """
    Cheapest in-spec charge for one heat.

    available: grade -> tonnes on hand (None = unlimited, i.e. ideal recipe).
    tap_tons: liquid steel to make (default: the furnace's tap size).
    safety_margin: solve this fraction inside every limit (0.05 = aim 5% below each max),
        to absorb scrap chemistry variation (see evaluation/schedule_eval.py).
    overrides: per-grade chemistry/yield of the actual stock (e.g. from gate grading).
    """
    tap = tap_tons or profile.tap_tons
    grades = chargeable_grades(profile)
    notes: List[str] = []
    skipped = [g for g in profile.allowed_grades if g not in grades]
    if skipped:
        notes.append(f"Ignored grades without chemistry data or not chargeable: {', '.join(skipped)}")
    if safety_margin:
        notes.append(f"Solved {safety_margin:.0%} inside each chemistry limit.")

    found = _solve_blocks([(profile, grades, tap)], available, False, safety_margin, overrides)
    feasible = found is not None
    if not feasible:
        found = _solve_blocks([(profile, grades, tap)], available or {}, True, safety_margin, overrides)
        if found is None:
            return Recipe(
                furnace_id=profile.furnace_id, steel_grade=profile.steel_grade, tap_tons=tap,
                feasible=False,
                notes=notes + ["No charge of the allowed materials can meet this steel specification."],
            )
        notes.append(
            "Yard stock is insufficient; showing the cheapest in-spec charge that uses as much yard "
            "stock as possible, and the tonnage to source."
        )
    return recipe_from_blend(profile, tap, found[0], feasible, notes, overrides)


class FurnaceAllocation(BaseModel):
    furnace_id: str
    heats: int
    yard_tons: Dict[str, float]
    outside_tons: Dict[str, float]
    cost_total: float


def optimize_day(
    furnace_heats: List[Tuple[FurnaceProfile, int]],
    available: Dict[str, float],
    safety_margin: float = 0.0,
    overrides: GradeOverrides = None,
) -> Optional[List[FurnaceAllocation]]:
    """
    Day-level allocation: shares the yard stock across all furnaces' heats in one LP
    (cheapest total, after using as much yard stock as the specs allow). Heats of one
    furnace share a spec, so they can all use the same blend: one block per furnace.
    Returns per-furnace totals for the day, or None if no allocation meets the specs.
    """
    blocks = [(p, chargeable_grades(p), p.tap_tons * n) for p, n in furnace_heats if n > 0]
    found = _solve_blocks(blocks, available, False, safety_margin, overrides)
    if found is None:
        found = _solve_blocks(blocks, available, True, safety_margin, overrides)
        if found is None:
            return None
    result = []
    for (p, _, _), sol, (_, n) in zip(blocks, found, [fh for fh in furnace_heats if fh[1] > 0]):
        result.append(FurnaceAllocation(
            furnace_id=p.furnace_id, heats=n,
            yard_tons={g: round(y, 3) for g, (y, _) in sol.items() if y > 1e-6},
            outside_tons={g: round(o, 3) for g, (_, o) in sol.items() if o > 1e-6},
            cost_total=round(sum((y + o) * SCRAP_GRADES[g].price_per_ton for g, (y, o) in sol.items()), 2),
        ))
    return result
