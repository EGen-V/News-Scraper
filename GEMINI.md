# GEMINI.md - AI Assistant Guide for Middle East News Scraper

## Project Summary

This is a production news scraper for academic NLP research targeting 7 Middle East news outlets (2011-2026). It collects ~5M articles with advanced anti-detection measures.

**Architecture**: Async Python (asyncio) with thread-safe SQLite via `concurrent.futures`

## Quick Reference

| Component | Pattern | File |
|-----------|---------|------|
| Database writes | Sync function + `run_in_executor()` | scraper.py |
| HTTP requests | `aiohttp.ClientSession` | scraper.py |
| IP rotation | Tor SOCKS5 + stem control | scraper.py |
| Article extraction | Fallback chain (trafilatura → newspaper → readability) | scraper.py |
| Output | UTF-8 JSONL streaming | scraper.py |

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

```python
# WRONG ✗ - Never pass connection to thread
def bad_function(conn, data):  # Don't do this
    conn.cursor().executemany(...)

await loop.run_in_executor(None, bad_function, conn, data)  # Will fail
```

### Rule 2: Logger Context

The global `logger` is wrapped with `ScraperLogAdapter` requiring `source` field. Use `base_logger` for general messages.

```python
# CORRECT ✓
base_logger = logging.getLogger(__name__)
base_logger.info("Application starting")

# For URL-specific logging (has source context)
log = ScraperLogAdapter(logger, {"source": "aljazeera_en", "url": url})
log.info("Fetching URL")
```

```python
# WRONG ✗ - This raises KeyError: 'source'
logger.info("Cleanup complete")  # Fails!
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

```python
# WRONG ✗ - rows may be modified before execution
await loop.run_in_executor(None, lambda r=rows: bulk_insert_urls(r))
```

## Key Functions

### URL Loading

```python
async def load_urls_from_txt(raw_url: str, source: str, conn: sqlite3.Connection) -> int:
    """
    Load URLs from text file into database.
    
    Args:
        raw_url: GitHub raw URL to text file
        source: Source identifier (e.g., "aljazeera_en")
        conn: Database connection (for reading only)
    
    Returns:
        Number of URLs inserted
    """
    # Uses bulk_insert_urls via executor
```

### URL Processing

```python
async def process_url(
    url: str,
    source: str,
    session: aiohttp.ClientSession,
    conn: sqlite3.Connection,
    out_writers: Dict[str, Any],
    domain_semaphores: Dict[str, asyncio.Semaphore],
    failed_urls_file: Optional[TextIO]
) -> bool:
    """
    Process single URL: fetch, parse, extract, save.
    
    Returns True on success, False on failure.
    """
```

### Database Operations

```python
def bulk_insert_urls(rows: List[Tuple[str, str, str]]) -> int:
    """Thread-safe bulk insert. Creates own connection."""

def mark_done(conn: sqlite3.Connection, url: str, http_status: int, wayback_used: bool):
    """Mark URL as done. Must run via executor."""

def mark_failed(conn: sqlite3.Connection, url: str, http_status: int, error_msg: str):
    """Mark URL as failed. Must run via executor."""
