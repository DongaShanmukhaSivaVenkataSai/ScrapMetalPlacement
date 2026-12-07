"""Send a fake GPS track for a crane, in the same OsmAnd format as the Traccar Client app.

Use it to test GPS crane tracking without walking around with a phone:

    python3 problem2/tools/gps_simulator.py http://localhost:8000/api/gps/ingest/<token> --crane CRANE-1

The device URL (with its token) is shown to an admin in the dashboard's GPS setup dialog.
The track starts at --lat/--lon and moves along the yard's runway like an overhead crane: a leg
along x (bridge travel), a leg along y (trolley travel), and back, at --speed m/s.
"""

import argparse
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

EARTH_RADIUS_M = 6_371_008.8
KNOTS_PER_MPS = 1 / 0.514444


def offset(lat, lon, east_m, north_m):
    dlat = math.degrees(north_m / EARTH_RADIUS_M)
    dlon = math.degrees(east_m / (EARTH_RADIUS_M * math.cos(math.radians(lat))))
    return lat + dlat, lon + dlon


def rectangle(width_m, height_m):
    """Corners of the route in metres (east, south) from the start point."""
    return [(0, 0), (width_m, 0), (width_m, height_m), (0, height_m), (0, 0)]


def send(url, crane, lat, lon, speed_mps, accuracy_m):
    query = urllib.parse.urlencode({
        "id": crane, "lat": f"{lat:.7f}", "lon": f"{lon:.7f}", "timestamp": int(time.time()),
        "speed": f"{speed_mps * KNOTS_PER_MPS:.2f}", "accuracy": f"{accuracy_m:.1f}",
    })
    with urllib.request.urlopen(f"{url}?{query}", timeout=5) as res:
        return res.status


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url", help="device URL from the GPS setup dialog: http://<server>:8000/api/gps/ingest/<token>")
    ap.add_argument("--crane", default="CRANE-1")
    ap.add_argument("--lat", type=float, default=19.8410, help="start latitude (default: a point in Jalna)")
    ap.add_argument("--lon", type=float, default=75.8860, help="start longitude")
    ap.add_argument("--width", type=float, default=40.0, help="metres of bridge travel (east)")
    ap.add_argument("--height", type=float, default=30.0, help="metres of trolley travel (south)")
    ap.add_argument("--speed", type=float, default=3.0, help="m/s (real cranes: ~1.5)")
    ap.add_argument("--interval", type=float, default=1.0, help="seconds between fixes")
    ap.add_argument("--accuracy", type=float, default=4.0, help="reported accuracy, metres")
    ap.add_argument("--loops", type=int, default=0, help="0 = run until Ctrl+C")
    args = ap.parse_args()

    corners = rectangle(args.width, args.height)
    step = args.speed * args.interval
    loop = 0
    print(f"Sending {args.crane} fixes to {args.url.rsplit('/', 1)[0]}/<token> (Ctrl+C to stop)")
    try:
        while args.loops == 0 or loop < args.loops:
            for (e0, s0), (e1, s1) in zip(corners, corners[1:]):
                leg = math.hypot(e1 - e0, s1 - s0)
                for i in range(max(1, int(leg / step))):
                    f = i * step / leg
                    lat, lon = offset(args.lat, args.lon, e0 + (e1 - e0) * f, -(s0 + (s1 - s0) * f))
                    try:
                        send(args.url, args.crane, lat, lon, args.speed, args.accuracy)
                    except urllib.error.HTTPError as err:
                        sys.exit(f"Server refused the fix: HTTP {err.code} {err.read().decode(errors='replace')}")
                    except urllib.error.URLError as err:
                        print(f"  server not reachable ({err.reason}); retrying")
                    time.sleep(args.interval)
            loop += 1
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
