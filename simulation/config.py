"""Simulation timing constants and configuration.

All timing values in seconds unless otherwise noted.
These are realistic defaults that can be tuned to match real plant specs.
"""

# Crane operations
CRANE_TRAVEL_SPEED_MPS = 1.5       # meters per second
CRANE_PICKUP_TIME_S = 90           # seconds to grab/secure a load
CRANE_DEPOSIT_TIME_S = 60          # seconds to place/release a load
CRANE_LIFT_CAPACITY_TONS = 15.0    # tonnes per grab/magnet lift into a charging bucket

# Truck operations
TRUCK_UNLOAD_TIME_S = 300          # 5 min to unload scrap from truck

# Detection & classification
METAL_DETECTION_TIME_S = 120       # 2 min for grade identification

# Furnace operations
FURNACE_CHARGE_TIME_S = 600        # 10 min to charge furnace
FURNACE_TAP_INTERVAL_S = 5400      # 90 min between taps (5-8 taps/day)
HEAT_RETRY_INTERVAL_S = 900        # re-check stock every 15 min when a heat is short of scrap
HEAT_MAX_RETRIES = 8               # give up (cancel the heat) after 2 h of waiting
# After waiting HEAT_MAX_RETRIES for scrap, melt a smaller heat if the stock allows an in-spec one
# (induction furnaces can tap less than full size) rather than leave the furnace idle.
SHORT_HEAT_FRACTIONS = (0.9, 0.8, 0.7)
GATE_RETRY_INTERVAL_S = 900        # a truck with no free bay waits at the gate and retries every 15 min
GATE_MAX_WAIT_S = 12 * 3600        # ...and is turned away after 12 h (same rule as evaluation/placement_eval.py)

# Yard layout
NUM_CRANES = 2
INBOUND_GATE_POSITION = (0.0, 50.0)  # (x, y) in yard grid
