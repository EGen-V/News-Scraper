#!/usr/bin/env python3
"""
Middle East News Scraper - Production-Grade Implementation

A resumable, anti-detection news scraper targeting 7 Middle East outlets
for academic NLP research. Supports 5M+ articles with Tor IP rotation,
multi-layer fallback chain, and SQLite checkpointing.

Usage:
    python scraper.py [--test-mode]

Author: ErebusTN
Date: 2026-04-09
"""

import asyncio
import json
import logging
import logging.handlers  # Required for RotatingFileHandler
import os
import random
import re
import signal
import sqlite3
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import aiohttp
from aiohttp_socks import ProxyConnector
from bs4 import BeautifulSoup
from fake_useragent import UserAgent
from dateutil import parser as date_parser

# Import configuration
import config

# ============================================================================
# Optional Dependencies - Handle Gracefully
# ============================================================================

# Trafilatura for article extraction
try:
    import trafilatura
    TRAFILATURA_AVAILABLE = True
except ImportError:
    trafilatura = None
    TRAFILATURA_AVAILABLE = False

# Newspaper3k for article parsing
try:
    from newspaper import Article
    NEWSPAPER_AVAILABLE = True
except ImportError:
    Article = None
    NEWSPAPER_AVAILABLE = False

# Readability-lxml for content extraction
try:
    from readability import Document
    READABILITY_AVAILABLE = True
except ImportError:
    Document = None
    READABILITY_AVAILABLE = False

# Nodriver for browser automation
try:
    import nodriver as uc
    NODRIVER_AVAILABLE = True
except ImportError:
    uc = None
    NODRIVER_AVAILABLE = False

# Playwright for browser automation fallback
try:
    from playwright.async_api import async_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    async_playwright = None
    PLAYWRIGHT_AVAILABLE = False

# Stem for Tor control
try:
    from stem.control import Controller
    STEM_AVAILABLE = True
except ImportError:
    Controller = None
    STEM_AVAILABLE = False

# ============================================================================
# Logging Setup
# ============================================================================

def setup_logging() -> logging.Logger:
    """Configure dual-output logging (console + rotating file)."""
    logger = logging.getLogger("scraper")
    logger.setLevel(logging.INFO)
    
    # Console handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_format = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(source)s | %(url)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    console_handler.setFormatter(console_format)
    
    # File handler (rotating)
    Path(config.LOG_PATH).parent.mkdir(parents=True, exist_ok=True)
    file_handler = logging.handlers.RotatingFileHandler(
        config.LOG_PATH,
        maxBytes=config.LOG_MAX_BYTES,
        backupCount=config.LOG_BACKUP_COUNT,
        encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG)
    file_format = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(source)s | %(url)s | HTTP %(status)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    file_handler.setFormatter(file_format)
    
    logger.addHandler(console_handler)
    logger.addHandler(file_handler)
    
    return logger

# Initialize logger
logger = setup_logging()

# Custom log adapter for extra fields
class ScraperLogAdapter(logging.LoggerAdapter):
    """Add source, url, status fields to log records."""
    def process(self, msg, kwargs):
        kwargs["extra"] = kwargs.get("extra", {})
        kwargs["extra"].update(self.extra)
        return msg, kwargs

# ============================================================================
# Database Layer
# ============================================================================

