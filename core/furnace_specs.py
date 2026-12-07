"""
Charge materials, furnace steel specifications, and heat-cycle timings.

Reference plant: a Jalna (Maharashtra) induction-furnace melt shop making
mild-steel billets (IS 2831) for TMT rebar (IS 1786 Fe500D / Fe550D) from a
charge of sponge iron (DRI), steel scrap and some cast/pig iron.

Where the numbers come from (checked 2026-10-11):
- Furnace type and size (induction furnaces of 25 t and 30 t), charge
  materials (sponge iron + DRI + industrial scrap) and products: public
  company / industrial-visit descriptions of the reference plant.
- Scrap grade names and prices (Rs/t, ex-GST): Jalna mill grade card,
  steel-baba.com "Jalna scrap rate today" (card dated 1 Oct 2026). Prices
  marked ESTIMATE were not on that card.
- Sponge iron chemistry: typical Indian coal-based DRI specifications
  (metallic Fe ~81%, total Fe ~88-91%, C ~0.25%, S 0.03-0.07%, P 0.05-0.07%).
- Steel limits: IS 1786:2008 chemical limits as commonly quoted (C, S, P,
  S+P). Cu/Sn/Cr/Ni are plant residual aims (ASSUMED), not IS limits.

!! STILL PLACEHOLDERS !!
Scrap chemistry per grade, metallic yields, element recoveries, heat
timings and share limits are typical values, not plant measurements. Replace
them with spectrometer averages, the plant's own aims and measured
tap-to-tap times. This is the single file to edit; the recipe optimizer,
scheduler, gate audit and placement demand profile all read it.

Units:
- Element concentrations: weight % in the material's metallic content.
- Yield: fraction of charged weight that becomes liquid metal.
- Price: Rs per tonne of material.

Induction furnaces have no oxidising/refining slag practice, so S, P and
the tramp elements (Cu, Sn, Ni, Cr) in the charge end up in the billet:
the charge mix is the only control. That is what the recipe optimizer does.
"""

from typing import Dict, Optional, Tuple

from pydantic import BaseModel, Field

from problem2.core.models import MetalCategory, StorageType

ELEMENTS = ("C", "Mn", "S", "P", "Cu", "Sn", "Cr", "Ni")

# Fraction of each element in the charge that ends up in the liquid steel.
# S, P, Cu, Sn, Ni: not removed in an induction furnace (no refining slag).
# C: partly burnt reducing the FeO in sponge iron. Mn/Cr: partly oxidised.
ELEMENT_RECOVERY: Dict[str, float] = {
    "C": 0.60,
    "Mn": 0.70,
    "S": 1.00,
    "P": 1.00,
    "Cu": 1.00,
    "Sn": 1.00,
    "Cr": 0.90,
    "Ni": 1.00,
}

# Combined limits: spec key -> elements summed (IS 1786 limits S+P together).
COMBINED_ELEMENTS: Dict[str, Tuple[str, ...]] = {"S+P": ("S", "P")}


class ScrapGradeSpec(BaseModel):
    grade: str
    description: str
    category: MetalCategory
    local_name: str = Field("", description="Name on the local mill grade card / trade name")
    storage: StorageType = StorageType.OPEN_YARD
    chargeable: bool = Field(True, description="False for material that must never enter a steel furnace")
    chemistry: Dict[str, float] = Field(..., description="Element -> weight %")
    metallic_yield: float = Field(..., gt=0, le=1)
    price_per_ton: float = Field(..., ge=0, description="Rs per tonne")
    price_source: str = ""
    bulk_density_t_m3: float = Field(..., gt=0, description="Loose pile density, used by the gate audit")


_CARD = "Jalna mill grade card, 1 Oct 2026"
_DEALER = "Jalna dealer range, 9 Oct 2026 (mid-point)"
_EST = "ESTIMATE (not on the local card)"

