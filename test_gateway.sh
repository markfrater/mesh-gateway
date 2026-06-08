#!/bin/bash

echo "Testing Gateway Setup..."
echo ""

# Test 1: Virtual environment
echo "1. Checking virtual environment..."
if [ -d "$HOME/meshtastic-env" ]; then
    echo "   ✓ Virtual environment exists"
else
    echo "   ✗ Virtual environment missing"
fi

# Test 2: Activate and check Python
source "$HOME/meshtastic-env/bin/activate"
echo "   ✓ Virtual environment activated"
echo "   Python: $(which python)"

# Test 3: Check dependencies
echo ""
echo "2. Checking Python dependencies..."

check_module() {
    if python -c "import $1" 2>/dev/null; then
        echo "   ✓ $1"
    else
        echo "   ✗ $1 (missing)"
        return 1
    fi
}

check_module "flask"
check_module "flask_socketio"
check_module "twilio"
check_module "meshtastic"
check_module "pubsub"

# Test 4: Check ngrok
echo ""
echo "3. Checking ngrok..."
if command -v ngrok &> /dev/null; then
    echo "   ✓ ngrok installed"
    echo "   Path: $(which ngrok)"
else
    echo "   ✗ ngrok not found"
fi

# Test 5: Check gateway.py
echo ""
echo "4. Checking gateway.py..."
if [ -f "$HOME/gateway.py" ]; then
    echo "   ✓ gateway.py exists"
    
    # Check for syntax errors
    if python -m py_compile "$HOME/gateway.py" 2>/dev/null; then
        echo "   ✓ No syntax errors"
    else
        echo "   ✗ Syntax errors found"
    fi
else
    echo "   ✗ gateway.py not found"
fi

# Test 6: Check Meshtastic device
echo ""
echo "5. Checking Meshtastic device..."
if [ -e "/dev/ttyUSB0" ]; then
    echo "   ✓ /dev/ttyUSB0 exists"
    ls -l /dev/ttyUSB0
elif [ -e "/dev/ttyACM0" ]; then
    echo "   ✓ /dev/ttyACM0 exists"
    ls -l /dev/ttyACM0
else
    echo "   ✗ No USB serial device found"
fi

echo ""
echo "Test complete!"


