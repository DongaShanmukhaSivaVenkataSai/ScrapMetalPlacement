#!/bin/bash
# ==============================================================================
# Script to clear all scrap batches and reset all bays to 100% empty
# ==============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Resolve directories
if [ -d "$SCRIPT_DIR/problem2" ]; then
    ROOT_DIR="$SCRIPT_DIR"
    DATA_FILE="$ROOT_DIR/problem2/data/yard_state.json"
else
    ROOT_DIR="$(dirname "$SCRIPT_DIR")"
    DATA_FILE="$SCRIPT_DIR/data/yard_state.json"
fi

echo "🧹 Clearing scrap metal yard inventory..."

# 1. If web server is currently running, notify it live via API.
#    The API requires an admin session: export YARD_TOKEN=<token from /api/auth/login>
SERVER_CLEARED=0
SERVER_RUNNING=0
if command -v curl >/dev/null 2>&1; then
    AUTH_ARGS=()
    if [ -n "$YARD_TOKEN" ]; then
        AUTH_ARGS=(-H "Authorization: Bearer $YARD_TOKEN")
    fi
    RESPONSE=$(curl -s -X POST "${AUTH_ARGS[@]}" http://127.0.0.1:8000/api/clear 2>/dev/null)
    if [ -n "$RESPONSE" ]; then
        SERVER_RUNNING=1
    fi
    if echo "$RESPONSE" | grep -q '"success":true'; then
        SERVER_CLEARED=1
    fi
fi

# 2. Reset the persistent state file so next startup starts completely empty
python3 -c "
import sys
from pathlib import Path
root = Path('$ROOT_DIR')
sys.path.insert(0, str(root))
from problem2.core.engine import ScrapPlacementEngine
engine = ScrapPlacementEngine(prepopulate=False, state_file=Path('$DATA_FILE'))
engine.clear_yard()
" 2>/dev/null

if [ $? -eq 0 ]; then
    echo "✓ Persistent yard state file reset: all bays and slots are 100% empty."
else
    # Fallback: remove the file if python script had issue
    rm -f "$DATA_FILE"
    echo "✓ Persistent data file removed."
fi

if [ $SERVER_CLEARED -eq 1 ]; then
    echo "✓ Active running server (http://127.0.0.1:8000) updated live."
elif [ $SERVER_RUNNING -eq 1 ]; then
    echo "⚠ A server is running on :8000 but was NOT updated (admin sign-in required)."
    echo "  Use 'Clear Inventory' in the dashboard as an admin, restart the server, or re-run with"
    echo "  YARD_TOKEN set to an admin token from POST /api/auth/login."
fi

echo "✨ Yard cleared successfully! All bays and slots are fresh & empty."