SCRAP_GRADES: Dict[str, ScrapGradeSpec] = {
    g.grade: g
    for g in [
        # --- Steel scrap (cleanest / lowest residuals first) ---
        ScrapGradeSpec(
            grade="PUNCHING", local_name="Punching", category=MetalCategory.FERROUS_CARBON,
            description="CR sheet punchings and press cuttings (new, very clean, low residuals)",
            chemistry={"C": 0.08, "Mn": 0.35, "S": 0.012, "P": 0.015, "Cu": 0.05, "Sn": 0.005, "Cr": 0.03, "Ni": 0.03},
            metallic_yield=0.97, price_per_ton=38800, price_source=_CARD, bulk_density_t_m3=1.20,
        ),
        ScrapGradeSpec(
            grade="END_CUT", local_name="End Cut", category=MetalCategory.FERROUS_CARBON,
            description="Billet / TMT end cuts and rolling-mill returns (known chemistry)",
            chemistry={"C": 0.22, "Mn": 0.75, "S": 0.028, "P": 0.030, "Cu": 0.15, "Sn": 0.010, "Cr": 0.08, "Ni": 0.08},
            metallic_yield=0.97, price_per_ton=37800, price_source=_CARD, bulk_density_t_m3=1.80,
        ),
        ScrapGradeSpec(
            grade="STRUCTURE", local_name="Structure", category=MetalCategory.FERROUS_CARBON,
            description="Old structural steel: angles, channels, joists, plates",
            chemistry={"C": 0.20, "Mn": 0.70, "S": 0.032, "P": 0.032, "Cu": 0.20, "Sn": 0.015, "Cr": 0.10, "Ni": 0.08},
            metallic_yield=0.94, price_per_ton=37300, price_source=_CARD, bulk_density_t_m3=1.00,
        ),
        ScrapGradeSpec(
            grade="MELTING", local_name="Melting", category=MetalCategory.FERROUS_CARBON,
            description="Mixed melting scrap (bundles and loose MS)",
            chemistry={"C": 0.15, "Mn": 0.50, "S": 0.035, "P": 0.035, "Cu": 0.25, "Sn": 0.020, "Cr": 0.12, "Ni": 0.10},
            metallic_yield=0.92, price_per_ton=36800, price_source=_CARD, bulk_density_t_m3=0.90,
        ),
        ScrapGradeSpec(
            grade="HMS-1", local_name="HMS 1 (Heavy)", category=MetalCategory.FERROUS_CARBON,
            description="Heavy melting scrap #1 (>6 mm, clean)",
            chemistry={"C": 0.18, "Mn": 0.60, "S": 0.032, "P": 0.030, "Cu": 0.22, "Sn": 0.018, "Cr": 0.12, "Ni": 0.10},
            metallic_yield=0.92, price_per_ton=34800, price_source=_CARD + " ('Heavy')", bulk_density_t_m3=1.10,
        ),
        ScrapGradeSpec(
            grade="HMS-2", local_name="HMS 2", category=MetalCategory.FERROUS_CARBON,
            description="Heavy melting scrap #2 (thinner, coated, higher residuals)",
            chemistry={"C": 0.15, "Mn": 0.45, "S": 0.045, "P": 0.042, "Cu": 0.38, "Sn": 0.035, "Cr": 0.15, "Ni": 0.12},
            metallic_yield=0.88, price_per_ton=30500, price_source=_DEALER, bulk_density_t_m3=0.90,
        ),
        ScrapGradeSpec(
            grade="LIGHT_MIXED", local_name="LC / L2", category=MetalCategory.FERROUS_CARBON,
            description="Light / mixed low-grade scrap (thin sheet, mixed yard lots)",
            chemistry={"C": 0.12, "Mn": 0.40, "S": 0.055, "P": 0.050, "Cu": 0.42, "Sn": 0.040, "Cr": 0.15, "Ni": 0.12},
            metallic_yield=0.84, price_per_ton=30800, price_source=_CARD + " ('LC'/'L2'; grade meaning ASSUMED)",
            bulk_density_t_m3=0.60,
        ),
        ScrapGradeSpec(
            grade="TURNINGS_OILY", local_name="Turning", category=MetalCategory.FERROUS_CARBON,
            storage=StorageType.COVERED_SHED,
            description="Machining turnings/borings with cutting oil (moisture penalty at the gate)",
            chemistry={"C": 0.40, "Mn": 0.70, "S": 0.060, "P": 0.040, "Cu": 0.25, "Sn": 0.020, "Cr": 0.20, "Ni": 0.10},
            metallic_yield=0.84, price_per_ton=33800, price_source=_CARD, bulk_density_t_m3=0.60,
        ),
        # --- Carbon units ---
        ScrapGradeSpec(
            grade="CAST_IRON", local_name="Cast iron (industrial)", category=MetalCategory.CAST_IRON,
            description="Cast iron scrap (machine parts, engine blocks)",
            chemistry={"C": 3.40, "Mn": 0.60, "S": 0.080, "P": 0.120, "Cu": 0.10, "Sn": 0.010, "Cr": 0.08, "Ni": 0.05},
            metallic_yield=0.95, price_per_ton=32000, price_source=_DEALER, bulk_density_t_m3=2.20,
        ),
        ScrapGradeSpec(
            grade="PIG_IRON", local_name="Pig iron (steel grade)", category=MetalCategory.CAST_IRON,
            description="Steel-grade pig iron ingots (clean carbon units, very low residuals)",
            chemistry={"C": 4.00, "Mn": 0.50, "S": 0.030, "P": 0.100, "Cu": 0.01, "Sn": 0.002, "Cr": 0.02, "Ni": 0.02},
            metallic_yield=0.97, price_per_ton=39000, price_source=_EST, bulk_density_t_m3=3.50,
        ),
        # --- Virgin iron units ---
        ScrapGradeSpec(
            grade="SPONGE_IRON", local_name="Sponge iron (coal-based DRI)", category=MetalCategory.DRI,
            storage=StorageType.COVERED_SHED,
            description="Coal-based sponge iron lumps: dilutes Cu/Sn, but brings P, S and gangue (slag)",
            chemistry={"C": 0.25, "Mn": 0.05, "S": 0.030, "P": 0.050, "Cu": 0.005, "Sn": 0.001, "Cr": 0.01, "Ni": 0.01},
            metallic_yield=0.86, price_per_ton=27000, price_source=_EST, bulk_density_t_m3=1.70,
        ),
        # --- Quarantine: picked out of incoming loads, sold on, never charged ---
        ScrapGradeSpec(
            grade="SS-304", local_name="Stainless steel 304 (solids)", category=MetalCategory.STAINLESS_STEEL,
            storage=StorageType.COVERED_SHED, chargeable=False,
            description="Stainless pick-outs (Cr/Ni would ruin MS billets; never charged)",
            chemistry={"C": 0.06, "Mn": 1.50, "Cu": 0.40, "Cr": 18.2, "Ni": 8.10},
            metallic_yield=0.95, price_per_ton=115000, price_source=_DEALER, bulk_density_t_m3=1.30,
        ),
        ScrapGradeSpec(
            grade="CU_BERRY", local_name="Copper wire (bright)", category=MetalCategory.NON_FERROUS_COPPER,
            storage=StorageType.COVERED_SHED, chargeable=False,
            description="Copper pick-outs (non-ferrous; never charged)",
            chemistry={"Cu": 99.9}, metallic_yield=0.99, price_per_ton=540000, price_source=_DEALER,
            bulk_density_t_m3=1.60,
        ),
        ScrapGradeSpec(
            grade="AL_EXTRUSION", local_name="Aluminium (mixed)", category=MetalCategory.NON_FERROUS_ALUMINUM,
            chargeable=False,
            description="Aluminium pick-outs (non-ferrous; never charged)",
            chemistry={}, metallic_yield=0.97, price_per_ton=185000, price_source=_DEALER, bulk_density_t_m3=0.45,
        ),
    ]
}


