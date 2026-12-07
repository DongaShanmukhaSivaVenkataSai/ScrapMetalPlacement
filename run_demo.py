#!/usr/bin/env python3
"""
One-click demo launcher for Problem 2: Scrap Metal Warehouse Placement System
Starts the FastAPI server and serves the interactive dashboard.
Supports local and same-network (LAN/Wi-Fi) sharing.
"""

import sys
import socket
import argparse
from pathlib import Path

# Ensure project root is in sys.path
root_dir = str(Path(__file__).resolve().parent.parent)
if root_dir not in sys.path:
    sys.path.insert(0, root_dir)

import uvicorn


def get_local_ip() -> str:
    """Finds the local network (LAN) IP address of this machine."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
    except Exception:
        ip = "127.0.0.1"
    finally:
        s.close()
    return ip


def main():
    parser = argparse.ArgumentParser(description="Run Scrap Placement Web Dashboard")
    parser.add_argument("--port", type=int, default=8000, help="Port to listen on (default: 8000)")
    parser.add_argument("--local-only", action="store_true", help="Bind only to 127.0.0.1 instead of 0.0.0.0")
    args = parser.parse_args()

    port = args.port
    host = "127.0.0.1" if args.local_only else "0.0.0.0"
    lan_ip = get_local_ip()

    print("\n" + "=" * 70)
    print("  SCRAP METAL YARD PLACEMENT OPTIMIZATION — WEB DASHBOARD")
    print("=" * 70)
    print("Server running and ready for connections:")
    print(f"  • On this computer : http://localhost:{port}")
    if host == "0.0.0.0" and lan_ip != "127.0.0.1":
        print(f"  • Same Wi-Fi/LAN   : http://{lan_ip}:{port}  <-- Share this with friends!")
    print("=" * 70)
    print("Press Ctrl+C to stop the server\n")

    uvicorn.run("problem2.web.app:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()
