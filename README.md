# Problem 2: Scrap Metal Warehouse & Yard Placement System

An intelligent, multi-objective scrap metal placement optimization and Discrete Event Simulation (DES) system tailored for electric arc & induction furnace steel mills.

This system solves **Problem 2** and bridges **Problem 3** from `problem.txt`:
> *"Inventory management: A new metal comes, estimate grade, volume weight, type of metal, location, where it is going in the yard. Furnaces management (4 furnaces) => take the scrap metal and melt, each day furnace is used 5-8 times."*

---

## 🏗️ Architecture & Decision Pipeline

The system uses a clean two-stage decision pipeline and a discrete-event execution engine:

```
                  INCOMING SCRAP SHIPMENT
                            ↓
┌────────────────────────────────────────────────────────┐
│               STAGE 1: HARD CONSTRAINTS                │
├────────────────────────────────────────────────────────┤
│  1. Compatible?        (Metal category & contamination) │
│  2. Capacity?          (Weight, volume, & stack depth) │
│  3. Storage Required?  (Covered shed vs Open yard)     │
│  4. Accessible?        (Aisle clearance & equipment)   │
└────────────────────────────────────────────────────────┘
                            ↓
                        VALID BAYS
                            ↓
┌────────────────────────────────────────────────────────┐
│            STAGE 2: MULTI-FACTOR SCORING               │
├────────────────────────────────────────────────────────┤
│  • Grade Consolidation (Fill-First) (w = 0.25) ⭐      │
│  • Furnace Demand / Proximity       (w = 0.25)         │
│  • Retrieval Accessibility          (w = 0.20) ⭐      │
│  • Space Utilization (with bonus)   (w = 0.15)         │
│  • FIFO & Aging Priority Protection (w = 0.15) ⭐      │
└────────────────────────────────────────────────────────┘
                            ↓
                OPTIMAL STORAGE BAY & SLOT
            + FULL TRANSPARENT EXPLANATION
```

---

## 🌟 Core Features

### 1. Bay Fill-First Strategy
- Prioritizes consolidating matching metal grades into currently active bays before opening new ones.
- Bays over 60% full receive top priority (100 pts) to finish packing them completely.
- Projected utilization over 80% receives a +15 point consolidation bonus.

### 2. Filled Bay Consumption Priority (Furnace Pull System)
- When a furnace demands scrap, `bay_selector.py` selects from **fully packed bays first** to completely empty them out before drawing from partially-filled bays.
- Uses FIFO age as a tie-breaker and selects front-most slots to minimize crane shifting.

### 3. Manual Override Mode
- Toggle switch in the UI header enables operators to bypass algorithmic recommendations and directly click any eligible bay on the yard grid.
- Hard safety constraints remain active to prevent contamination and overloading.

### 4. Discrete Event Simulation (DES) Engine
- Full event-driven simulation under `problem2/simulation/`:
  - `TRUCK_ARRIVAL` → `METAL_DETECTED` → `PLACEMENT_DECISION` → `CRANE_DISPATCH_PLACE` → `SCRAP_PLACED`
  - `FURNACE_DEMAND` → `CRANE_DISPATCH_FURNACE` → `FURNACE_LOADED`
  - Dual overhead crane physics (travel time, pickup 90s, deposit 60s).
  - Virtual simulation clock, queue tracking, and real-time execution timeline.

---

## 🚀 How to Run

### 1. Interactive Web Dashboard (Recommended)
Run the one-click demo server from the project root:
```bash
python3 problem2/run_demo.py
```
Open **`http://localhost:8000`** in your browser.
- **On the same Wi-Fi/LAN**: Use the shareable IP address printed in the terminal (e.g. `http://192.168.x.x:8000`).

#### Signing In
The dashboard requires an account. On first launch no accounts exist, so open **`http://localhost:8000`** on the server machine and create the administrator account. For safety, first-run setup is refused from other LAN machines. The admin then adds everyone else under **user menu → Manage users**.

| Role | Can do |
|------|--------|
| **Viewer** | See the yard, recommendations, and simulation status (read-only) |
| **Operator** | Everything a viewer can, plus commit/manual placements, furnace demand, and running the DES simulation |
| **Admin** | Everything an operator can, plus Clear Inventory, Load Benchmark, and user management |

Sessions last one 12-hour shift. Restarting the server signs everyone out. For scripts, `POST /api/auth/login` returns a `token` to send as `Authorization: Bearer <token>`.