class FurnaceProfile(BaseModel):
    furnace_id: str
    steel_grade: str = Field(..., description="Product made in this furnace")
    tap_tons: float = Field(..., gt=0, description="Liquid steel tapped per heat (furnace capacity)")
    heats_per_day: int = Field(..., ge=1, le=16)
    # Materials this furnace may melt, with the maximum share of the charge.
    allowed_grades: Dict[str, float]
    # Element (or combined key such as "S+P") -> (min %, max %) in the liquid steel. None = no bound.
    spec: Dict[str, Tuple[Optional[float], Optional[float]]]
    melt_minutes: float = 150.0
    refine_minutes: float = 20.0   # sampling, temperature, de-slagging
    tap_minutes: float = 10.0
    turnaround_minutes: float = 15.0  # lining check / patching before next charge


# IS 1786:2008 cast limits as commonly quoted (verify against the BIS text).
_FE500D = {"C": (None, 0.25), "S": (None, 0.040), "P": (None, 0.040), "S+P": (None, 0.075)}
_FE550D = {"C": (None, 0.25), "S": (None, 0.040), "P": (None, 0.040), "S+P": (None, 0.070)}
# Plant residual aims for ductile rebar (ASSUMED; IS 1786 has no Cu/Sn limit).
_RESIDUALS_500 = {"Cu": (None, 0.30), "Sn": (None, 0.030), "Cr": (None, 0.25), "Ni": (None, 0.25)}
_RESIDUALS_550 = {"Cu": (None, 0.25), "Sn": (None, 0.025), "Cr": (None, 0.20), "Ni": (None, 0.20)}

