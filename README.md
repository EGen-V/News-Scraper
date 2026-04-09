# Middle East News Scraper

A production-grade, resumable news scraper targeting 7 Middle East outlets for academic NLP research (Arabic/English sentiment analysis and topic modeling). Designed for zero-budget deployment using only free and open-source tools.

## Target Corpus

- **~5M articles** from 7 sources
- **Date range**: 2011-01-01 to present (2026)
- **Languages**: Arabic and English
- **Sources**:
  - Al Jazeera Arabic
  - Al Jazeera English (10 fields extracted)
  - Al Arabiya English
  - Arab News
  - BBC Arabic
  - Middle East Eye
  - Reuters (Middle East topics only)

## Features

- **Resumable**: SQLite checkpointing enables exact resume from interruption
- **Anti-detection**: Tor IP rotation, TLS fingerprint spoofing, browser automation fallback
- **Multi-layer fallback**: curl_cffi > aiohttp > newspaper3k > Wayback Machine
- **Scalable**: Optimized for 5M+ URLs with streaming I/O and batch processing
- **UTF-8**: Full Arabic text support without mojibake

## Quick Start

```bash
# 1. Clone and enter directory
cd /path/to/News-Scraper

# 2. Configure secrets
cp .env.example .env
nano .env  # Add your API keys

cp .NEWSAPI.example .NEWSAPI
nano .NEWSAPI  # Add your NewsAPI keys

# 3. Run scraper (auto-installs dependencies)
./run.sh

# For test mode (100 URLs per source)
./run.sh --test-mode
```

## Installation Guide

### 1. System Requirements

- **OS**: Arch Linux (or any Linux distribution)
- **Python**: 3.12+
- **RAM**: 4GB+ recommended
- **Disk**: ~5GB for full corpus (~2KB/article average)
- **Network**: Stable internet connection

### 2. Install Tor

#### Arch Linux
```bash
sudo pacman -S tor
sudo systemctl enable tor
sudo systemctl start tor
```

#### Ubuntu/Debian
```bash
sudo apt install tor
sudo systemctl enable tor
sudo systemctl start tor
```

#### macOS
```bash
brew install tor
brew services start tor
```

### 3. Configure Tor Control Port

Edit `/etc/tor/torrc`:

```conf
# Enable control port
ControlPort 9051

# Authentication method (choose one)
# Option A: Cookie authentication (recommended)
CookieAuthentication 1
CookieAuthFileGroupReadable 1

# Option B: Password authentication
# HashedControlPassword (generate with: tor --hash-password "your_password")
```

Restart Tor:
```bash
sudo systemctl restart tor
```

### 4. Configure API Keys

#### NewsAPI.org (Free tier: 100 requests/day/key)
1. Register at https://newsapi.org/register
2. Copy your API key to `.NEWSAPI`:
   ```
   NEWSAPI_KEY_1=your_key_here
   NEWSAPI_KEY_2=another_key_here  # Optional for rotation
   ```

#### Reuters RapidAPI (Free tier)
1. Register at https://rapidapi.com
2. Subscribe to "Reuters Business and Financial News"
3. Copy your API key to `.env`:
   ```
   RAPIDAPI_KEY=your_key_here
   ```

### 5. Install Python Dependencies

```bash
# Create virtual environment
python3 -m venv venv
source venv/bin/activate  # fish: source venv/bin/activate.fish

# Install dependencies
pip install -r requirements.txt

# Install Playwright browsers
playwright install chromium
```

### 6. Run Scraper

```bash
# Full scrape
./run.sh

# Test mode (100 URLs per source)
./run.sh --test-mode

# Or directly with Python
source venv/bin/activate.fish
python3 scraper.py
```

## Architecture

### Fallback Chain

For each URL, the scraper attempts extraction in this order:

1. **curl_cffi** (TLS fingerprint spoofing) > site-specific CSS selectors
2. **aiohttp** (Tor-proxied) > trafilatura extraction
3. **newspaper3k** fetch and parse
4. **Wayback Machine** CDX API > archive fetch > site-specific extraction
5. Log to `failed_urls.txt` and mark as failed

This multi-layer approach ensures maximum extraction success rate while maintaining anti-detection stealth.

### Wayback Machine Integration

When all live fetch strategies fail (404, timeout, blocks), the scraper queries the Wayback Machine CDX API for historical snapshots:

1. Query: `http://web.archive.org/cdx/search/cdx?url={url}&output=json&limit=5&filter=statuscode:200`
2. Select most recent snapshot with status 200
3. Reconstruct archive URL: `http://web.archive.org/web/{timestamp}id_/{original_url}`
4. Apply same site-specific extraction as live URL
5. Add `wayback_snapshot` field to output record

