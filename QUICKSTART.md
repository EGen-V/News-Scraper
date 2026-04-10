# 👁️ Argus v1.0: Quick Start Guide

> [!NOTE]
> This guide provides detailed technical instructions. For a high-level overview, feature list, and mythology context, visit the main [README.md](README.md).

## Prerequisites

- Python 3.12+
- Tor daemon (optional, for IP rotation)
- Internet connection

## Installation

### 1. Install Dependencies

```bash
# Create virtual environment (recommended)
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install all dependencies
pip install -r requirements.txt
```

### 2. Configure Environment

```bash
# Copy environment templates
cp .env.example .env
cp .NEWSAPI.example .NEWSAPI

# Edit with your API keys (optional for basic scraping)
nano .env
nano .NEWSAPI
```

**Required in `.env`**:
- `TOR_CONTROL_PASSWORD` - Only if using Tor

**Required in `.NEWSAPI`**:
- `NEWSAPI_KEY_1` - For NewsAPI gap-filling
- `RAPIDAPI_KEY` - For Reuters RapidAPI

### 3. Verify v1.0 Installation

```bash
# Run full test suite
python3 test_scraper.py
```

Expected output:
```
Total: 10/10 tests passed
```

*Note: Includes tests for FingerprintVault, SmartRouter, SemanticDedup, and Pydantic Validation.*

## Running the Scraper

### Test Mode (100 URLs per source)

```bash
# Using run script (recommended)
./run.sh --test-mode

# Or directly
python3 scraper.py --test-mode
```

### Full Scraping Run

```bash
./run.sh
```

### Resume After Interruption

The scraper automatically resumes from where it stopped:

```bash
# Just run again - it will continue from last pending URL
./run.sh
```

## Monitoring Progress

### Check Current Statistics

```bash
python3 db_tools.py stats
```

### View Failed URLs

```bash
# All sources
python3 db_tools.py failed

# Specific source
python3 db_tools.py failed --source aljazeera_en
```

### Retry Failed URLs

```bash
# Retry all failed URLs
python3 db_tools.py retry-failed

# Retry specific source
python3 db_tools.py retry-failed --source aljazeera_en
```

## Validating Output

### Check JSONL Files

```bash
# Validate all output files
python3 validate_output.py output/

# Validate specific source
python3 validate_output.py output/ --source aljazeera_en

# Fix issues (removes invalid lines)
python3 validate_output.py output/ --fix
```

### View Validation Report

```bash
# Report saved as validation_report.json
cat validation_report.json | python3 -m json.tool
```

## Troubleshooting

### Missing Dependencies

If you see `ModuleNotFoundError`:

```bash
# Install missing package
pip install <package_name>

# Or reinstall all
pip install -r requirements.txt
```

### Tor Not Working

```bash
# Check Tor is running
sudo systemctl status tor

# Start Tor
sudo systemctl start tor

# Test Tor connection
python3 -c "from scraper import TorManager; import asyncio; 
tm = TorManager(); print(asyncio.run(tm.initialize()))"
```

### Database Locked

If you see `database is locked`:

```bash
# Wait a few seconds and retry
# Or check for other scraper instances running
ps aux | grep scraper

# Kill if needed
pkill -f scraper.py
```

### Reset and Start Over

```bash
# Reset specific source
python3 db_tools.py reset --source aljazeera_en

# Or delete database entirely
rm data/progress.db
```

## Output Files

After scraping, you'll find:

```
output/
  aljazeera_ar.jsonl
  aljazeera_en.jsonl
  alarabiya_en.jsonl
  arabnews.jsonl
  bbc_arabic.jsonl
  middleeasteye.jsonl
  reuters.jsonl

data/
  progress.db

logs/
  scraper.log

failed_urls.txt
```

## Next Steps

1. **Validate output**: `python3 validate_output.py output/`
2. **Check statistics**: `python3 db_tools.py stats`
3. **Process data**: Use JSONL files for NLP analysis
4. **Archive**: Backup `output/` and `data/progress.db`

## Support

- Check `logs/scraper.log` for detailed errors
- See `FIXES_APPLIED.md` for known issues and fixes
- Review `README.md` for full documentation
