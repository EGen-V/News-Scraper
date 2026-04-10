#!/usr/bin/env bash
# ============================================================================
# Argus News Scraper v1.0 — One-Command Launcher
# ============================================================================
# Usage:
#   ./run.sh                  Full production run
#   ./run.sh --test-mode      Test mode (100 URLs per source)
#   ./run.sh --source X       Scrape only source X
#   ./run.sh --dry-run        Pre-flight checks only, don't scrape
#
# Requirements: Python 3.12+, Tor daemon (optional), internet connection
# ============================================================================

set -euo pipefail

# ── Colours (disabled if not a terminal) ─────────────────────────────────────
if [ -t 1 ]; then
    RED='\033[0;31m'
    GREEN='\033[0;32m'
    YELLOW='\033[1;33m'
    CYAN='\033[0;36m'
    BOLD='\033[1m'
    NC='\033[0m'
else
    RED='' GREEN='' YELLOW='' CYAN='' BOLD='' NC=''
fi

ok()   { echo -e "  ${GREEN}✓${NC} $1"; }
warn() { echo -e "  ${YELLOW}⚠${NC} $1"; }
fail() { echo -e "  ${RED}✗${NC} $1"; }
info() { echo -e "  ${CYAN}→${NC} $1"; }

# ── Parse arguments ──────────────────────────────────────────────────────────
DRY_RUN=false
PASS_ARGS=()
for arg in "$@"; do
    if [ "$arg" = "--dry-run" ]; then
        DRY_RUN=true
    else
        PASS_ARGS+=("$arg")
    fi
done

# ============================================================================
# 1. ENVIRONMENT CHECKS
# ============================================================================
echo ""
echo -e "${BOLD}═══════════════════════════════════════════════════════════════${NC}"
echo -e "${BOLD}  Argus News Scraper v1.0 — Pre-flight Checks${NC}"
echo -e "${BOLD}═══════════════════════════════════════════════════════════════${NC}"
echo ""

# ── Python ───────────────────────────────────────────────────────────────────
echo -e "${BOLD}[1/7] Python${NC}"
if ! command -v python3 &>/dev/null; then
    fail "Python 3 not found. Install Python 3.12+"
    exit 1
fi

