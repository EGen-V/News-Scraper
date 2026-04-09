# CLAUDE.md - AI Assistant Guide for Middle East News Scraper

## Project Overview

This is a production-grade news scraper targeting 7 Middle East news outlets for academic NLP research. It supports 5M+ articles with Tor IP rotation, multi-layer fallback chains, and SQLite checkpointing.

**Key Architecture**: Async Python with thread-safe SQLite operations via `run_in_executor()`

## File Structure

```
scraper.py          - Main scraper (~1700 lines)
config.py           - Configuration constants
requirements.txt    - Dependencies (loose versions for compatibility)
validate_output.py  - JSONL validation tool
db_tools.py         - Database management utilities
monitor.py          - Progress monitoring module
test_scraper.py     - Test suite
run.sh              - One-command launcher
```

## Critical Implementation Patterns

### 1. Thread-Safe Database Operations

**CRITICAL**: Never share SQLite connections across threads. Each thread must create its own connection.

```python
# CORRECT: Create new connection in thread
def bulk_insert_urls(rows):
    conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
    try:
        cursor = conn.cursor()
        cursor.executemany("INSERT ...", rows)
        conn.commit()
    finally:
        conn.close()

# Use via executor
await loop.run_in_executor(None, lambda: bulk_insert_urls(rows))
```

### 2. Logger Handling

**CRITICAL**: `logger` at module level is wrapped with `ScraperLogAdapter` which requires `source` field.

```python
# CORRECT: Use base logger for cleanup/main messages
base_logger = logging.getLogger(__name__)
base_logger.info("Cleanup complete")  # Works in any context

# WRONG: This will fail in finally blocks without source context
logger.info("Cleanup complete")  # KeyError: 'source'
```

### 3. Optional Dependency Handling

All optional dependencies use availability flags:

```python
try:
    import trafilatura
    TRAFILATURA_AVAILABLE = True
except ImportError:
    TRAFILATURA_AVAILABLE = False

# Usage
if TRAFILATURA_AVAILABLE:
    extracted = trafilatura.extract(html)
```

### 4. Async/Thread Boundaries

- **Main loop**: Async (`asyncio`)
- **Database**: Sync functions executed via `run_in_executor()`
- **Browser automation**: May need executor for sync APIs

## Common Issues & Solutions

### `sqlite3.InterfaceError: bad parameter or other API misuse`

**Cause**: Sharing connection across threads or malformed data

**Solution**:
1. Create new connection in each thread (see pattern above)
2. Ensure data is converted to proper types: `[(str(s), str(u), str(st)) for s, u, st in rows]`
3. Use `rows.copy()` when passing to lambda to avoid race conditions

### `KeyError: 'source'` in logging

**Cause**: Using `logger` (ScraperLogAdapter) without context

**Solution**: Use `base_logger = logging.getLogger(__name__)` for any logging that might happen outside of URL processing context.

### `CancelledError` on KeyboardInterrupt

**Expected**: Async operations get cancelled on SIGINT. The `finally` block handles cleanup.

## Key Functions Reference

### bulk_insert_urls(rows) -> int
- **Thread-safe**: Yes (creates own connection)
- **Returns**: Number of rows actually inserted
- **Note**: Must not receive `conn` parameter

### process_url(url, source, session, conn, out_writers, domain_semaphores, failed_urls_file)
- **Async**: Yes
- **Database**: Uses `mark_done()`/`mark_failed()` via executor
- **Note**: `conn` is only for reading (get pending URLs)

### load_urls_from_txt(raw_url, source, conn) -> int
- **Async**: Yes
- **Database**: Calls `bulk_insert_urls()` via executor
- **Note**: `conn` parameter is legacy, not actually passed to bulk_insert

### mark_done(conn, url, http_status, wayback_used)
- **Thread-safe**: No, must run via executor
- **Pattern**: `await loop.run_in_executor(None, lambda: mark_done(...))`

## Testing

```bash
# Run test suite
python3 test_scraper.py

# Test specific component
python3 -c "from scraper import bulk_insert_urls; print('OK')"

# Syntax check
python3 -m py_compile scraper.py
```

## Adding Features

### New URL Source
1. Add URL patterns to `config.py`
2. Add extraction function (e.g., `extract_newsource()`)
3. Register in `process_url()` dispatch
4. Add output writer in `main()`

### New Database Operation
1. Create sync function (no `async def`)
2. Create new connection inside function
3. Call via `run_in_executor()`

### New Extraction Library
1. Add to `requirements.txt`
2. Add availability flag in imports section
3. Add to `extract_generic()` fallback chain

## Debugging Tips

1. **Enable debug logging**: Set `logging.basicConfig(level=logging.DEBUG)`
2. **Check database**: `python3 db_tools.py stats`
3. **Validate output**: `python3 validate_output.py output/`
4. **Test single URL**: Add early return in `main()` after loading one URL

## Performance Notes

- **BATCH_SIZE**: 1000 for database inserts
- **MAX_WORKERS**: 8 concurrent workers
- **DOMAIN_SEMAPHORE**: 3 per domain for politeness
- **Tor rotation**: Every 10 requests or on 403/429

## Security Considerations

- Never log full API keys (truncate to 8 chars)
- Tor is optional but recommended for 5M+ URLs
- Failed URLs logged to `failed_urls.txt` (may contain sensitive URLs)

## Code Style

- Type hints required for function signatures
- Docstrings: Google style
- Line length: 100 chars
- f-strings preferred
- Use `pathlib.Path` for file operations

## Emergency Procedures

### Database Locked
```bash
# Check for zombie processes
pkill -f scraper.py

# Vacuum database
python3 db_tools.py vacuum
```

### Resume Failed Run
```bash
# Check status
python3 db_tools.py stats

# Retry failed URLs
python3 db_tools.py retry-failed

# Restart
./run.sh
```

### Full Reset
```bash
rm data/progress.db
rm output/*.jsonl
rm failed_urls.txt
./run.sh
```

## Contact & Support

- Check `logs/scraper.log` for detailed errors
- See `FIXES_APPLIED.md` for historical bug fixes
- Run `python3 test_scraper.py` to verify setup

---

**Last Updated**: 2026-04-09
**Compatible With**: Claude Code, Claude Desktop
**Python Version**: 3.12+
