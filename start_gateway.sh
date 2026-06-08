#!/bin/bash

# Trap Network Gateway Startup Script (Enhanced)
# Features:
# - Error checking
# - ngrok URL display
# - Log file
# - Auto-restart on crash

set -e  # Exit on error

# Configuration
VENV_DIR="$HOME/meshtastic-env"
GATEWAY_SCRIPT="$HOME/gateway.py"
LOG_FILE="$HOME/gateway.log"
NGROK_LOG="$HOME/ngrok.log"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

log() {
    echo -e "${GREEN}[$(date +'%Y-%m-%d %H:%M:%S')]${NC} $1"
}

error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

warn() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

# Banner
echo "=================================================="
echo "   Trap Network Gateway Startup"
echo "=================================================="
echo ""

# Check virtual environment
if [ ! -d "$VENV_DIR" ]; then
    error "Virtual environment not found at $VENV_DIR"
    echo "Creating virtual environment..."
    python3 -m venv "$VENV_DIR"
fi

# Activate virtual environment
log "Activating virtual environment..."
source "$VENV_DIR/bin/activate"

# Check dependencies
log "Checking dependencies..."
MISSING_DEPS=""

python -c "import flask" 2>/dev/null || MISSING_DEPS="$MISSING_DEPS flask"
python -c "import flask_socketio" 2>/dev/null || MISSING_DEPS="$MISSING_DEPS flask-socketio"
python -c "import twilio" 2>/dev/null || MISSING_DEPS="$MISSING_DEPS twilio"
python -c "import meshtastic" 2>/dev/null || MISSING_DEPS="$MISSING_DEPS meshtastic"
python -c "from pubsub import pub" 2>/dev/null || MISSING_DEPS="$MISSING_DEPS pypubsub"

if [ ! -z "$MISSING_DEPS" ]; then
    warn "Installing missing dependencies:$MISSING_DEPS"
    pip install $MISSING_DEPS python-socketio
fi

# Check if gateway.py exists
if [ ! -f "$GATEWAY_SCRIPT" ]; then
    error "Gateway script not found: $GATEWAY_SCRIPT"
    exit 1
fi

# Check if ngrok is installed
if ! command -v ngrok &> /dev/null; then
    error "ngrok not found!"
    echo ""
    echo "Install ngrok:"
    echo "  cd ~"
    echo "  wget https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-linux-arm.tgz"
    echo "  tar xvzf ngrok-v3-stable-linux-arm.tgz"
    echo "  sudo mv ngrok /usr/local/bin/"
    echo "  ngrok config add-authtoken YOUR_TOKEN"
    exit 1
fi

# Kill any existing ngrok processes
pkill ngrok 2>/dev/null || true
sleep 1

# Start ngrok in background
log "Starting ngrok tunnel on port 5000..."
ngrok http 5000 > "$NGROK_LOG" 2>&1 &
NGROK_PID=$!
log "ngrok started (PID: $NGROK_PID)"

# Wait for ngrok to initialize
sleep 3

# Get ngrok URL with retry
log "Fetching ngrok URL..."
for i in {1..5}; do
    NGROK_URL=$(curl -s http://localhost:4040/api/tunnels 2>/dev/null | grep -o '"public_url":"https://[^"]*' | grep -o 'https://[^"]*' | head -1)
    
    if [ ! -z "$NGROK_URL" ]; then
        break
    fi
    
    warn "Attempt $i/5: Waiting for ngrok..."
    sleep 2
done

echo ""
echo "=================================================="
if [ -z "$NGROK_URL" ]; then
    warn "Could not retrieve ngrok URL automatically"
    echo "Check manually at: http://localhost:4040"
else
    log "ngrok URL: $NGROK_URL"
    echo ""
    echo "Configure in Twilio WhatsApp Sandbox:"
    echo "  ${NGROK_URL}/webhook"
    echo ""
    echo "Test webhook:"
    echo "  curl ${NGROK_URL}/webhook"
fi
echo "=================================================="
echo ""

# Function to cleanup on exit
cleanup() {
    echo ""
    log "Shutting down..."
    kill $NGROK_PID 2>/dev/null || true
    log "Gateway stopped"
    exit 0
}

trap cleanup SIGINT SIGTERM

# Start gateway with logging
log "Starting gateway (logs: $LOG_FILE)..."
echo ""

# Run with auto-restart
while true; do
    python "$GATEWAY_SCRIPT" 2>&1 | tee -a "$LOG_FILE"
    
    EXIT_CODE=$?
    
    if [ $EXIT_CODE -eq 0 ]; then
        log "Gateway exited normally"
        break
    else
        error "Gateway crashed with exit code $EXIT_CODE"
        warn "Restarting in 5 seconds..."
        sleep 5
    fi
done

cleanup