Accounts live in `problem2/data/users.json` (scrypt-hashed passwords). If the admin password is lost, reset it from the server's terminal, then restart the server:
```bash
python3 problem2/manage_users.py list
python3 problem2/manage_users.py reset-password <username>
python3 problem2/manage_users.py create <username> --role operator
```

#### Using the Dashboard:
1. **Inbound Presets & Evaluation**: Click any preset on the left (e.g. *HMS-1 Standard*, *Stainless 304*, *Copper Berry*), inspect the 5-factor breakdown, and click **Commit Scrap Placement**.
2. **Manual Mode**: Turn on the **Manual Mode** toggle in the top header. Click any bay card directly on the yard grid to manually allocate scrap.
3. **Discrete Event Simulation (DES)**: Scroll down to the **Discrete Event Simulation** panel. Click **Start Simulation**, then click **Step Event** or **Auto-Play** to watch the virtual clock advance, dual cranes dispatch, and scrap move from trucks to bays and from bays to furnaces!
4. **Clear Yard**: Click **Clear Inventory** in the header to start fresh with completely empty bays.
5. **Gate Audit (Problem 1)**: Upload a truck photo (or pick a synthetic sample), fill in the manifest, and click **Run gate audit**. You get the detected grade, flags (copper contamination, rust, weight, density, radiation), and a decision. **Send to placement** loads the corrected batch into the placement form.
6. **Heat Schedule (Problem 3)**: Set heats per day for each furnace and click **Generate plan**. The timeline shows every heat; click one to see its recipe, chemistry against the spec, and the timed crane lifts (which bay, slot and batch goes to the furnace, and when). **Run in simulation** executes the plan in the simulation with animated cranes.

---

### 2. Command Line Interface (CLI)
- **Run automated benchmark test scenarios:**
  ```bash
  python3 problem2/place_scrap.py --demo
  ```
- **Interactive Terminal Wizard:**
  ```bash
  python3 problem2/place_scrap.py --interactive
  ```
- **Evaluate a batch JSON file:**
  ```bash
  python3 problem2/place_scrap.py --batch problem2/data/sample_batches.json
  ```

---

### 3. Automated Test Suite (Pytest)
Run all 103 tests across placement, fill-first/draining, recipes & scheduling, gate audit, DES simulation, REST API, and authentication:
```bash
python3 -m pytest problem2/tests/ -v
```

---

### 4. Clear Yard State via Terminal
To quickly wipe all yard inventory back to 100% empty:
```bash
./clear_yard.sh
```
If the dashboard server is running, it's only updated live when you pass an admin token (otherwise, restart it or use **Clear Inventory** in the UI):
```bash
YARD_TOKEN=<admin token from /api/auth/login> ./clear_yard.sh
```

---

## 🔥 Problem 3: Heat Scheduling & Chemistry

- **Recipe optimizer** (`core/recipe.py`): for each heat, finds the cheapest scrap blend (cost per tonne of liquid metal) whose chemistry stays within the furnace's steel spec. It accounts for metallic yield, element recovery (Cu/Ni/Sn can only be diluted, never refined out) and each grade's maximum share of the charge. When the yard is short, it reports the in-spec blend that needs the least outside scrap, and how much to source.
- **Day scheduler** (`core/scheduler.py`): spreads 5–8 heats per furnace across the day, staggered between furnaces. Each heat's recipe is turned into 15 t crane lifts, emptying the fullest bay first, and the lifts are shared between both cranes. The plan also times charge → melt → refine → tap for each heat.
- **Simulation**: heats re-plan against live stock, charge lift by lift, and log the achieved chemistry at tap. Heats short of scrap wait and retry, and are cancelled after 2 hours.

> ⚠️ All chemistry, steel specs, heat sizes, prices and cycle times in `core/furnace_specs.py` are **placeholder textbook values**. Replace them with your plant's data before using plans operationally.

## 📷 Problem 1: Gate Image Audit

- `vision/`: a rules-based colour/texture classifier (Pillow + numpy) plus manifest checks: category mismatch, copper in steel loads, heavy rust, oily turnings, weighbridge discrepancy, bulk-density anomaly, and radiation (portal-monitor reading only). Every audit is saved to `data/audit_log.jsonl`.
- ⚠️ **It is not a trained model.** It has only been validated on synthetic images, so treat its grade as a suggestion. To add a trained model, register it with `vision.classifier.set_classifier()`. Photos can't reveal sealed containers, radioactivity or alloy content; those still need inspection, a portal monitor, or XRF.