PY_VER=$(python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
if python3 -c "import sys; exit(0 if sys.version_info >= (3, 12) else 1)" 2>/dev/null; then
    ok "Python ${PY_VER}"
else
    warn "Python ${PY_VER} (3.12+ recommended)"
fi

# ── Tor ──────────────────────────────────────────────────────────────────────
echo -e "${BOLD}[2/7] Tor daemon${NC}"
check_port() {
    python3 -c "
import socket, sys
try:
    s = socket.create_connection(('$1', $2), timeout=2)
    s.close()
except Exception:
    sys.exit(1)
" 2>/dev/null
}

TOR_OK=true
if ! pgrep -x tor &>/dev/null; then
    warn "Tor not running. Attempting to start..."
    if sudo systemctl start tor 2>/dev/null || sudo service tor start 2>/dev/null; then
        sleep 2
        ok "Tor started"
    else
        warn "Could not start Tor. IP rotation disabled."
        TOR_OK=false
    fi
fi

if $TOR_OK; then
    if check_port 127.0.0.1 9050; then
        ok "SOCKS5 port 9050"
    else
        warn "SOCKS5 port 9050 not responding. Tor may be bootstrapping."
        TOR_OK=false
    fi

    if check_port 127.0.0.1 9051; then
        ok "Control port 9051 (NEWNYM enabled)"
    else
        warn "Control port 9051 not reachable. Circuit rotation disabled."
    fi
fi

# ── Config files ─────────────────────────────────────────────────────────────
echo -e "${BOLD}[3/7] Configuration${NC}"

for envfile in .env .NEWSAPI .OPENROUTER; do
    if [ -f "$envfile" ]; then
        ok "$envfile"
    elif [ -f "${envfile}.example" ]; then
        cp "${envfile}.example" "$envfile"
        warn "Created $envfile from template — add your keys before scraping"
    else
        warn "$envfile not found (optional)"
    fi
done

# ── Virtual environment & deps ───────────────────────────────────────────────
echo -e "${BOLD}[4/7] Dependencies${NC}"

if [ ! -d venv ]; then
    info "Creating virtual environment..."
    python3 -m venv venv
fi

# Activate
# shellcheck disable=SC1091
source venv/bin/activate

# Upgrade pip + install deps (quiet)
pip install -q --upgrade pip 2>/dev/null
pip install -q -r requirements.txt 2>/dev/null
if [ $? -ne 0 ]; then
    fail "Dependency installation failed. Check requirements.txt."
    exit 1
fi
ok "All pip packages installed"

# Playwright chromium
if pip show playwright &>/dev/null; then
    if python3 -c "
from pathlib import Path
import playwright._impl._driver as d
browser_path = Path(d.compute_driver_executable()) / '..' / '..' / 'chromium-'
import glob
if not glob.glob(str(browser_path) + '*'):
    exit(1)
" 2>/dev/null; then
        ok "Playwright Chromium browser"
    else
        info "Installing Playwright Chromium..."
        playwright install chromium 2>/dev/null
        ok "Playwright Chromium installed"
    fi
fi

# ── v3.0 component checks ───────────────────────────────────────────────────
echo -e "${BOLD}[5/7] v3.0 Components${NC}"

# OpenRouter keys
OR_KEYS=$(python3 -c "
count = 0
try:
    with open('.OPENROUTER') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key = line.split('=', 1)[1].strip()
                if key and key != 'your_openrouter_key_here':
                    count += 1
except FileNotFoundError:
    pass
print(count)
" 2>/dev/null)

if [ "${OR_KEYS:-0}" -gt 0 ]; then
    ok "OpenRouter API: ${OR_KEYS} keys loaded"
else
    warn "No valid OpenRouter keys found. AI extraction disabled."
fi

# SmartRouter learned data
if [ -f "data/router_stats.json" ]; then
    DOMAINS=$(python3 -c "import json; d=json.load(open('data/router_stats.json')); print(len(d))" 2>/dev/null || echo "0")
    ok "SmartRouter: learned data for ${DOMAINS} domains"
else
    info "SmartRouter: will learn from scratch (no prior data)"
fi

# SemanticDedup index
if [ -f "data/dedup_index.pkl" ]; then
    ok "SemanticDedup: persisted index found"
else
    info "SemanticDedup: clean start (no prior index)"
fi

# ── Directory structure ──────────────────────────────────────────────────────
echo -e "${BOLD}[6/7] Directories${NC}"
for dir in output logs data; do
    mkdir -p "$dir"
done
ok "output/ logs/ data/"

# ── Quick syntax & test check ────────────────────────────────────────────────
echo -e "${BOLD}[7/7] Syntax & Tests${NC}"

SYNTAX_OK=true
for pyfile in scraper.py config.py models.py; do
    if python3 -m py_compile "$pyfile" 2>/dev/null; then
        ok "$pyfile syntax"
    else
        fail "$pyfile has syntax errors!"
        SYNTAX_OK=false
    fi
done

if ! $SYNTAX_OK; then
    fail "Fix syntax errors before running."
    exit 1
fi

# ── Database stats (if exists) ───────────────────────────────────────────────
if [ -f "data/progress.db" ]; then
    echo ""
    echo -e "${BOLD}Database Status${NC}"
    python3 -c "
import sqlite3
conn = sqlite3.connect('data/progress.db')
c = conn.cursor()
c.execute('SELECT COUNT(*) FROM scrape_progress WHERE status=\"pending\"')
pending = c.fetchone()[0]
c.execute('SELECT COUNT(*) FROM scrape_progress WHERE status=\"done\"')
done = c.fetchone()[0]
c.execute('SELECT COUNT(*) FROM scrape_progress WHERE status=\"failed\"')
failed = c.fetchone()[0]
conn.close()
print(f'  Pending: {pending:,}  |  Done: {done:,}  |  Failed: {failed:,}')
" 2>/dev/null || true
fi

# ============================================================================
# PRE-FLIGHT SUMMARY
# ============================================================================
echo ""
echo -e "${BOLD}═══════════════════════════════════════════════════════════════${NC}"
if echo "${PASS_ARGS[@]}" 2>/dev/null | grep -q -- "--test-mode"; then
    echo -e "${BOLD}  Mode: ${CYAN}TEST${NC} ${BOLD}(100 URLs per source)${NC}"
else
    echo -e "${BOLD}  Mode: ${GREEN}FULL PRODUCTION${NC}"
fi
echo -e "${BOLD}  Tor:  $([ "$TOR_OK" = true ] && echo -e "${GREEN}Active${NC}" || echo -e "${YELLOW}Disabled${NC}")${BOLD}"
echo -e "${BOLD}  AI:   $([ "${OR_KEYS:-0}" -gt 0 ] && echo -e "${GREEN}${OR_KEYS} keys${NC}" || echo -e "${YELLOW}Disabled${NC}")${BOLD}"
echo -e "${BOLD}═══════════════════════════════════════════════════════════════${NC}"
echo ""

# ── Dry run exit ─────────────────────────────────────────────────────────────
if $DRY_RUN; then
    ok "Dry run complete. All checks passed."
    deactivate 2>/dev/null || true
    exit 0
fi

# ============================================================================
# LAUNCH SCRAPER
# ============================================================================
EXIT_CODE=0
python3 scraper.py "${PASS_ARGS[@]}" || EXIT_CODE=$?

deactivate 2>/dev/null || true

if [ $EXIT_CODE -ne 0 ]; then
    echo ""
    warn "Scraper exited with code ${EXIT_CODE} — check logs/scraper.log"
else
    echo -e "${BOLD}Generating XLSX exports...${NC}"
    python3 export_xlsx.py
    ok "XLSX exports generated in output/"
fi

exit $EXIT_CODE