# Sponge iron up to ~50% of the charge (typical Indian induction practice).
_MIX_500 = {
    "SPONGE_IRON": 0.50, "HMS-1": 1.0, "HMS-2": 0.50, "MELTING": 0.60, "STRUCTURE": 0.60,
    "PUNCHING": 0.40, "END_CUT": 0.30, "LIGHT_MIXED": 0.20, "TURNINGS_OILY": 0.10,
    "CAST_IRON": 0.15, "PIG_IRON": 0.15,
}
_MIX_550 = {
    "SPONGE_IRON": 0.50, "HMS-1": 1.0, "HMS-2": 0.25, "MELTING": 0.40, "STRUCTURE": 0.50,
    "PUNCHING": 0.50, "END_CUT": 0.40, "CAST_IRON": 0.10, "PIG_IRON": 0.15,
}

FURNACE_PROFILES: Dict[str, FurnaceProfile] = {
    p.furnace_id: p
    for p in [
        FurnaceProfile(
            furnace_id="F1", steel_grade="MS billet for TMT Fe500D",
            tap_tons=25.0, heats_per_day=6, allowed_grades=_MIX_500, spec={**_FE500D, **_RESIDUALS_500},
        ),
        FurnaceProfile(
            furnace_id="F2", steel_grade="MS billet for TMT Fe500D",
            tap_tons=25.0, heats_per_day=6, allowed_grades=_MIX_500, spec={**_FE500D, **_RESIDUALS_500},
        ),
        FurnaceProfile(
            furnace_id="F3", steel_grade="MS billet for TMT Fe550D",
            tap_tons=30.0, heats_per_day=5, allowed_grades=_MIX_550, spec={**_FE550D, **_RESIDUALS_550},
            melt_minutes=170,
        ),
        FurnaceProfile(
            furnace_id="F4", steel_grade="MS billet for TMT Fe550D",
            tap_tons=30.0, heats_per_day=5, allowed_grades=_MIX_550, spec={**_FE550D, **_RESIDUALS_550},
            melt_minutes=170,
        ),
    ]
}


# Planning aim inside every chemistry limit (fraction). At 0 the planned charge sits on the
# P limit and ~half the heats would tap off spec under typical scrap variation; 5% cuts the
# expected off-spec heats by about a third for ~1.6% more charge cost per liquid tonne
# (evaluation/schedule_eval.py). A plant policy choice: weigh against the cost of an
# off-spec heat, and lower it once pile chemistry is measured (gate grading / spectrometer).
PLAN_SAFETY_MARGIN = 0.05


def get_grade_spec(grade: str) -> Optional[ScrapGradeSpec]:
    return SCRAP_GRADES.get(grade)


def get_furnace_profile(furnace_id: str) -> Optional[FurnaceProfile]:
    return FURNACE_PROFILES.get(furnace_id)