This enables recovery of articles that have been removed or are temporarily inaccessible.

### Anti-Detection Strategy

| Layer | Technique | Purpose |
|-------|-----------|---------|
| **Network** | Tor SOCKS5 proxy | IP rotation every 15 requests / 5 minutes |
| **TLS** | curl_cffi Chrome 120 impersonation | Fingerprint spoofing |
| **Headers** | Consistent Accept/Accept-Language per source | Appear as real browser |
| **User-Agent** | Rotated per Tor circuit via fake-useragent | Avoid UA blacklists |
| **Rate Limiting** | Random delays 1.5-4.5s (Arab News: 4-8s) | Mimic human behavior |
| **Browser** | nodriver (undetectable CDP) fallback | Handle JS-rendered pages |

### Checkpointing & Resume

SQLite database (`data/progress.db`) tracks every URL:

```sql
CREATE TABLE scrape_progress (
    id           INTEGER PRIMARY KEY,
    source       TEXT NOT NULL,
    url          TEXT NOT NULL UNIQUE,
    status       TEXT DEFAULT 'pending',  -- pending | done | failed
    http_status  INTEGER,
    error_msg    TEXT,
    wayback_used INTEGER DEFAULT 0,
    last_attempt TEXT
);
```

- **Startup**: Load only `status != 'done'` URLs
- **Success**: `UPDATE status='done'`
- **Failure**: `UPDATE status='failed'`
- **Resume**: Exact continuation after interruption

### Output Format

Seven separate JSONL files (UTF-8 encoded):

```
output/
  aljazeera_ar.jsonl
  aljazeera_en.jsonl
  alarabiya_en.jsonl
  arabnews.jsonl
  bbc_arabic.jsonl
  middleeasteye.jsonl
  reuters.jsonl
```

#### Al Jazeera English (10 fields)
```json
{
  "source": "aljazeera_en",
  "url": "https://www.aljazeera.com/news/2024/...",
  "title": "...",
  "author": "...",
  "publication_date": "2024-03-15T10:30:00Z",
  "article_content": "Full body text...",
  "tags": ["Gaza", "Middle East"],
  "category": "News",
  "breadcrumbs": ["Home", "News", "Middle East"],
  "subhead": "...",
  "summary": "...",
  "wayback_snapshot": null,
  "scraped_at": "2026-04-09T08:00:00Z"
}
```

#### Other Sources (5 fields)
```json
{
  "source": "reuters",
  "url": "https://www.reuters.com/world/middle-east/...",
  "title": "...",
  "author": "...",
  "publication_date": "2024-03-15T10:30:00Z",
  "article_content": "Full body text...",
  "tags": null,
```

## Utility Tools

### Data Validation (`validate_output.py`)

Validate JSONL output files for data quality:

```bash
# Validate all output files
python3 validate_output.py output/

# Validate specific source
python3 validate_output.py output/ --source aljazeera_en

# Fix issues (removes invalid lines, creates backup)
python3 validate_output.py output/ --fix

# Custom report location
python3 validate_output.py output/ --report my_report.json
```

**Checks performed**:
- UTF-8 encoding validity
- JSON syntax validation
- Required fields presence
- Content length (>100 chars)
- Date range validation (2011-2026)
- Duplicate URL detection

**Output**: Generates `validation_report.json` with detailed findings.

### Database Tools (`db_tools.py`)

Manage and inspect scraping progress:

```bash
# Show current statistics
python3 db_tools.py stats

# List failed URLs
python3 db_tools.py failed
python3 db_tools.py failed --source aljazeera_en --limit 50

# Retry failed URLs
python3 db_tools.py retry-failed
python3 db_tools.py retry-failed --source aljazeera_en

# Reset source (re-scrape from scratch)
python3 db_tools.py reset --source aljazeera_en

# Export progress to CSV
python3 db_tools.py export --output progress.csv

# Import URLs from CSV
python3 db_tools.py import --file new_urls.csv

# Find duplicate URLs
python3 db_tools.py duplicates

# Vacuum database (reclaim space)
python3 db_tools.py vacuum

# Clear pending URLs
python3 db_tools.py clear-pending
python3 db_tools.py clear-pending --source aljazeera_en
```

### Progress Monitor (`monitor.py`)

Real-time progress tracking (integrated into scraper):

The monitor automatically displays:
- Progress bars for each source
- Overall completion percentage
- Processing rate (URLs/sec)
- Estimated time remaining
- Success/failure counts
- Wayback Machine usage statistics

**Manual usage**:
```bash
# Demo mode
python3 monitor.py
```

## Troubleshooting

### Common Issues

1. **ModuleNotFoundError**: Install dependencies
   ```bash
   pip install -r requirements.txt
   ```

