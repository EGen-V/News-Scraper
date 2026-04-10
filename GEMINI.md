# 👁️ Argus v1.1: Gemini AI System Guide

## Project Summary

This is a production news scraper for academic NLP research targeting 7 Middle East news outlets (2008-2026). It collects 2M+ articles with advanced anti-detection measures, semantic deduplication, and AI-powered extraction.

**Architecture**: Async Python (asyncio) with v1.1 intelligent pipeline (7-Layer Fetch Architecture):
- FingerprintVault → SmartRouter / AutoThrottle → SessionCache → SemanticDedup → PriorityScheduler

## Quick Reference

| Component | Pattern | File |
|-----------|---------|------|
| Database writes | `DBPool` with `run_in_executor()` | scraper.py |
| HTTP requests | SmartRouter / AutoThrottle → curl/aiohttp/crawl4ai/browser/selenium | scraper.py |
| IP rotation | Tor SOCKS5 + stem control | scraper.py |
| TLS fingerprinting | FingerprintVault (8 profiles) | scraper.py |
| Browser stealth | Playwright/Selenium + request blocking | scraper.py |
| Cookie caching | SessionCache (browser→HTTP handoff) | scraper.py |
| Article extraction | Schema → NLP → AI fallback chain | scraper.py |
| Near-duplicate detection | SemanticDedup (MinHash + SHA-256) | scraper.py |
| URL prioritization | PriorityScheduler (heapq) | scraper.py |
| Data validation | ArticleRecord (Pydantic v2) | models.py |
| Output | UTF-8 JSONL + CSV streaming | scraper.py |
| Routing intelligence | SmartRouter (JSON persistence) | scraper.py |

## Critical Rules

### Rule 1: Thread-Safe Database Access

SQLite connections must NOT be shared across threads. Always create a new connection in the thread.

```python
# CORRECT ✓
def database_operation(data):
    conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
    try:
        cursor = conn.cursor()
        cursor.executemany("INSERT ...", data)
        conn.commit()
    finally:
        conn.close()

# Call via executor
await asyncio.get_event_loop().run_in_executor(None, database_operation, data)
```

### Rule 2: Logger Context (v2.0/v1.0)

v1.0 uses `contextvars`-based structured logging. No `extra` dict required.

```python
# CORRECT ✓ — Set context vars
_ctx_source.set(source)
_ctx_url.set(url)
log.info("Fetching URL")  # Source/URL auto-injected
```

### Rule 3: Data Type Conversion

Always convert data to strings before SQLite operations to avoid `InterfaceError`.

```python
# CORRECT ✓
batch_data = [(str(s), str(u), str(st)) for s, u, st in rows]
```

### Rule 4: Lambda Capture Safety

Use `.copy()` when passing mutable data to lambdas in executors to prevent race conditions.

```python
# CORRECT ✓
await loop.run_in_executor(None, lambda r=rows.copy(): bulk_insert_urls(r))
```

### Rule 5: v1.0 Component Initialization Order

Components must be instantiated in this order (module-level globals):

```python
fingerprints   = FingerprintVault()      # TLS profiles
smart_router   = SmartRouter()           # Learns from fingerprints
session_cache  = SessionCache()          # Uses profiles
semantic_dedup = SemanticDedup()          # Independent
# PriorityScheduler — created in main() after URL discovery
```

## v1.1 Key Functions

### FingerprintVault

```python
# Get a rotated browser profile
profile = fingerprints.get_profile(prefer_arabic=True)
# Returns: BrowserProfile(name, user_agent, accept_language, sec_ch_ua, impersonate, weight)
```

### AutoThrottle & SmartRouter

```python
# Get per-domain optimal strategy order (v1.1)
order = smart_router.get_strategy_order("aljazeera.net")
# Returns: ["curl", "aiohttp", "crawl4ai", "browser", "selenium"] (ordered by success rate)

# AutoThrottle dynamic delay
delay = auto_throttle.get_delay("aljazeera.net")
await asyncio.sleep(delay)

# Record outcome
auto_throttle.record_response("aljazeera.net", latency, status_code)
smart_router.record("aljazeera.net", "curl", success=True)
smart_router.save()
```

### SessionCache

```python
# Store cookies from browser session
session_cache.store_cookies("aljazeera.net", {"cf_clearance": "abc..."})

# Retrieve for fast HTTP reuse (None if expired/missing)
cookies = session_cache.get_cookies("aljazeera.net")
```

### SemanticDedup

```python
# Check + register content (returns True if duplicate)
is_dup = semantic_dedup.is_duplicate(article_text, url="https://...")
```

### PriorityScheduler

