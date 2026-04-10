# 👁️ Argus v1.1: Claude AI System Guide

## Project Overview

This is a production-grade news scraper targeting 7 Middle East news outlets for academic NLP research. v1.1 features a **7-Layer Fetch Architecture** for 2M+ articles with TLS fingerprint rotation, self-learning routing with AutoThrottle, and semantic deduplication.

**Key Architecture**: Async Python with v1.1 intelligent pipeline:
- FingerprintVault → SmartRouter / AutoThrottle → SessionCache → SemanticDedup → PriorityScheduler

## File Structure

```
scraper.py          - Main scraper (~3,100 lines)
models.py           - Pydantic ArticleRecord & NewsArticle schemas
config.py           - Configuration & Multi-channel discovery
requirements.txt    - Added pydantic, datasketch, playwright-stealth
validate_output.py  - JSONL validation tool
db_tools.py         - Database management utilities
monitor.py          - Progress monitoring module
test_scraper.py     - Test suite (10/10 PASS)
run.sh              - One-command launcher
```

## Critical Implementation Patterns

### 1. Thread-Safe Database Operations

**CRITICAL**: Never share SQLite connections across threads. Use `DBPool` or create a new connection inside each thread-safe operation.

```python
# CORRECT: Create new connection in thread
def database_operation(data):
    conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
    try:
        cursor = conn.cursor()
        cursor.executemany("INSERT ...", data)
        conn.commit()
    finally:
        conn.close()

# Use via executor
await loop.run_in_executor(None, database_operation, data)
```

### 2. v1.1 Component Initialization

**CRITICAL**: Instantiate components at module level in this order:
1. `fingerprints = FingerprintVault()`
2. `smart_router = SmartRouter()`
3. `session_cache = SessionCache()`
4. `semantic_dedup = SemanticDedup()`
5. `scheduler = PriorityScheduler()` (created in main)

### 3. Logger Handling (v1.0 ContextVars)

v1.0 uses `contextvars` for structured logging. No `extra` dict needed.

```python
# CORRECT
_ctx_source.set(source)
_ctx_url.set(url)
log.info("Fetching URL")  # Source/URL auto-injected
```

### 4. Article Validation Pipe

Use `ArticleRecord` (Pydantic) for validation. It handles quality scoring and boilerplate removal.

```python
from models import ArticleRecord
record = ArticleRecord(**data)
# Auto-computed: content_quality_score, extraction_method
```

## Common Issues & Solutions

### `sqlite3.InterfaceError: bad parameter`
**Solution**: Convert all values to strings before insert: `[(str(s), str(u), str(st)) for s, u, st in rows]`.

### `KeyError: 'source'` in logging
**Solution**: v1.0 uses contextvars. This error implies legacy `ScraperLogAdapter` usage; replace with standard `log` call after setting `_ctx_source`.

### SmartRouter File Corruption
**Solution**: Delete `data/router_stats.json`. The router will re-learn from scratch.

## Key Functions Reference

### fetch_with_retry(url, source, ...)
- Handles SmartRouter strategy ordering (curl -> aiohttp -> crawl4ai -> browser -> selenium).
- Uses Scrapy-inspired AutoThrottle for dynamic rate-limits.
- Manages FingerprintVault rotation and SessionCache cookie handoff.

### process_url(url, source, ...)
- Implements the validation pipeline.
- Checks `SemanticDedup` for near-duplicates.
- Fallback chain: Schema -> NLP -> AI (Gemini/Gemma).

### PriorityScheduler.drain()
- Returns priority-ordered URL list (heapq).
- Ensures source balance (max 30% per source).

## Testing

```bash
# Run full suite (10 tests)
python3 test_scraper.py

# Expected Output
Total: 10/10 tests passed ✅
```

## Performance Notes (v1.0)

- **FingerprintVault**: 8 profiles with weighted rotation.
- **SessionCache**: 30min cookie TTL reduces browser launches by 90%.
- **SemanticDedup**: 0.8 Jaccard threshold for near-duplicates.
- **Circuit Breaker**: Domain-specific tracking prevents hammering blocked sites.

---

**Last Updated**: 2026-04-10  
**Status**: v1.0 Production Ready  
**Version**: 3.0.0