2. **Database locked**: Wait or kill other instances
   ```bash
   pkill -f scraper.py
   ```

3. **Tor not working**: Ensure Tor daemon is running
   ```bash
   sudo systemctl start tor
   sudo systemctl status tor
   ```

4. **Low success rate**: Check `failed_urls.txt` and logs
   ```bash
   python3 db_tools.py failed
   tail -f logs/scraper.log
   ```

### Recovery Procedures

**Resume after crash**:
```bash
# Just run again - automatically continues
./run.sh
```

**Retry all failures**:
```bash
python3 db_tools.py retry-failed
./run.sh
```

**Reset specific source**:
```bash
python3 db_tools.py reset --source aljazeera_en
./run.sh
```

**Full reset**:
```bash
rm data/progress.db
./run.sh
```

## Quick Start

See `QUICKSTART.md` for step-by-step installation and usage instructions.

## Files Reference

| File | Purpose |
|------|---------|
| `scraper.py` | Main scraper script |
| `config.py` | Configuration constants |
| `requirements.txt` | Python dependencies |
| `.env` | Environment variables (Tor, API keys) |
| `.NEWSAPI` | NewsAPI keys |
| `run.sh` | One-command launcher |
| `validate_output.py` | Output validation tool |
| `db_tools.py` | Database management tool |
| `monitor.py` | Progress monitoring module |
| `test_scraper.py` | Test suite |
| `QUICKSTART.md` | Quick start guide |
| `FIXES_APPLIED.md` | Detailed fix documentation |
| `CLAUDE.md` | AI assistant guide (Anthropic) |
| `GEMINI.md` | AI assistant guide (Google) |

## Support

- Check `logs/scraper.log` for detailed execution logs
- Review `failed_urls.txt` for failed URLs
- See `FIXES_APPLIED.md` for known issues and solutions
- Run `python3 test_scraper.py` to verify setup

## Monitoring

### Log Format

```
2026-04-09 08:00:01 | INFO    | aljazeera_en | https://... | HTTP 200 | extracted 1,842 chars
2026-04-09 08:00:03 | WARNING | reuters      | https://... | WAYBACK  | snapshot=20231105120000
2026-04-09 08:00:05 | ERROR   | arabnews     | https://... | HTTP 403 | rotating Tor circuit
```

### Progress Tracking

```bash
# Check database stats
sqlite3 data/progress.db "SELECT source, status, COUNT(*) FROM scrape_progress GROUP BY source, status;"

# Monitor log in real-time
tail -f logs/scraper.log

# Check failed URLs
wc -l failed_urls.txt
```

## Estimated Runtime

| Source | Est. URLs | Workers | Est. Time |
|--------|-----------|---------|-----------|
| Al Jazeera EN | ~250K | 8 | ~18h |
| Al Jazeera AR | ~200K | 8 | ~15h |
| Al Arabiya EN | ~200K | 8 | ~15h |
| Arab News | ~150K | 8 | ~20h |
| BBC Arabic | ~100K | 8 | ~8h |
| Middle East Eye | ~80K | 8 | ~6h |
| Reuters (ME) | ~120K | 8 | ~9h |

Assumes 3-second average latency per URL (Tor + delays).

**Recommendation**: Run in `tmux` or `screen` session for long-running stability.

## Troubleshooting

### Tor Not Running
```bash
# Check Tor status
sudo systemctl status tor

# Start Tor
sudo systemctl start tor

# Verify SOCKS port
nc -z 127.0.0.1 9050 && echo "OK" || echo "Failed"
```

### Permission Denied on run.sh
```bash
chmod +x run.sh
```

### Arabic Text Shows as ????
- Ensure terminal supports UTF-8
- Verify JSONL files: `file output/*.jsonl` should show "UTF-8 Unicode text"

### Memory Issues
- Reduce `MAX_WORKERS` in `config.py`
- Check virtual memory: `free -h`

### Slow Performance
- Increase `MAX_WORKERS` (if CPU allows)
- Check network bandwidth
- Verify Tor circuit is stable: `curl --socks5 127.0.0.1:9050 https://check.torproject.org/`

## Academic Use

This scraper is designed for academic research only. Data will not be redistributed commercially. Please respect:

- **Robots.txt**: The scraper checks robots.txt directives
- **Rate limiting**: Conservative delays to avoid overloading servers
- **Terms of Service**: Review each source's ToS before large-scale scraping
- **Citation**: Cite sources appropriately in research publications

## License

MIT License - For academic and research purposes only.

## Citation

If you use this scraper in your research, please cite:

```bibtex
@software{me_news_scraper,
  author = {ErebusTN},
  title = {Middle East News Scraper},
  year = {2026},
  url = {#}
}
```