def init_db() -> sqlite3.Connection:
    """
    Initialize SQLite database with WAL mode and optimized settings.
    
    Returns:
        sqlite3.Connection: Database connection with pragmas applied
    """
    Path(config.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
    
    # Apply performance pragmas
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA cache_size = -64000;")  # 64 MB cache
    conn.execute("PRAGMA temp_store = MEMORY;")
    
    # Create schema
    conn.execute("""
        CREATE TABLE IF NOT EXISTS scrape_progress (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            source       TEXT    NOT NULL,
            url          TEXT    NOT NULL,
            status       TEXT    NOT NULL DEFAULT 'pending',
            http_status  INTEGER,
            error_msg    TEXT,
            wayback_used INTEGER DEFAULT 0,
            last_attempt TEXT,
            UNIQUE(url)
        );
    """)
    
    # Create indexes
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_source_status
        ON scrape_progress (source, status);
    """)
    
    conn.commit()
    return conn

def bulk_insert_urls(
    rows: List[Tuple[str, str, str]]
) -> int:
    """
    Bulk insert URLs with INSERT OR IGNORE for deduplication.
    
    This is a SYNCHRONOUS function to be run in thread pool executor.
    Creates its own database connection for thread safety.
    
    Args:
        rows: List of (source, url, status) tuples
    
    Returns:
        Number of URLs actually inserted (new URLs)
    """
    if not rows:
        return 0
    
    # Create new connection for thread safety
    conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
    inserted = 0
    
    try:
        cursor = conn.cursor()
        
        # Convert to list of tuples to ensure proper format
        batch_data = [(str(s), str(u), str(st)) for s, u, st in rows]
        
        for i in range(0, len(batch_data), config.BATCH_SIZE):
            batch = batch_data[i:i + config.BATCH_SIZE]
            if batch:  # Ensure batch is not empty
                cursor.executemany(
                    "INSERT OR IGNORE INTO scrape_progress (source, url, status) VALUES (?, ?, ?)",
                    batch
                )
                inserted += cursor.rowcount
        
        conn.commit()
    except Exception as e:
        # Use print for error since logger might not be available in thread
        print(f"Bulk insert error: {e}")
        conn.rollback()
    finally:
        conn.close()
    
    return inserted

def load_pending_urls(
    conn: sqlite3.Connection,
    source: Optional[str] = None
) -> Generator[Tuple[str, str], None, None]:
    """
    Load URLs with status != 'done' for processing.
    
    Args:
        conn: Database connection
        source: Optional source filter
    
    Yields:
        Tuples of (url, source) for pending URLs
    """
    cursor = conn.cursor()
    if source:
        cursor.execute(
            "SELECT url, source FROM scrape_progress WHERE source = ? AND status != 'done'",
            (source,)
        )
    else:
        cursor.execute("SELECT url, source FROM scrape_progress WHERE status != 'done'")
    
    for row in cursor:
        yield row[0], row[1]

def mark_done(
    conn: sqlite3.Connection,
    url: str,
    http_status: int,
    wayback_used: int
) -> None:
    """Mark URL as successfully scraped. SYNCHRONOUS function for executor."""
    conn.execute(
        """
        UPDATE scrape_progress
        SET status = 'done',
            http_status = ?,
            wayback_used = ?,
            last_attempt = ?
        WHERE url = ?
        """,
        (http_status, wayback_used, datetime.utcnow().isoformat(), url)
    )
    conn.commit()

def mark_failed(
    conn: sqlite3.Connection,
    url: str,
    http_status: Optional[int],
    error_msg: str
) -> None:
    """Mark URL as permanently failed. SYNCHRONOUS function for executor."""
    conn.execute(
        """
        UPDATE scrape_progress
        SET status = 'failed',
            http_status = ?,
            error_msg = ?,
            last_attempt = ?
        WHERE url = ?
        """,
        (http_status, error_msg, datetime.utcnow().isoformat(), url)
    )
    conn.commit()

def get_stats(conn: sqlite3.Connection) -> Dict[str, Dict[str, int]]:
    """Get counts by source and status."""
    cursor = conn.cursor()
    cursor.execute("""
        SELECT source, status, COUNT(*) as count
        FROM scrape_progress
        GROUP BY source, status
    """)
    
    stats = defaultdict(lambda: defaultdict(int))
    for source, status, count in cursor:
        stats[source][status] = count
    
    return dict(stats)

# ============================================================================
# Tor & Anti-Detection
# ============================================================================

class TorManager:
    """Manage Tor circuit rotation and session."""
    
    def __init__(self):
        self.tor_active = False
        self.request_count = 0
        self.last_rotation = time.time()
        self.current_ua = None
        self.ua_generator = UserAgent()
        self.controller = None
        
    async def initialize(self) -> bool:
        """
        Initialize Tor connection and verify connectivity.
        
        Returns:
            True if Tor is available, False otherwise
        """
        try:
            # Test Tor connectivity
            connector = ProxyConnector.from_url(
                f"socks5://{config.TOR_SOCKS_HOST}:{config.TOR_SOCKS_PORT}"
            )
            async with aiohttp.ClientSession(connector=connector) as session:
                async with session.get("https://check.torproject.org/", timeout=10) as resp:
                    if resp.status == 200:
                        html = await resp.text()
                        if "Congratulations" in html:
                            self.tor_active = True
                            logger.info("Tor connectivity verified")
                            
                            # Try to connect to control port
                            if STEM_AVAILABLE:
                                try:
                                    self.controller = Controller.from_port(
                                        port=config.TOR_CONTROL_PORT
                                    )
                                    # Authenticate (try cookie first, then password)
                                    try:
                                        self.controller.authenticate()
                                    except:
                                        password = os.getenv("TOR_CONTROL_PASSWORD", "")
                                        if password:
                                            self.controller.authenticate(password)
                                    
                                    logger.info("Tor control port connected")
                                except Exception as e:
                                    logger.warning(f"Tor control port unavailable: {e}")
                            else:
                                logger.warning("Stem library not available - circuit rotation disabled")
                            
                            return True
        except Exception as e:
            logger.warning(f"Tor not available: {e}")
        
        self.tor_active = False
        return False
    
    async def rotate_circuit(self) -> None:
        """Send NEWNYM signal to rotate Tor circuit."""
        if not self.controller:
            logger.warning("Cannot rotate circuit: control port not connected")
            return
        
        try:
            self.controller.signal("NEWNYM")
            await asyncio.sleep(config.POST_NEWNYM_WAIT)
            
            # Rotate User-Agent
            self.current_ua = self.ua_generator.random
            self.last_rotation = time.time()
            self.request_count = 0
            
            logger.info("Tor circuit rotated")
        except Exception as e:
            logger.error(f"Circuit rotation failed: {e}")
    
    def should_rotate(self) -> bool:
        """Check if circuit rotation is needed."""
        # Time-based rotation
        if time.time() - self.last_rotation > config.TOR_ROTATE_EVERY_SEC:
            return True
        
        # Request-based rotation with jitter
        jitter = random.randint(-5, 5)
        if self.request_count >= config.TOR_ROTATE_EVERY_N + jitter:
            return True
        
        return False
    
    def increment_request(self) -> None:
        """Increment request counter."""
        self.request_count += 1

# Global Tor manager instance
tor_manager = TorManager()

def get_stealth_headers(source: str) -> Dict[str, str]:
    """
    Generate consistent stealth headers for a source.
    
    Args:
        source: Source identifier (e.g., 'aljazeera_en')
    
    Returns:
        Dictionary of headers
    """
    ua = tor_manager.current_ua or UserAgent().random
    
    headers = {
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Encoding": "gzip, deflate, br",
        "Accept-Language": config.ACCEPT_LANGUAGE_MAP.get(source, "en-US,en;q=0.9"),
        "Referer": config.REFERER_MAP.get(source, ""),
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
    }
    
    return headers

# ============================================================================
# Fetch Layer
# ============================================================================

class BlockedError(Exception):
    """Raised when request is blocked (403/429)."""
    pass

class TransientError(Exception):
    """Raised for transient errors (5xx, timeout)."""
    pass

class PermanentError(Exception):
    """Raised when all retries are exhausted."""
    pass

async def fetch_with_curl_cffi(
    url: str,
    headers: Dict[str, str]
) -> Tuple[int, Optional[str]]:
    """
    Fetch URL using curl_cffi with TLS fingerprint spoofing.
    
    Args:
        url: Target URL
        headers: Request headers
    
    Returns:
        Tuple of (status_code, html_content or None)
    
    Raises:
        BlockedError: On 403/429
        TransientError: On 5xx
    """
    try:
        from curl_cffi import requests as curl_requests
        
        # Run in thread pool (curl_cffi is synchronous)
        loop = asyncio.get_event_loop()
        response = await loop.run_in_executor(
            None,
            lambda: curl_requests.get(
                url,
                headers=headers,
                impersonate="chrome120",
                timeout=30,
                allow_redirects=True
            )
        )
        
        if response.status_code in (403, 429):
            raise BlockedError(f"Blocked with status {response.status_code}")
        
        if response.status_code >= 500:
            raise TransientError(f"Server error: {response.status_code}")
        
        if response.status_code == 200:
            return response.status_code, response.text
        
        return response.status_code, None
        
    except Exception as e:
        if isinstance(e, (BlockedError, TransientError)):
            raise
        raise TransientError(f"curl_cffi error: {e}")

async def fetch_with_aiohttp(
    url: str,
    session: aiohttp.ClientSession,
    headers: Dict[str, str]
) -> Tuple[int, Optional[str]]:
    """
    Fetch URL using aiohttp with Tor proxy.
    
    Args:
        url: Target URL
        session: aiohttp session (with Tor proxy)
        headers: Request headers
    
    Returns:
        Tuple of (status_code, html_content or None)
    """
    try:
        async with session.get(url, headers=headers, timeout=30) as response:
            if response.status in (403, 429):
                raise BlockedError(f"Blocked with status {response.status}")
            
            if response.status >= 500:
                raise TransientError(f"Server error: {response.status}")
            
            if response.status == 200:
                html = await response.text()
                return response.status, html
            
            return response.status, None
            
    except asyncio.TimeoutError:
        raise TransientError("Request timeout")
    except Exception as e:
        if isinstance(e, (BlockedError, TransientError)):
            raise
        raise TransientError(f"aiohttp error: {e}")

async def fetch_browser(url: str) -> Tuple[int, Optional[str]]:
    """
    Fetch URL using browser automation (nodriver or Playwright).
    
    Args:
        url: Target URL
    
    Returns:
        Tuple of (status_code, html_content or None)
    """
    # Try nodriver first (undetectable CDP)
    if NODRIVER_AVAILABLE:
        try:
            async def _fetch_nodriver():
                browser = await uc.start()
                page = await browser.get(url)
                
                # Wait for page load
                await asyncio.sleep(2)
                
                html = await page.get_content()
                await browser.stop()
                return 200, html
            
            return await _fetch_nodriver()
            
        except Exception as e:
            logger.debug(f"nodriver failed: {e}, trying Playwright")
    
    # Fallback to Playwright
    if PLAYWRIGHT_AVAILABLE:
        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                page = await browser.new_page()
                await page.goto(url, wait_until="networkidle", timeout=30000)
                html = await page.content()
                await browser.close()
                return 200, html
                
        except Exception as e:
            raise TransientError(f"Playwright fetch failed: {e}")
    
    raise TransientError("No browser automation available (nodriver/playwright not installed)")

async def fetch_with_retry(
    url: str,
    source: str,
    session: aiohttp.ClientSession
) -> Tuple[int, Optional[str]]:
    """
    Fetch URL with full retry and fallback chain.
    
    Args:
        url: Target URL
        source: Source identifier
        session: aiohttp session
    
    Returns:
        Tuple of (status_code, html_content or None)
    """
    headers = get_stealth_headers(source)
    
    # Strategy 1: curl_cffi
    for attempt, wait in enumerate(config.BACKOFF_SCHEDULE):
        try:
            status, html = await fetch_with_curl_cffi(url, headers)
            if html:
                return status, html
            break
        except BlockedError:
            await tor_manager.rotate_circuit()
            headers = get_stealth_headers(source)
            await asyncio.sleep(wait)
        except TransientError:
            await asyncio.sleep(wait)
    
    # Strategy 2: aiohttp
    for attempt, wait in enumerate(config.BACKOFF_SCHEDULE):
        try:
            status, html = await fetch_with_aiohttp(url, session, headers)
            if html:
                return status, html
            break
        except BlockedError:
            await tor_manager.rotate_circuit()
            headers = get_stealth_headers(source)
            await asyncio.sleep(wait)
        except TransientError:
            await asyncio.sleep(wait)
    
    # Strategy 3: Browser automation
    try:
        status, html = await fetch_browser(url)
        if html:
            # Check if page is JS-rendered (empty body)
            soup = BeautifulSoup(html, "lxml")
            body_text = soup.get_text(strip=True)
            if len(body_text) > 100:
                return status, html
    except Exception as e:
        logger.debug(f"Browser fetch failed: {e}")
    
    raise PermanentError("All fetch strategies failed")

# ============================================================================
# Wayback Machine Fallback
# ============================================================================

async def query_cdx(url: str) -> List[Dict[str, str]]:
    """
    Query Wayback Machine CDX API for snapshots.
    
    Args:
        url: Original URL
    
    Returns:
        List of {timestamp, original_url} dicts, newest first
    """
    params = {
        "url": url,
        "output": "json",
        "limit": config.WAYBACK_SNAPSHOT_LIMIT,
        "filter": "statuscode:200",
        "fl": "timestamp,original",
        "from": config.DATE_FROM.replace("-", ""),
        "to": config.DATE_TO.replace("-", "")
    }
    
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                config.WAYBACK_CDX_URL,
                params=params,
                timeout=30
            ) as response:
                if response.status == 200:
                    data = await response.json()
                    # Skip header row, return newest first
                    snapshots = []
                    for row in data[1:]:
                        snapshots.append({
                            "timestamp": row[0],
                            "original_url": row[1]
                        })
                    return snapshots
    except Exception as e:
        logger.debug(f"CDX query failed: {e}")
    
    return []

async def fetch_wayback_snapshot(
    snapshot: Dict[str, str],
    source: str
) -> Tuple[int, Optional[str]]:
    """
    Fetch archived page from Wayback Machine.
    
    Args:
        snapshot: CDX result with timestamp and original_url
        source: Source identifier
    
    Returns:
        Tuple of (status_code, html_content or None)
    """
    archive_url = f"http://web.archive.org/web/{snapshot['timestamp']}id_/{snapshot['original_url']}"
    
    try:
        headers = get_stealth_headers(source)
        async with aiohttp.ClientSession() as session:
            async with session.get(archive_url, headers=headers, timeout=30) as response:
                if response.status == 200:
                    html = await response.text()
                    return response.status, html
    except Exception as e:
        logger.debug(f"Wayback fetch failed: {e}")
    
    return 0, None

# ============================================================================
# HTML Parsers
# ============================================================================

def extract_aljazeera(soup: BeautifulSoup, url: str, lang: str = "en") -> Dict[str, Any]:
    """
    Extract all 10 fields from Al Jazeera article.
    
    Primary: JSON-LD parsing
    Fallback: CSS selectors
    
    Args:
        soup: BeautifulSoup object
        url: Article URL
        lang: Language code ('ar' or 'en')
    
    Returns:
        Dictionary with extracted fields
    """
    data = {
        "source": f"aljazeera_{lang}",
        "url": url,
        "title": None,
        "author": None,
        "publication_date": None,
        "article_content": None,
        "tags": None,
        "category": None,
        "breadcrumbs": None,
        "subhead": None,
        "summary": None,
        "wayback_snapshot": None,
        "scraped_at": datetime.utcnow().isoformat() + "Z"
    }
    
    # Step 1: Try JSON-LD
    json_ld_scripts = soup.find_all("script", type="application/ld+json")
    for script in json_ld_scripts:
        try:
            import json
            ld_data = json.loads(script.string)
            
            # Handle both single object and array
            if isinstance(ld_data, list):
                for item in ld_data:
                    if item.get("@type") in ("NewsArticle", "Article"):
                        ld_data = item
                        break
            
            if ld_data.get("@type") in ("NewsArticle", "Article"):
                data["title"] = ld_data.get("headline")
                
                # Author
                author_data = ld_data.get("author", [])
                if isinstance(author_data, list) and author_data:
                    data["author"] = author_data[0].get("name")
                elif isinstance(author_data, dict):
                    data["author"] = author_data.get("name")
                
                # Date
                data["publication_date"] = ld_data.get("datePublished")
                
                # Tags
                keywords = ld_data.get("keywords", "")
                if keywords:
                    data["tags"] = [k.strip() for k in keywords.split(",")]
                
                # Summary
                data["summary"] = ld_data.get("description")
                
                # Category
                data["category"] = ld_data.get("articleSection")
                
                # Body (if in JSON-LD)
                if ld_data.get("articleBody"):
                    data["article_content"] = ld_data.get("articleBody")
                
                break
        except Exception as e:
            logger.debug(f"JSON-LD parsing failed: {e}")
    
    # Step 2: CSS fallback for missing fields
    if not data["title"]:
        h1 = soup.find("h1")
        if h1:
            data["title"] = h1.get_text(strip=True)
    
    if not data["author"]:
        author_elem = soup.select_one(".article-author span, .author-name")
        if author_elem:
            data["author"] = author_elem.get_text(strip=True)
    
    if not data["publication_date"]:
        time_elem = soup.find("time")
        if time_elem and time_elem.get("datetime"):
            data["publication_date"] = time_elem["datetime"]
    
    if not data["article_content"]:
        # Try multiple body selectors
        body_selectors = [
            ".wysiwyg--all-content p",
            ".article__content p",
            ".wysiwyg p",
            "article p"
        ]
        paragraphs = []
        for selector in body_selectors:
            paras = soup.select(selector)
            if paras:
                paragraphs = [p.get_text(strip=True) for p in paras]
                break
        
        if paragraphs:
            data["article_content"] = "\n\n".join(paragraphs)
    
    if not data["tags"]:
        tag_elems = soup.select(".article-tags a")
        if tag_elems:
            data["tags"] = [t.get_text(strip=True) for t in tag_elems]
    
    if not data["summary"]:
        subhead = soup.select_one("p.article__subhead")
        if subhead:
            data["summary"] = subhead.get_text(strip=True)
            data["subhead"] = data["summary"]
    
    if not data["breadcrumbs"]:
        breadcrumb_elems = soup.select(".breadcrumb li")
        if breadcrumb_elems:
            data["breadcrumbs"] = [b.get_text(strip=True) for b in breadcrumb_elems]
    
    if not data["category"]:
        cat_elem = soup.select_one(".article-header__category")
        if cat_elem:
            data["category"] = cat_elem.get_text(strip=True)
    
    return data

def extract_generic(soup: BeautifulSoup, url: str, source: str) -> Dict[str, Any]:
    """
    Extract 5 fields from generic news article.
    
    Args:
        soup: BeautifulSoup object
        url: Article URL
        source: Source identifier
    
    Returns:
        Dictionary with extracted fields
    """
    data = {
        "source": source,
        "url": url,
        "title": None,
        "author": None,
        "publication_date": None,
        "article_content": None,
        "tags": None,
        "category": None,
        "breadcrumbs": None,
        "subhead": None,
        "summary": None,
        "wayback_snapshot": None,
        "scraped_at": datetime.utcnow().isoformat() + "Z"
    }
    
    # Title (og:title meta)
    title_meta = soup.find("meta", property="og:title")
    if title_meta:
        data["title"] = title_meta.get("content")
    
    # Author (various meta tags)
    author_selectors = [
        ("meta", {"name": "article:author"}),
        ("meta", {"name": "author"}),
        ("meta", {"property": "article:author"}),
    ]
    for tag, attrs in author_selectors:
        author_meta = soup.find(tag, attrs)
        if author_meta:
            data["author"] = author_meta.get("content")
            break
    
    # Publication date
    date_selectors = [
        ("meta", {"name": "article:published_time"}),
        ("meta", {"property": "article:published_time"}),
        ("meta", {"name": "publish-date"}),
        ("time", {"datetime": True}),
    ]
    for tag, attrs in date_selectors:
        date_meta = soup.find(tag, attrs)
        if date_meta:
            if tag == "time":
                data["publication_date"] = date_meta.get("datetime")
            else:
                data["publication_date"] = date_meta.get("content")
            break
    
    # Summary (description meta)
    desc_meta = soup.find("meta", {"name": "description"})
    if desc_meta:
        data["summary"] = desc_meta.get("content")
    
    # Body - site-specific selectors
    body_selectors_map = {
        "alarabiya_en": [".article-body p", "article p"],
        "arabnews": [".article-content p", ".field--name-body p"],
        "bbc_arabic": [".story-body__inner p"],
        "middleeasteye": [".article-content p"],
        "reuters": [".article-body__content p", "article p"],
    }
    
    body_selectors = body_selectors_map.get(source, ["article p"])
    paragraphs = []
    
    for selector in body_selectors:
        paras = soup.select(selector)
        if paras:
            paragraphs = [p.get_text(strip=True) for p in paras if p.get_text(strip=True)]
            if paragraphs:
                break
    
    if paragraphs:
        data["article_content"] = "\n\n".join(paragraphs)
    
    # Fallback: trafilatura
    if (not data["article_content"] or len(data["article_content"]) < 100) and TRAFILATURA_AVAILABLE:
        try:
            html = str(soup)
            extracted = trafilatura.extract(html, include_comments=False, no_fallback=False)
            if extracted and len(extracted) > 100:
                data["article_content"] = extracted
        except Exception as e:
            logger.debug(f"trafilatura failed: {e}")
    
    # Fallback: newspaper3k
    if (not data["article_content"] or len(data["article_content"]) < 100) and NEWSPAPER_AVAILABLE:
        try:
            article = Article(url)
            article.set_html(str(soup))
            article.parse()
            if article.text and len(article.text) > 100:
                data["article_content"] = article.text
        except Exception as e:
            logger.debug(f"newspaper3k failed: {e}")
    
    # Fallback: readability-lxml
    if (not data["article_content"] or len(data["article_content"]) < 100) and READABILITY_AVAILABLE:
        try:
            doc = Document(str(soup))
            summary_html = doc.summary()
            summary_soup = BeautifulSoup(summary_html, "lxml")
            text = summary_soup.get_text(strip=True)
            if text and len(text) > 100:
                data["article_content"] = text
        except Exception as e:
            logger.debug(f"readability failed: {e}")
    
    return data

def validate_date(date_str: Optional[str]) -> bool:
    """
    Validate date is within target range.
    
    Args:
        date_str: ISO date string
    
    Returns:
        True if date is valid and within range
    """
    if not date_str:
        return False
    
    try:
        dt = date_parser.parse(date_str)
        
        date_from = datetime.strptime(config.DATE_FROM, "%Y-%m-%d")
        date_to = datetime.strptime(config.DATE_TO, "%Y-%m-%d")
        
        return date_from <= dt.replace(tzinfo=None) <= date_to
    except Exception:
        return False

# ============================================================================
# URL Loading
# ============================================================================

async def load_urls_from_txt(
    raw_url: str,
    source: str,
    conn: sqlite3.Connection
) -> int:
    """
    Load URLs from pre-built text file (GitHub raw URL).
    
    Args:
        raw_url: GitHub raw URL to text file
        source: Source identifier
        conn: Database connection
    
    Returns:
        Number of URLs inserted
    """
    log = ScraperLogAdapter(logger, {"source": source, "url": raw_url, "status": 0})
    log.info("Loading pre-built URL list")
    
    rows = []
    total_inserted = 0
    
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(raw_url, timeout=60) as response:
                if response.status != 200:
                    log.error(f"Failed to fetch URL list: HTTP {response.status}")
                    return 0
                
                # Stream response line by line
                async for line in response.content:
                    url = line.decode("utf-8", errors="ignore").strip()
                    
                    if not url or not url.startswith("http"):
                        continue
                    
                    # Basic validation
                    if len(url) > 500:
                        continue
                    
                    # Date filtering from URL path
                    # Pattern: /YYYY/MM/DD/ or /YYYY-MM-DD
                    date_match = re.search(r'/(\d{4})[/-](\d{2})[/-](\d{2})', url)
                    if date_match:
                        year = int(date_match.group(1))
                        if year < 2011 or year > 2026:
                            continue
                    
                    rows.append((source, url, "pending"))
                    
                    # Batch insert
                    if len(rows) >= config.BATCH_SIZE:
                        loop = asyncio.get_event_loop()
                        inserted = await loop.run_in_executor(
                            None,
                            lambda r=rows.copy(): bulk_insert_urls(r)
                        )
                        total_inserted += inserted
                        rows = []
    
    except Exception as e:
        log.error(f"Failed to load URL list: {e}")
    
    # Insert remaining
    if rows:
        loop = asyncio.get_event_loop()
        inserted = await loop.run_in_executor(
            None,
            lambda r=rows.copy(): bulk_insert_urls(r)
        )
        total_inserted += inserted
    
    log.info(f"Loaded {total_inserted} new URLs")
    return total_inserted

# bulk_insert_urls_sync removed - use bulk_insert_urls instead

async def load_urls_from_sitemap_xml(
    sitemap_url: str,
    source: str,
    conn: sqlite3.Connection
) -> int:
    """
    Load URLs from XML sitemap.
    
    Args:
        sitemap_url: Sitemap URL
        source: Source identifier
        conn: Database connection
    
    Returns:
        Number of URLs inserted
    """
    log = ScraperLogAdapter(logger, {"source": source, "url": sitemap_url, "status": 0})
    log.info("Parsing sitemap")
    
    rows = []
    total_inserted = 0
    
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(sitemap_url, timeout=60) as response:
                if response.status != 200:
                    log.error(f"Failed to fetch sitemap: HTTP {response.status}")
                    return 0
                
                xml_content = await response.text()
                
                # Parse with lxml
                from lxml import etree
                root = etree.fromstring(xml_content.encode("utf-8"))
                
                # Check if sitemap index
                tag = etree.QName(root).localname if isinstance(root.tag, str) else root.tag
                if "sitemapindex" in tag:
                    # Recurse into sub-sitemaps
                    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
                    for loc in root.xpath("//sm:loc/text()", namespaces=ns):
                        # For Reuters, filter by year in URL
                        if source == "reuters":
                            year_match = re.search(r'/(\d{4})/', loc)
                            if year_match:
                                year = int(year_match.group(1))
                                if year < 2011 or year > 2026:
                                    continue
                        
                        count = await load_urls_from_sitemap_xml(loc, source, conn)
                        total_inserted += count
                
                elif "urlset" in tag:
                    # Extract URLs
                    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
                    for url_elem in root.xpath("//sm:url", namespaces=ns):
                        loc = url_elem.xpath("./sm:loc/text()", namespaces=ns)
                        if not loc:
                            continue
                        
                        url = loc[0]
                        
                        # Reuters filtering
                        if source == "reuters":
                            if not any(pattern in url for pattern in config.REUTERS_URL_PATTERNS):
                                continue
                        
                        # Date filtering from lastmod
                        lastmod = url_elem.xpath("./sm:lastmod/text()", namespaces=ns)
                        if lastmod:
                            try:
                                dt = date_parser.parse(lastmod[0])
                                if dt.year < 2011 or dt.year > 2026:
                                    continue
                            except Exception:
                                pass
                        
                        rows.append((source, url, "pending"))
                        
                        if len(rows) >= config.BATCH_SIZE:
                            loop = asyncio.get_event_loop()
                            inserted = await loop.run_in_executor(
                                None,
                                lambda r=rows.copy(): bulk_insert_urls(r)
                            )
                            total_inserted += inserted
                            rows = []
    
    except Exception as e:
        log.error(f"Failed to parse sitemap: {e}")
    
    # Insert remaining
    if rows:
        loop = asyncio.get_event_loop()
        inserted = await loop.run_in_executor(
            None,
            lambda r=rows.copy(): bulk_insert_urls(r)
        )
        total_inserted += inserted
    
    log.info(f"Loaded {total_inserted} new URLs from sitemap")
    return total_inserted

# ============================================================================
# API Clients
# ============================================================================

async def fetch_newsapi_batch(
    keywords: List[str],
    conn: sqlite3.Connection,
    out_writers: Dict[str, Any]
) -> int:
    """
    Fetch articles from NewsAPI for gap-filling.
    
    Args:
        keywords: List of search keywords
        conn: Database connection
        out_writers: Output file writers
    
    Returns:
        Number of articles fetched
    """
    # Load API keys
    newsapi_keys = []
    for key, value in os.environ.items():
        if key.startswith("NEWSAPI_KEY_"):
            newsapi_keys.append(value)
    
    if not newsapi_keys:
        logger.warning("No NewsAPI keys found")
        return 0
    
    total_fetched = 0
    key_index = 0
    
    for keyword in keywords:
        # Rotate keys
        api_key = newsapi_keys[key_index % len(newsapi_keys)]
        key_index += 1
        
        params = {
            "q": keyword,
            "language": "ar,en",
            "from": config.DATE_FROM,
            "sortBy": "publishedAt",
            "apiKey": api_key,
            "pageSize": 100
        }
        
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    config.NEWSAPI_ENDPOINT,
                    params=params,
                    timeout=30
                ) as response:
                    if response.status != 200:
                        logger.warning(f"NewsAPI error: {response.status}")
                        continue
                    
                    data = await response.json()
                    
                    for article in data.get("articles", []):
                        record = {
                            "source": article.get("source", {}).get("name", "newsapi"),
                            "url": article.get("url"),
                            "title": article.get("title"),
                            "author": article.get("author"),
                            "publication_date": article.get("publishedAt"),
                            "article_content": article.get("content"),
                            "tags": None,
                            "category": None,
                            "breadcrumbs": None,
                            "subhead": None,
                            "summary": article.get("description"),
                            "wayback_snapshot": None,
                            "scraped_at": datetime.utcnow().isoformat() + "Z"
                        }
                        
                        # Write to output
                        source_key = record["source"].lower().replace(" ", "_")
                        if source_key in out_writers:
                            out_writers[source_key].write(
                                json.dumps(record, ensure_ascii=False) + "\n"
                            )
                        
                        total_fetched += 1
        
        except Exception as e:
            logger.error(f"NewsAPI fetch failed: {e}")
    
    return total_fetched

async def fetch_reuters_rapidapi(
    conn: sqlite3.Connection,
    out_writers: Dict[str, Any]
) -> int:
    """
    Fetch articles from Reuters RapidAPI for gap-filling.
    
    Args:
        conn: Database connection
        out_writers: Output file writers
    
    Returns:
        Number of articles fetched
    """
    rapidapi_key = os.getenv("RAPIDAPI_KEY")
    if not rapidapi_key:
        logger.warning("No RapidAPI key found")
        return 0
    
    headers = {
        "X-RapidAPI-Key": rapidapi_key,
        "X-RapidAPI-Host": config.RAPIDAPI_REUTERS_HOST
    }
    
    total_fetched = 0
    
    for topic in config.RAPIDAPI_REUTERS_TOPICS:
        url = f"https://{config.RAPIDAPI_REUTERS_HOST}/articles"
        params = {"topic": topic}
        
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    url,
                    headers=headers,
                    params=params,
                    timeout=30
                ) as response:
                    if response.status != 200:
                        logger.warning(f"RapidAPI error: {response.status}")
                        continue
                    
                    data = await response.json()
                    
                    for article in data.get("articles", []):
                        record = {
                            "source": "reuters",
                            "url": article.get("url"),
                            "title": article.get("headline"),
                            "author": None,
                            "publication_date": article.get("date"),
                            "article_content": article.get("body"),
                            "tags": None,
                            "category": None,
                            "breadcrumbs": None,
                            "subhead": None,
                            "summary": article.get("summary"),
                            "wayback_snapshot": None,
                            "scraped_at": datetime.utcnow().isoformat() + "Z"
                        }
                        
                        if "reuters" in out_writers:
                            out_writers["reuters"].write(
                                json.dumps(record, ensure_ascii=False) + "\n"
                            )
                        
                        total_fetched += 1
        
        except Exception as e:
            logger.error(f"RapidAPI fetch failed: {e}")
    
    return total_fetched

# ============================================================================
# Worker & Orchestrator
# ============================================================================

class JSONLWriter:
    """Thread-safe JSONL writer with periodic flushing."""
    
    def __init__(self, filepath: str):
        self.filepath = Path(filepath)
        self.filepath.parent.mkdir(parents=True, exist_ok=True)
        self.file = open(filepath, "a", encoding="utf-8")
        self.count = 0
        self.lock = asyncio.Lock()
    
    def write(self, line: str) -> None:
        """Write line to file."""
        self.file.write(line)
        self.count += 1
        
        if self.count % config.JSONL_FLUSH_EVERY == 0:
            self.file.flush()
    
    def close(self) -> None:
        """Close file handle."""
        self.file.flush()
        self.file.close()

async def process_url(
    url: str,
    source: str,
    session: aiohttp.ClientSession,
    conn: sqlite3.Connection,
    out_writers: Dict[str, JSONLWriter],
    domain_semaphores: Dict[str, asyncio.Semaphore],
    failed_urls_file: Any
) -> bool:
    """
    Process a single URL through the full extraction pipeline.
    
    Args:
        url: Target URL
        source: Source identifier
        session: aiohttp session
        conn: Database connection
        out_writers: Output writers
        domain_semaphores: Per-domain semaphores
        failed_urls_file: Open file handle for failed URLs
    
    Returns:
        True if extraction succeeded
    """
    log = ScraperLogAdapter(logger, {"source": source, "url": url, "status": 0})
    
    # Get domain semaphore
    domain = urlparse(url).netloc
    semaphore = domain_semaphores.get(domain, domain_semaphores.get("_default"))
    
    async with semaphore:
        # Rate limiting
        delay_range = config.DELAY_ARABNEWS if source == "arabnews" else config.DELAY_DEFAULT
        await asyncio.sleep(random.uniform(*delay_range))
        
        # Check Tor rotation
        if tor_manager.should_rotate():
            await tor_manager.rotate_circuit()
        
        tor_manager.increment_request()
        
        wayback_snapshot = None
        
        try:
            # Attempt fetch
            status, html = await fetch_with_retry(url, source, session)
            
            if not html:
                # Try Wayback
                snapshots = await query_cdx(url)
                if snapshots:
                    status, html = await fetch_wayback_snapshot(snapshots[0], source)
                    
                    if html:
                        wayback_snapshot = snapshots[0]['timestamp']
                        log.warning(f"WAYBACK | snapshot={wayback_snapshot}")
            
            if html:
                # Parse HTML
                soup = BeautifulSoup(html, "lxml")
                
                # Select extractor
                if "aljazeera" in source:
                    lang = "ar" if "arabic" in url or source.endswith("_ar") else "en"
                    data = extract_aljazeera(soup, url, lang)
                else:
                    data = extract_generic(soup, url, source)
                
                # Set wayback_snapshot field
                data["wayback_snapshot"] = wayback_snapshot
                
                # Validate date
                if not validate_date(data.get("publication_date")):
                    log.info("Date out of range, skipping")
                    loop = asyncio.get_event_loop()
                    await loop.run_in_executor(
                        None,
                        lambda: mark_failed(conn, url, status, "Date out of range")
                    )
                    return False
                
                # Write to output
                if source in out_writers:
                    out_writers[source].write(
                        json.dumps(data, ensure_ascii=False) + "\n"
                    )
                
                # Mark done
                wayback_used = 1 if wayback_snapshot else 0
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(
                    None,
                    lambda: mark_done(conn, url, status, wayback_used)
                )
                
                log.info(f"extracted {len(data.get('article_content', ''))} chars")
                return True
            
            else:
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(
                    None,
                    lambda: mark_failed(conn, url, status, "No content")
                )
                # Write to failed URLs file
                failed_urls_file.write(f"{url}\t{source}\t{status}\tNo content\n")
                failed_urls_file.flush()
                return False
        
        except PermanentError as e:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                lambda: mark_failed(conn, url, 0, str(e))
            )
            log.error(str(e))
            # Write to failed URLs file
            failed_urls_file.write(f"{url}\t{source}\t0\t{str(e)}\n")
            failed_urls_file.flush()
            return False
        
        except Exception as e:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                lambda: mark_failed(conn, url, 0, str(e))
            )
            log.error(str(e))
            # Write to failed URLs file
            failed_urls_file.write(f"{url}\t{source}\t0\t{str(e)}\n")
            failed_urls_file.flush()
            return False

async def main(test_mode: bool = False) -> None:
    """
    Main orchestrator for the scraper.
    
    Args:
        test_mode: If True, limit to 100 URLs per source
    """
    logger.info("=" * 70)
    logger.info("Middle East News Scraper Starting")
    logger.info("=" * 70)
    
    # Load environment variables
    from dotenv import load_dotenv
    load_dotenv()
    load_dotenv(".NEWSAPI")
    
    # Initialize resources
    conn = None
    session = None
    out_writers = {}
    failed_urls_file = None
    
    try:
        # Initialize database
        conn = init_db()
        
        # Initialize Tor
        tor_available = await tor_manager.initialize()
        if not tor_available:
            logger.warning("Running without Tor - reduced stealth capabilities")
        
        # Create Tor session
        if tor_available:
            connector = ProxyConnector.from_url(
                f"socks5://{config.TOR_SOCKS_HOST}:{config.TOR_SOCKS_PORT}"
            )
            session = aiohttp.ClientSession(connector=connector)
        else:
            session = aiohttp.ClientSession()
        
        # Load URLs
        logger.info("Loading URLs from pre-built lists...")
        tasks = []
        for source, url in config.PREBUILT_URL_SOURCES.items():
            tasks.append(load_urls_from_txt(url, source, conn))
        
        await asyncio.gather(*tasks)
        
        logger.info("Loading URLs from sitemaps...")
        tasks = []
        for source, url in config.SITEMAP_SOURCES.items():
            tasks.append(load_urls_from_sitemap_xml(url, source, conn))
        
        await asyncio.gather(*tasks)
        
        # Get stats
        stats = get_stats(conn)
        logger.info("URL loading complete:")
        for source, status_counts in stats.items():
            total = sum(status_counts.values())
            logger.info(f"  {source}: {total} URLs")
        
        # API gap-filling
        logger.info("Running API gap-filling...")
        
        # Open output files
        Path(config.OUTPUT_DIR).mkdir(parents=True, exist_ok=True)
        sources = [
            "aljazeera_ar", "aljazeera_en", "alarabiya_en",
            "arabnews", "bbc_arabic", "middleeasteye", "reuters"
        ]
        
        for source in sources:
            out_writers[source] = JSONLWriter(f"{config.OUTPUT_DIR}{source}.jsonl")
        
        # Open failed URLs file
        failed_urls_file = open("failed_urls.txt", "a", encoding="utf-8")
        
        # Fetch from APIs
        await fetch_newsapi_batch(config.NEWSAPI_KEYWORDS, conn, out_writers)
        await fetch_reuters_rapidapi(conn, out_writers)
        
        # Create domain semaphores
        domain_semaphores = {
            "_default": asyncio.Semaphore(config.DOMAIN_SEMAPHORE)
        }
        for source in sources:
            # Map source to domain
            domain_map = {
                "aljazeera_ar": "aljazeera.com",
                "aljazeera_en": "aljazeera.com",
                "alarabiya_en": "alarabiya.net",
                "arabnews": "arabnews.com",
                "bbc_arabic": "bbc.com",
                "middleeasteye": "middleeasteye.net",
                "reuters": "reuters.com"
            }
            domain = domain_map.get(source)
            if domain:
                domain_semaphores[domain] = asyncio.Semaphore(config.DOMAIN_SEMAPHORE)
        
        # Process URLs
        logger.info("Starting URL processing...")
        
        # Load pending URLs
        pending_urls = list(load_pending_urls(conn))
        
        if test_mode:
            # Limit to 100 per source
            source_counts = defaultdict(int)
            filtered_urls = []
            for url, source in pending_urls:
                if source_counts[source] < 100:
                    filtered_urls.append((url, source))
                    source_counts[source] += 1
            pending_urls = filtered_urls
            logger.info(f"Test mode: limited to {len(pending_urls)} URLs")
        
        # Create worker pool
        semaphore = asyncio.Semaphore(config.MAX_WORKERS)
        
        async def worker(url: str, source: str):
            async with semaphore:
                return await process_url(
                    url, source, session, conn, out_writers, domain_semaphores, failed_urls_file
                )
        
        # Setup signal handlers for graceful shutdown (Unix only)
        shutdown_event = asyncio.Event()
        
        def signal_handler():
            logger.info("Shutdown signal received")
            shutdown_event.set()
        
        # Only add signal handlers on Unix systems
        if sys.platform != 'win32':
            loop = asyncio.get_event_loop()
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(sig, signal_handler)
        
        # Run workers
        tasks = []
        for url, source in pending_urls:
            if shutdown_event.is_set():
                break
            tasks.append(worker(url, source))
        
        if tasks:
            results = await asyncio.gather(*tasks, return_exceptions=True)
        
        # Final stats
        stats = get_stats(conn)
        logger.info("=" * 70)
        logger.info("Scraping Complete")
        logger.info("=" * 70)
        
        for source, status_counts in stats.items():
            done = status_counts.get("done", 0)
            failed = status_counts.get("failed", 0)
            pending = status_counts.get("pending", 0)
            logger.info(f"{source}: done={done} failed={failed} pending={pending}")
    
    except KeyboardInterrupt:
        print("\nInterrupted by user")
    
    except Exception as e:
        print(f"\nFatal error: {e}")
        import traceback
        traceback.print_exc()
    
    finally:
        # Cleanup resources (use base logger, not ScraperLogAdapter)
        import logging
        base_logger = logging.getLogger(__name__)
        base_logger.info("Cleaning up resources...")
        
        if session:
            await session.close()
        
        for writer in out_writers.values():
            writer.close()
        
        if failed_urls_file:
            failed_urls_file.close()
        
        if conn:
            conn.close()
        
        base_logger.info("Cleanup complete")

# ============================================================================
# Entry Point
# ============================================================================

if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="Middle East News Scraper")
    parser.add_argument("--test-mode", action="store_true", help="Limit to 100 URLs per source")
    args = parser.parse_args()
    
    asyncio.run(main(test_mode=args.test_mode))