## 📹 CCTV Feeds

The dashboard's **CCTV Footage** panel shows 4 camera slots (gate, Zone A, Zone B/D, melt shop). Browsers can't play the RTSP video that CCTV cameras send, so the server (`vision/cctv.py`) runs one `ffmpeg` per camera, converts the stream to JPEG frames and serves them to the dashboard. ffmpeg starts when someone views a feed and stops 30 s after nobody is watching. A dropped camera shows **NO SIGNAL** and reconnects by itself.

- **Server needs ffmpeg**: `sudo apt install ffmpeg` (Linux) or `winget install ffmpeg` (Windows).
- **Set a camera**: sign in as **admin** → CCTV panel → **Set URL** on a tile. URLs are saved in `data/cameras.json` (owner-only, git-ignored, because they can contain camera passwords). Passwords are masked in the API and UI.
- Accepted URLs: `rtsp://`, `rtsps://`, `http://`, `https://`. Examples:
  - Hikvision: `rtsp://admin:PASSWORD@192.168.1.64:554/Streams/101`
  - Dahua / CP Plus: `rtsp://admin:PASSWORD@192.168.1.108:554/cam/realmonitor?channel=1&subtype=0`
  - Phone with the *IP Webcam* app (Android): `http://<phone-ip>:8080/video`

### Demo: use a second laptop as a CCTV camera

Laptop B pretends to be an IP camera: its webcam is published as an RTSP stream, exactly like a real CCTV camera. Both laptops must be on the same Wi-Fi (college/office Wi-Fi often blocks device-to-device traffic; a phone hotspot is a safe fallback).

**On laptop B (the camera):**
1. Download **MediaMTX** for your OS from <https://github.com/bluenviron/mediamtx/releases>, unzip it and run `./mediamtx` (Windows: `mediamtx.exe`). It is an RTSP server listening on port **8554**.
2. Install ffmpeg, then publish the webcam to it:
   - Linux:
     ```bash
     ffmpeg -f v4l2 -i /dev/video0 -c:v libx264 -preset ultrafast -tune zerolatency -f rtsp rtsp://localhost:8554/cam
     ```
   - Windows (list cameras with `ffmpeg -list_devices true -f dshow -i dummy`):
     ```bash
     ffmpeg -f dshow -i video="Integrated Camera" -c:v libx264 -preset ultrafast -tune zerolatency -f rtsp rtsp://localhost:8554/cam
     ```
3. Find laptop B's IP (`ip -4 addr` on Linux, `ipconfig` on Windows) and allow port 8554 in its firewall (Linux: `sudo ufw allow 8554/tcp`; Windows asks on first run of MediaMTX, click *Allow*).
4. Optional check: open `rtsp://<laptopB-ip>:8554/cam` in VLC (*Media → Open Network Stream*) on any machine.

**On the server laptop:**
1. `python3 problem2/run_demo.py`
2. Sign in as admin → CCTV panel → **Set URL** on `CAM-01` → `rtsp://<laptopB-ip>:8554/cam`.
3. The tile turns **LIVE** within a few seconds. Click the video for full screen. Anyone else signed in to the dashboard sees the same feed.

To switch to a real camera later, only the URL changes; the code path is the same.

**No webcam or second laptop?** Laptop B can stream a test pattern instead of the webcam:

```bash
ffmpeg -re -f lavfi -i testsrc2=size=1280x720:rate=15 -c:v libx264 -preset ultrafast -tune zerolatency -f rtsp rtsp://localhost:8554/cam
```

API: `GET /api/cctv/cameras` (viewer), `GET /api/cctv/{id}/stream` (MJPEG, viewer), `GET /api/cctv/{id}/snapshot` (JPEG, viewer), `PUT /api/cctv/cameras/{id}` `{"url": "..."}` (admin).

## 📍 GPS Crane Tracking

Each crane can follow its **simulated** lifts (normal mode) or a **live GPS** position. The **GPS Mode** switch at the top of the dashboard (next to Manual Mode) moves all cranes between the two; it shows half-on when only some cranes use GPS. Under the yard map, **Crane position** has a *Simulated / GPS* switch per crane (operator) and a status: `GPS LIVE ±4 m`, `WAITING FOR FIX`, `NOT CALIBRATED` or `SIGNAL LOST` (no fix for 15 s; the crane dims at its last spot). In GPS mode the map shows the crane's accuracy ring and its recent trail, and the simulation status reports that crane's GPS position.

