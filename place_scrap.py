#!/usr/bin/env python3
"""
Scrap Metal Warehouse Placement CLI (Problem 2)
Supports:
  --demo         : Runs standard benchmark scenarios demonstrating constraints & 5-factor scoring
  --interactive  : Prompts user for flexible inputs in terminal
  --batch <path> : Evaluates multiple incoming shipments from a JSON file
"""

import sys
import json
import argparse
from pathlib import Path

# Ensure project root is in sys.path
root_dir = str(Path(__file__).resolve().parent.parent)
if root_dir not in sys.path:
    sys.path.insert(0, root_dir)

from typing import Optional
from problem2.core.models import (
    ScrapBatch,
    MetalCategory,
    StorageType,
    PriorityLevel,
)
from problem2.core.engine import ScrapPlacementEngine
from problem2.core.presets import SAMPLE_PRESET_BATCHES


def print_recommendation_table(result):
    batch = result.batch
    print("\n" + "=" * 80)
    print(f"📦 INCOMING SCRAP SHIPMENT: {batch.batch_id} | Grade: {batch.grade} ({batch.metal_category.value})")
    print(f"   Weight: {batch.weight_tons}t | Volume: {batch.volume_m3}m³ | Priority: {batch.production_priority.value} | Storage: {batch.storage_required.value}")
    print("=" * 80)

    print(f"\n🔍 STAGE 1: HARD CONSTRAINTS FILTER ({result.valid_bays_count} of {result.total_bays_count} bays eligible)")
    if result.rejected_bays:
        print("   ❌ Ineligible / Rejected Bays:")
        for rej in result.rejected_bays:
            print(f"      • {rej['name']}: {rej['reasons']}")
    else:
        print("   All bays passed hard constraints.")

    print(f"\n🏆 STAGE 2: 5-FACTOR MULTI-OBJECTIVE RANKING (Top Valid Locations):")
    print("-" * 80)
    print(f"{'Rank':<5}{'Bay Name':<28}{'Zone':<20}{'Score':<8}{'Slot':<6}{'Blocking':<10}")
    print("-" * 80)
    for rec in result.recommendations[:5]:
        b = rec.breakdown
        print(f"{rec.rank:<5}{rec.bay_name:<28}{rec.zone:<20}{rec.total_score:<8}{b.target_slot_index:<6}{b.blocking_batches_count:<10}")

    if result.recommendations:
        best = result.recommendations[0]
        b = best.breakdown
        print("-" * 80)
        print(f"💡 OPTIMAL RECOMMENDATION: {best.bay_name} (Rank #1, Score: {best.total_score}/100)")
        print(f"   Score Breakdown:")
        print(f"     • Furnace Demand Proximity : {b.furnace_demand_score}/100")
        print(f"     • Retrieval Accessibility  : {b.retrieval_access_score}/100 (Slot {b.target_slot_index}, {b.blocking_batches_count} blocking)")
        print(f"     • FIFO & Aging Priority    : {b.fifo_priority_score}/100")
        print(f"     • Grade Consolidation      : {b.grade_consolidation_score}/100")
        print(f"     • Space Utilization        : {b.space_utilization_score}/100")
        print(f"   Explanation:")
        print(f"     {b.explanation}")
    print("=" * 80 + "\n")


def run_demo():
    print("\n" + "#" * 80)
    print("  SCRAP METAL YARD PLACEMENT OPTIMIZATION - PROBLEM 2 DEMONSTRATION")
    print("#" * 80)

    engine = ScrapPlacementEngine(prepopulate=True)

    # Scenario 1: Standard HMS-1 arriving
    print("\n>>> TEST SCENARIO 1: Standard Heavy Melting Scrap HMS-1 (28t)")
    preset1 = SAMPLE_PRESET_BATCHES["hms1_standard"]
    batch1 = ScrapBatch(**preset1)
    res1 = engine.recommend(batch1)
    print_recommendation_table(res1)

    # Scenario 2: Urgent HMS-1 batch (Showcasing Retrieval Accessibility & FIFO)
    print("\n>>> TEST SCENARIO 2: Urgent Charge for Furnace 2 (Needs Front Slot & FIFO Protection)")
    preset2 = SAMPLE_PRESET_BATCHES["hms1_urgent"]
    batch2 = ScrapBatch(**preset2)
    res2 = engine.recommend(batch2)
    print_recommendation_table(res2)

    # Scenario 3: Sponge iron (Showcasing Covered Storage Hard Constraint)
    print("\n>>> TEST SCENARIO 3: Sponge Iron / DRI Truck (Main Iron Unit, Must be in a Dry Covered Shed)")
    preset3 = SAMPLE_PRESET_BATCHES["sponge_iron"]
    batch3 = ScrapBatch(**preset3)
    res3 = engine.recommend(batch3)
    print_recommendation_table(res3)

    # Scenario 4: Non-ferrous Copper Wire (Showcasing Strict Segregation)
    print("\n>>> TEST SCENARIO 4: Copper Picked Out of a Steel Load (Quarantine, Strict Segregation)")
    preset4 = SAMPLE_PRESET_BATCHES["copper_wire"]
    batch4 = ScrapBatch(**preset4)
    res4 = engine.recommend(batch4)
    print_recommendation_table(res4)

    # Scenario 5: Overweight Bulk load (Showcasing Capacity Rejection)
    print("\n>>> TEST SCENARIO 5: Overweight 150t Load (Hard Constraint Capacity Failure)")
    preset5 = SAMPLE_PRESET_BATCHES["overweight_bulk"]
    batch5 = ScrapBatch(**preset5)
    res5 = engine.recommend(batch5)
    print_recommendation_table(res5)


