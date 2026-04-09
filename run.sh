#!/usr/bin/env fish
# Middle East News Scraper - One-Command Launcher
# Usage: ./run.sh [--test-mode]

# ============================================================================
# Helper: check if a TCP port is open (pure Python, no nc needed)
# ============================================================================
function check_port
    python3 -c "
import socket, sys
host, port = '$argv[1]', int('$argv[2]')
try:
    s = socket.create_connection((host, port), timeout=2)
    s.close()
    sys.exit(0)
except Exception:
    sys.exit(1)
"
end

# ============================================================================
# Environment Checks
# ============================================================================

echo "=== Middle East News Scraper Launcher ==="
echo ""

# Check Python is available
if not command -q python3
    echo "ERROR: Python 3 not found. Please install Python 3.12+"
    exit 1
end

# Check Python version >= 3.12
if not python3 -c "import sys; exit(0 if sys.version_info >= (3, 12) else 1)"
    set py_ver (python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
    echo "WARNING: Python 3.12+ recommended. You have $py_ver"
else
    set py_ver (python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
    echo "Python version: $py_ver — OK"
end

# ============================================================================
# Tor Checks
# ============================================================================

echo ""
echo "Checking Tor daemon..."

if not pgrep -x tor > /dev/null 2>&1
    echo "WARNING: Tor daemon not running. Attempting to start..."
    if not sudo systemctl start tor 2>/dev/null
        if not sudo service tor start 2>/dev/null
            echo "ERROR: Could not start Tor automatically."
            echo "       Please run: sudo systemctl start tor"
            exit 1
        end
    end
    # Give Tor a moment to bind its ports
    sleep 2
end

# Verify Tor SOCKS port (9050) — required
if check_port 127.0.0.1 9050
    echo "Tor SOCKS port 9050: OK"
else
    echo "ERROR: Tor SOCKS port (9050) not responding."
    echo "       Tor may still be bootstrapping — wait 10s and retry."
    echo "       Check status: sudo systemctl status tor"
    exit 1
end

# Verify Tor control port (9051) — optional, enables circuit rotation
if check_port 127.0.0.1 9051
    echo "Tor control port 9051: OK"
else
    echo "WARNING: Tor control port (9051) not reachable."
    echo "         Circuit rotation (NEWNYM) will be disabled."
    echo "         To enable: add 'ControlPort 9051' to /etc/tor/torrc and restart Tor."
end

# ============================================================================
# Configuration Files
# ============================================================================

echo ""
echo "Checking configuration files..."

if not test -f .env
    if test -f .env.example
        cp .env.example .env
        echo "Created .env from template — please add your API keys before scraping."
    else
        echo "ERROR: .env and .env.example both missing. Cannot continue."
        exit 1
    end
else
    echo ".env: OK"
end

if not test -f .NEWSAPI
    if test -f .NEWSAPI.example
        cp .NEWSAPI.example .NEWSAPI
        echo "Created .NEWSAPI from template — please add your NewsAPI keys."
    else
        echo "WARNING: .NEWSAPI not found. NewsAPI gap-filling will be skipped."
    end
else
    echo ".NEWSAPI: OK"
end

# ============================================================================
# Virtual Environment & Dependencies
# ============================================================================

echo ""
echo "Checking dependencies..."

if not test -d venv
    echo "Creating virtual environment..."
    python3 -m venv venv
    if test $status -ne 0
        echo "ERROR: Failed to create virtual environment."
        exit 1
    end
end

# Activate (fish-specific activate script)
source venv/bin/activate.fish

# Upgrade pip silently
pip install -q --upgrade pip

# Install requirements
echo "Installing/verifying dependencies from requirements.txt..."
pip install -q -r requirements.txt
if test $status -ne 0
    echo "ERROR: Dependency installation failed. Check requirements.txt."
    exit 1
end
echo "Dependencies: OK"

# Playwright browser — only install if playwright is in requirements
if pip show playwright > /dev/null 2>&1
    # Check if chromium binary is already present
    if not python3 -c "from playwright.sync_api import sync_playwright; p = sync_playwright().start(); p.stop()" 2>/dev/null
        echo "Installing Playwright Chromium browser..."
        playwright install chromium
    else
        echo "Playwright Chromium: OK"
    end
end

# ============================================================================
# Pre-flight Summary
# ============================================================================

echo ""
echo "============================================"
echo " Pre-flight checks complete. Starting run."
if contains -- --test-mode $argv
    echo " Mode: TEST (100 URLs per source)"
else
    echo " Mode: FULL"
end
echo "============================================"
echo ""

# ============================================================================
# Launch Scraper
# ============================================================================

python3 scraper.py $argv
set exit_code $status

deactivate

if test $exit_code -ne 0
    echo ""
    echo "Scraper exited with code $exit_code — check logs/scraper.log for details."
end

exit $exit_code