- **Device:** the free **Traccar Client** app (Android/iOS) or any tracker using the OsmAnd protocol. It sends plain HTTP, so no HTTPS setup is needed.
- **Setup (admin → GPS setup):** shows the device URL `http://<server-ip>:8000/api/gps/ingest/<token>`. In the app, set *Device identifier* to `CRANE-1` or `CRANE-2`, *Frequency* to 1–2 s, *Location accuracy* to high, and paste the URL. The token is the device's password; **New device URL** replaces it.
- **Calibration:** stand where the crane should appear and click **CRANE-1 is at the yard centre**: that spot becomes (50 m, 50 m). *Yard x-axis bearing* sets the yard's orientation (90 = east, north up on the map). *Scale* > 1 lets a small demo area cover the 100 m yard (scale 5: walking 20 m crosses the yard).
- Settings and the token are saved in `data/gps.json` (owner-only, git-ignored). Positions are kept in memory only.
- GPS needs open sky (phones: about 3–5 m). Under a melt-shop roof, real overhead cranes use laser distance meters or rail encoders, which can post to the same URL.

### Demo: track a crane with a phone

1. Start the server and sign in as admin. Open **GPS setup** and copy the device URL.
2. On the phone (same Wi-Fi or hotspot), install Traccar Client, enter the URL and `CRANE-1` as the device identifier, and start the service.
3. Turn on **GPS Mode** at the top (or switch only **CRANE-1** to **GPS** under the map). It shows `NOT CALIBRATED` once fixes arrive. Click **CRANE-1 is at the yard centre** in GPS setup.
4. Walk with the phone (outdoors). CRANE-1's bridge and trolley follow you on the map, with the accuracy ring and trail. Set scale to 3–5 so a short walk crosses the yard.

**No phone?** Send a fake track (a 40 m × 30 m rectangle, like bridge then trolley travel):

```bash
python3 problem2/tools/gps_simulator.py http://localhost:8000/api/gps/ingest/<token> --crane CRANE-1 --speed 6
```

API: `GET|POST /api/gps/ingest/{token}` (device, OsmAnd query parameters), `GET /api/gps/status` (viewer), `PUT /api/gps/cranes/{id}` `{"enabled": true}` (operator), `GET /api/gps/config`, `PUT /api/gps/calibration`, `POST /api/gps/calibrate`, `POST /api/gps/token` (admin).

---

## 📁 Folder Structure

```
problem2/
├── README.md                 # System overview and usage instructions
├── clear_yard.sh             # Script to clear yard state
├── requirements.txt          # Python dependencies (fastapi, uvicorn, pydantic, pytest)
├── run_demo.py               # One-click interactive web demo launcher
├── place_scrap.py            # CLI tool with --demo, --interactive, and --batch modes
│
├── core/
│   ├── models.py             # Data classes (ScrapBatch, Bay, Slot, Furnace, etc.)
│   ├── constraints.py        # The 4 Hard Constraints filters
│   ├── scorer.py             # 5-factor fill-first scoring engine
│   ├── bay_selector.py       # Furnace pull consumption priority logic
│   ├── engine.py             # ScrapPlacementEngine coordinator with persistence
│   └── presets.py            # Default yard state, 4 furnaces, and sample batches
│
├── simulation/
│   ├── config.py             # Crane speeds, cycle times, intervals
│   ├── events.py             # SimEvent and EventType definitions
│   ├── event_queue.py        # Priority queue (min-heap)
│   ├── clock.py              # Virtual simulation clock
│   ├── crane.py              # Dual overhead crane model & dispatcher
│   ├── des_engine.py         # Main DES orchestrator
│   └── furnace_pull.py       # Furnace demand scheduler
│
├── data/
│   ├── sample_batches.json   # Test shipments
│   └── yard_state.json       # Persistent yard state
│
├── web/
│   ├── app.py                # FastAPI REST API & simulation endpoints
│   └── static/
│       ├── index.html        # Modern enterprise SaaS dashboard
│       ├── styles.css        # Minimalist dark theme
│       └── app.js            # Live interactive UI & DES event stream
│
└── tests/
    ├── test_placement.py     # Hard constraints & scoring tests
    ├── test_bay_selector.py  # Bay consumption priority tests
    ├── test_des_engine.py    # DES simulation queue & timing tests
    └── test_api.py           # REST API & simulation lifecycle tests
```