def print_yard_status(engine: ScrapPlacementEngine):
    print("\n" + "=" * 80)
    print("📍 CURRENT YARD STATUS (Bays & Stacking Slots):")
    print("-" * 80)
    for bay in engine.yard_state.bays:
        slots_str = []
        for s in bay.slots:
            if s.batch:
                slots_str.append(f"[S{s.slot_index}: {s.batch.grade} {s.batch.weight_tons}t]")
            else:
                slots_str.append(f"[S{s.slot_index}: Free]")
        print(f"  • {bay.name:<32} ({bay.current_weight_tons:.1f}/{bay.max_weight_tons}t): {' '.join(slots_str)}")
    print("=" * 80)


def run_interactive():
    # Starts completely empty so the user can place scrap step-by-step
    engine = ScrapPlacementEngine(prepopulate=False)
    print("\n" + "=" * 80)
    print("  🏭 INTERACTIVE SCRAP METAL PLACEMENT WIZARD")
    print("  (Starting with a 100% EMPTY Yard - All bays and slots are free)")
    print("=" * 80)

    batch_num = 1
    while True:
        print_yard_status(engine)
        print(f"\n--- Inbound Scrap Shipment #{batch_num} ---")
        print("(Press Enter on prompts to accept defaults, or type 'q' to finish)")

        categories = list(MetalCategory)
        print("\nSelect Metal Category:")
        for idx, c in enumerate(categories, 1):
            print(f"  [{idx}] {c.value}")
        cat_in = input(f"Choice (1-{len(categories)}) [default: 1, 'q' to quit]: ").strip()
        if cat_in.lower() in ("q", "quit", "exit"):
            break
        cat_idx = int(cat_in or "1") - 1
        selected_cat = categories[cat_idx]

        grade = input(f"Enter Grade (e.g. HMS-1, PUNCHING, SPONGE_IRON) [default: HMS-1]: ").strip() or "HMS-1"
        weight = float(input("Enter Weight in tons (e.g. 25.0) [default: 25.0]: ").strip() or "25.0")
        volume = float(input("Enter Volume in m³ (e.g. 20.0) [default: 20.0]: ").strip() or "20.0")

        storage_choices = list(StorageType)
        print("\nStorage Requirement:")
        for idx, s in enumerate(storage_choices, 1):
            print(f"  [{idx}] {s.value}")
        s_idx = int(input(f"Choice (1-{len(storage_choices)}) [default: 1]: ").strip() or "1") - 1
        selected_storage = storage_choices[s_idx]

        priority_choices = list(PriorityLevel)
        print("\nProduction Priority:")
        for idx, p in enumerate(priority_choices, 1):
            print(f"  [{idx}] {p.value}")
        p_idx = int(input(f"Choice (1-{len(priority_choices)}) [default: 2]: ").strip() or "2") - 1
        selected_priority = priority_choices[p_idx]

        batch = ScrapBatch(
            batch_id=f"INBOUND-{grade[:4]}-{batch_num:02d}",
            metal_category=selected_cat,
            grade=grade,
            weight_tons=weight,
            volume_m3=volume,
            storage_required=selected_storage,
            production_priority=selected_priority,
        )

        result = engine.recommend(batch)
        print_recommendation_table(result)

        if result.recommendations:
            best = result.recommendations[0]
            place = input(f"Commit batch into {best.bay_name} at Slot {best.breakdown.target_slot_index}? (y/n) [default: y]: ").strip() or "y"
            if place.lower().startswith("y"):
                success, msg = engine.commit_placement(batch, best.bay_id)
                print(f"✓ Placement Confirmed: {msg}")
                batch_num += 1
            else:
                print("Placement skipped.")

        cont = input("\nAdd another batch? (y/n) [default: y]: ").strip() or "y"
        if not cont.lower().startswith("y"):
            break

    print("\nFinal Yard Status:")
    print_yard_status(engine)
    print("Session finished.")


def run_batch_file(filepath: str):
    print(f"\nProcessing batch file: {filepath}...")
    with open(filepath, "r") as f:
        batches_data = json.load(f)

    engine = ScrapPlacementEngine()
    for item in batches_data:
        batch = ScrapBatch(**item)
        res = engine.recommend(batch)
        print_recommendation_table(res)
        # Commit into top recommendation to simulate dynamic filling
        if res.recommendations:
            best_bay = res.recommendations[0].bay_id
            engine.commit_placement(batch, best_bay)


def main():
    parser = argparse.ArgumentParser(description="Problem 2: Scrap Metal Yard Placement Engine")
    parser.add_argument("--demo", action="store_true", help="Run automated multi-scenario benchmark demo")
    parser.add_argument("--interactive", action="store_true", help="Interactive terminal wizard")
    parser.add_argument("--batch", type=str, help="Path to JSON file with scrap batches")

    args = parser.parse_args()

    if args.demo:
        run_demo()
    elif args.interactive:
        run_interactive()
    elif args.batch:
        run_batch_file(args.batch)
    else:
        # Default behavior when called without args
        run_demo()


if __name__ == "__main__":
    main()