```

## Error Patterns

### `sqlite3.InterfaceError: bad parameter or other API misuse`

**Symptoms**: Database operation fails in thread

**Diagnosis**:
```python
# Add debugging
print(f"Data type: {type(batch)}, Length: {len(batch)}")
print(f"First item: {type(batch[0]) if batch else 'N/A'}")
print(f"Item contents: {batch[0] if batch else 'N/A'}")
```

**Fix**:
1. Ensure data is list of tuples: `[(source, url, status), ...]`
2. Ensure all values are strings: `[(str(s), str(u), str(st)), ...]`
3. Ensure connection is created in thread, not passed from outside

### `KeyError: 'source'` in Logging

**Symptoms**: Logging raises exception

**Fix**: Replace `logger.info()` with `base_logger.info()` for any logging outside of URL processing context.

### `CancelledError` on Ctrl+C

**Symptoms**: Keyboard interrupt causes stack trace

**Expected**: This is normal. The `finally` block handles cleanup.

## Code Modification Guidelines

### Adding a New Source

1. **config.py**: Add URL patterns and source constants
   ```python
   PREBUILT_URL_SOURCES["newsource"] = "https://.../urls.txt"
   ```

2. **scraper.py**: Add extraction function
   ```python
   def extract_newsource(html: str, url: str) -> Optional[Dict]:
       # Return dict with required fields
       return {
           "source": "newsource",
           "url": url,
           "title": title,
           ...
       }
   ```

3. **scraper.py**: Register in process_url dispatch
   ```python
   if source == "newsource":
       data = extract_newsource(html, url)
   ```

4. **main()**: Add output writer
   ```python
   out_writers["newsource"] = JSONLWriter(f"{config.OUTPUT_DIR}newsource.jsonl")
   ```

### Modifying Database Schema

1. Update `init_db()` CREATE TABLE statement
2. Update `bulk_insert_urls()` if columns changed
3. Update `mark_done()`/`mark_failed()` if status logic changed
4. Run `rm data/progress.db` to recreate database

### Adding New Dependencies

1. Add to `requirements.txt` with minimum version
2. Add availability flag in imports section
3. Add fallback logic if optional
4. Test with `python3 test_scraper.py`

## Testing & Validation

### Unit Tests
```bash
python3 test_scraper.py
```

### Syntax Check
```bash
python3 -m py_compile scraper.py
python3 -m py_compile config.py
```

### Database Validation
```bash
python3 db_tools.py stats
python3 db_tools.py failed --source aljazeera_en
```

### Output Validation
```bash
python3 validate_output.py output/
python3 validate_output.py output/ --fix
```

### Test Mode
```bash
./run.sh --test-mode  # 100 URLs per source
```

## Performance Optimization

### Current Settings
- **BATCH_SIZE**: 1000 (database inserts)
- **MAX_WORKERS**: 8 (concurrent URL processing)
- **DOMAIN_SEMAPHORE**: 3 (per-domain politeness)
- **Tor rotation**: Every 10 requests or on 403/429

### Bottlenecks
1. **Network latency**: Tor adds ~2-3s per request
2. **Article extraction**: trafilatura can be slow on large pages
3. **Database contention**: WAL mode helps but batch size matters

### Optimization Strategies
1. Increase `BATCH_SIZE` if memory allows
2. Reduce `DOMAIN_SEMAPHORE` if source allows aggressive crawling
3. Use `curl_cffi` instead of `aiohttp` for TLS spoofing
4. Enable Tor only after exhausting direct connection capacity

## Troubleshooting Commands

```bash
# Check Tor status
sudo systemctl status tor

# Monitor logs in real-time
tail -f logs/scraper.log

# Check database size
ls -lh data/progress.db

# Count processed URLs by status
python3 db_tools.py stats

# Find duplicate URLs
python3 db_tools.py duplicates

# Reset specific source
python3 db_tools.py reset --source aljazeera_en

# Vacuum database (reclaim space)
python3 db_tools.py vacuum
```

## Security & Ethics

- **Tor Usage**: Required for 5M+ URLs to avoid IP bans
- **Rate Limiting**: Respects `DOMAIN_SEMAPHORE` and `POLITE_DELAY`
- **Data Retention**: Failed URLs logged for debugging (review `failed_urls.txt`)
- **Academic Use Only**: Do not redistribute commercially

## AI Assistant Context

When working with this codebase:

1. **Always verify thread safety** when modifying database operations
2. **Test syntax** after any changes: `python3 -m py_compile scraper.py`
3. **Check logger usage** - use `base_logger` for general messages
4. **Preserve error handling** - don't remove try/except blocks in critical paths
5. **Run test suite** before declaring changes complete

## File Reference

| File | Purpose | Lines | Key Classes/Functions |
|------|---------|-------|----------------------|
| scraper.py | Main scraper | ~1700 | `main()`, `process_url()`, `bulk_insert_urls()`, `TorManager` |
| config.py | Configuration | ~130 | Constants, URL patterns, delays |
| db_tools.py | DB utilities | ~250 | `DatabaseTools` class |
| validate_output.py | Validation | ~200 | `OutputValidator` class |
| monitor.py | Progress | ~150 | `ProgressMonitor` class |
| test_scraper.py | Tests | ~150 | Import tests, DB tests |

## Emergency Contacts

- **Logs**: `logs/scraper.log`
- **Database**: `data/progress.db`
- **Failed URLs**: `failed_urls.txt`
- **Validation Report**: `validation_report.json`

---

**Document Version**: 1.0
**Last Updated**: 2026-04-09
**Compatible With**: Gemini CLI, Gemini API, Google AI Studio