```python
scheduler = PriorityScheduler()
scheduler.add(url, source, is_retry=False)      # Auto-detects priority from URL date
scheduler.balance_sources(max_ratio=0.30)        # Cap any source at 30%
pending = scheduler.drain()                       # Ordered list: [(url, source), ...]
```

### ArticleRecord (Pydantic)

```python
from models import ArticleRecord

record = ArticleRecord(
    source="aljazeera_en",
    url="https://...",
    title="Article Title",
    article_content="Full text...",
    scraped_at="2024-06-15T10:00:00Z",
)
# Auto-computed: content_quality_score, extraction_method
# Validators: title cleaning, boilerplate rejection, tag normalization
```

## Error Patterns

### `sqlite3.InterfaceError: bad parameter or other API misuse`

**Fix**: Ensure all values are strings + connection created in thread

### `KeyError: 'source'` in Logging

**Fix**: v1.0 uses contextvars — this error should not occur. If it does, check for legacy `ScraperLogAdapter` usage.

### `CancelledError` on Ctrl+C

**Expected**: Normal. `finally` block handles cleanup + `smart_router.save()`.

### SmartRouter file corruption

**Fix**: Delete `data/router_stats.json` — SmartRouter will re-learn from scratch.

## Code Modification Guidelines

### Adding a New Source

1. **config.py**: Add to `SITEMAP_SOURCES`, `RSS_SOURCES`, `ARCHIVE_CRAWL_SOURCES`, `LINK_HARVEST_PATTERNS`, and optionally `PREBUILT_URL_SOURCES`
2. **scraper.py**: Add `SourceSchema` in `SOURCE_REGISTRY`
3. **models.py**: No changes needed (ArticleRecord is source-agnostic)

### Adding a New FingerprintVault Profile

```python
# In scraper.py _BROWSER_PROFILES list:
BrowserProfile(
    name="new_browser_123",
    user_agent="Mozilla/5.0 ...",
    accept_language="en-US,en;q=0.9",
    sec_ch_ua='"New Browser";v="123"',
    impersonate="chrome123",  # Must match curl_cffi supported impersonation
    weight=1.0,
)
```

### Modifying Database Schema

1. Update `init_db()` CREATE TABLE statement
2. Update `bulk_insert_urls()` if columns changed
3. Run `rm data/progress.db` to recreate database

## Testing & Validation

```bash
# Full test suite (10 tests including v1.0 components)
python3 test_scraper.py

# Syntax check
python3 -m py_compile scraper.py config.py models.py

# Test mode (100 URLs per source)
./run.sh --test-mode

# Database stats
python3 db_tools.py stats

# Output validation
python3 validate_output.py output/
```

## File Reference

| File | Purpose | Key Classes/Functions |
|------|---------|----------------------|
| scraper.py | Main scraper (~3100 lines) | `FingerprintVault`, `SmartRouter`, `SessionCache`, `SemanticDedup`, `PriorityScheduler`, `main()`, `process_url()`, `fetch_with_retry()` |
| models.py | Pydantic models (~150 lines) | `ArticleRecord`, `NewsArticle` |
| config.py | Configuration (~150 lines) | Discovery sources, delays, API endpoints |
| db_tools.py | DB utilities (~250 lines) | `DatabaseTools` class |
| validate_output.py | Validation (~200 lines) | `OutputValidator` class |
| monitor.py | Progress (~150 lines) | `ProgressMonitor` class |
| test_scraper.py | Tests (~420 lines) | 10 test functions (core + v1.0) |

## Troubleshooting Commands

```bash
# Check Tor status
sudo systemctl status tor

# Monitor logs in real-time
tail -f logs/scraper.log

# SmartRouter learned data
cat data/router_stats.json | python3 -m json.tool

# Database stats
python3 db_tools.py stats

# Reset specific source
python3 db_tools.py reset --source aljazeera_en

# Vacuum database
python3 db_tools.py vacuum
```

## AI Assistant Context

When working with this codebase:

1. **Always verify thread safety** when modifying database operations
2. **Test syntax** after any changes: `python3 -m py_compile scraper.py`
3. **Run test suite** before declaring changes complete: `python3 test_scraper.py`
4. **Use contextvars** for logging — no `extra` dict needed
5. **Preserve error handling** — don't remove try/except blocks in critical paths
6. **SmartRouter is stateful** — call `smart_router.save()` on shutdown
7. **FingerprintVault profiles** must have valid `impersonate` strings matching curl_cffi

---

**Document Version**: 3.0
**Last Updated**: 2026-04-10
**Compatible With**: Gemini CLI, Gemini API, Google AI Studio
