"""
Configuration constants for Middle East news scraper.
All tunable parameters are defined here for easy adjustment.
"""

# ============================================================================
# Concurrency & Worker Settings
# ============================================================================
MAX_WORKERS = 8  # Global asyncio worker slots
DOMAIN_SEMAPHORE = 3  # Max concurrent requests per domain

# ============================================================================
# Tor & Anti-Detection Settings
# ============================================================================
TOR_SOCKS_HOST = "127.0.0.1"
TOR_SOCKS_PORT = 9050
TOR_CONTROL_PORT = 9051
TOR_ROTATE_EVERY_N = 15  # Requests between NEWNYM signals (±5 jitter)
TOR_ROTATE_EVERY_SEC = 300  # Wall-clock fallback (5 minutes)
POST_NEWNYM_WAIT = 3.0  # Seconds to pause after NEWNYM (circuit build time)

# ============================================================================
# Rate Limiting & Backoff
# ============================================================================
DELAY_DEFAULT = (1.5, 4.5)  # (min, max) seconds, uniform random
DELAY_ARABNEWS = (4.0, 8.0)  # Arab News has aggressive bot detection
BACKOFF_SCHEDULE = [2, 4, 8]  # Exponential backoff for 5xx errors (seconds)

# ============================================================================
# Date Filtering
# ============================================================================
DATE_FROM = "2011-01-01"  # Start of target date range
DATE_TO = "2026-12-31"  # End of target date range

# ============================================================================
# Database & Checkpointing
# ============================================================================
DB_PATH = "data/progress.db"
BATCH_SIZE = 10_000  # URLs per DB insert transaction

# ============================================================================
# Output & Logging
# ============================================================================
OUTPUT_DIR = "output/"
LOG_PATH = "logs/scraper.log"
LOG_MAX_BYTES = 10 * 1024 * 1024  # 10 MB per log file
LOG_BACKUP_COUNT = 5  # Number of rotating log backups
JSONL_FLUSH_EVERY = 100  # Records between file flushes

# ============================================================================
# Source-Specific Configuration
# ============================================================================
# Reuters URL patterns for Middle East filtering
REUTERS_URL_PATTERNS = [
    "/world/middle-east/",
    "/middle-east/",
    "/places/middle-east/",
]

# Pre-built URL list sources (GitHub raw URLs)
PREBUILT_URL_SOURCES = {
    "alarabiya_en": "https://raw.githubusercontent.com/HussamHallak/1-5-million-Arabic-and-English-news-stories-urls-dataset/refs/heads/main/Dataset/alarabiya_sitemap_links_set.txt",
    "aljazeera_ar": "https://raw.githubusercontent.com/HussamHallak/1-5-million-Arabic-and-English-news-stories-urls-dataset/refs/heads/main/Dataset/aljazeera_Arabic_sitemap_links_set.txt",
    "aljazeera_en": "https://raw.githubusercontent.com/HussamHallak/1-5-million-Arabic-and-English-news-stories-urls-dataset/refs/heads/main/Dataset/aljazeera_English_sitemap_links_set.txt",
    "arabnews": "https://raw.githubusercontent.com/HussamHallak/1-5-million-Arabic-and-English-news-stories-urls-dataset/refs/heads/main/Dataset/arabnews_sitemap_links_set.txt",
}

# Sitemap entry points for discovery
SITEMAP_SOURCES = {
    "aljazeera_en": "https://www.aljazeera.com/sitemap.xml",
    "alarabiya_en": "https://english.alarabiya.net/sitemap.xml",
    "arabnews": "https://www.arabnews.com/sitemap.xml",
    "bbc_arabic": "https://www.bbc.com/arabic/sitemap.xml",
    "middleeasteye": "https://www.middleeasteye.net/sitemap.xml",
    "reuters": "https://www.reuters.com/sitemap_index.xml",
}

# Site-specific Accept-Language headers
ACCEPT_LANGUAGE_MAP = {
    "aljazeera_ar": "ar,en-US;q=0.9,en;q=0.8",
    "aljazeera_en": "en-US,en;q=0.9",
    "alarabiya_en": "en-US,en;q=0.9",
    "arabnews": "en-US,en;q=0.9",
    "bbc_arabic": "ar,en-US;q=0.9,en;q=0.8",
    "middleeasteye": "en-US,en;q=0.9",
    "reuters": "en-US,en;q=0.9",
}

# Site-specific Referer headers (homepage)
REFERER_MAP = {
    "aljazeera_ar": "https://www.aljazeera.com/",
    "aljazeera_en": "https://www.aljazeera.com/",
    "alarabiya_en": "https://english.alarabiya.net/",
    "arabnews": "https://www.arabnews.com/",
    "bbc_arabic": "https://www.bbc.com/arabic",
    "middleeasteye": "https://www.middleeasteye.net/",
    "reuters": "https://www.reuters.com/",
}

# ============================================================================
# API Configuration
# ============================================================================
NEWSAPI_ENDPOINT = "https://newsapi.org/v2/everything"
NEWSAPI_KEYWORDS = ["Middle East", "Arab", "Reuters", "BBC Arabic", "Gaza", "Israel"]
NEWSAPI_MAX_REQUESTS_PER_DAY = 100  # Per key

RAPIDAPI_REUTERS_HOST = "reuters-business-and-financial-news.p.rapidapi.com"
RAPIDAPI_REUTERS_TOPICS = ["world", "middle-east", "politics"]

# ============================================================================
# Wayback Machine
# ============================================================================
WAYBACK_CDX_URL = "http://web.archive.org/cdx/search/cdx"
WAYBACK_SNAPSHOT_LIMIT = 5

# ============================================================================
# Browser Automation
# ============================================================================
BROWSER_TIMEOUT = 10  # Seconds to wait for page load
JS_DETECTION_PATTERNS = [
    "enable JavaScript",
    "JavaScript is disabled",
    "Please enable JavaScript",
    "noscript",
]