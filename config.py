"""
Configuration constants for Argus News Scraper.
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

# v1.1 Scrapy-Inspired AutoThrottle
AUTOTHROTTLE_ENABLED = True
AUTOTHROTTLE_TARGET_CONCURRENCY = 1.0

# v1.1 Library Timeouts
SELENIUM_TIMEOUT = 20
CRAWL4AI_TIMEOUT = 30

# ============================================================================
# Date Filtering
# ============================================================================
DATE_FROM = "2008-01-01"  # Start of target date range (18-year window)
DATE_TO = "2026-12-31"  # End of target date range

# ============================================================================
# Link & Category Filtering
# ============================================================================
CATEGORY_BLACKLIST = [
    "sport", "sports", "entertainment", "art", "arts", "culture", 
    "lifestyle", "style", "life", "games", "gaming",
    "cooking", "health", "travel"
]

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

# ============================================================================
# PRIMARY URL SOURCES — Sitemaps (main discovery channel)
# ============================================================================
SITEMAP_SOURCES = {
    "aljazeera_en": "https://www.aljazeera.com/sitemap.xml",
    "aljazeera_ar": "https://www.aljazeera.net/sitemap.xml",
    "alarabiya_en": "https://english.alarabiya.net/sitemap.xml",
    "arabnews": "https://www.arabnews.com/sitemap.xml",
    "bbc_arabic": "https://www.bbc.com/arabic/sitemap.xml",
    "middleeasteye": "https://www.middleeasteye.net/sitemap.xml",
}

# ============================================================================
# RSS FEED SOURCES — Second discovery channel
# ============================================================================
RSS_SOURCES = {
    "aljazeera_en": [
        "https://www.aljazeera.com/xml/rss/all.xml",
        "https://www.aljazeera.com/xml/rss/all.xml?format=xml",
    ],
    "aljazeera_ar": [
        "https://www.aljazeera.net/aljazeerarss/a7730e48-23e5-4f32-a4f4-e57186ed9647",
    ],
    "alarabiya_en": [
        "https://english.alarabiya.net/tools/rss",
        "https://english.alarabiya.net/rss.xml",
    ],
    "arabnews": [
        "https://www.arabnews.com/rss.xml",
        "https://www.arabnews.com/taxonomy/term/469/feed",
    ],
    "bbc_arabic": [
        "https://feeds.bbci.co.uk/arabic/rss.xml",
        "https://feeds.bbci.co.uk/arabic/middleeast/rss.xml",
        "https://feeds.bbci.co.uk/arabic/worldnews/rss.xml",
    ],
    "middleeasteye": [
        "https://www.middleeasteye.net/rss",
        "https://www.middleeasteye.net/rss/news",
    ],
    "reuters": [
        "https://www.reuters.com/rssFeed/worldNews",
        "https://www.reuters.com/rssFeed/topNews",
    ],
}

# ============================================================================
# ARCHIVE / CATEGORY PAGE CRAWLING — Third discovery channel
# Crawl index pages to discover article URLs via link extraction
# ============================================================================
ARCHIVE_CRAWL_SOURCES = {
    "aljazeera_en": {
        "seed_urls": [
            "https://www.aljazeera.com/news/",
            "https://www.aljazeera.com/opinions/",
            "https://www.aljazeera.com/features/",
            "https://www.aljazeera.com/economy/",
            "https://www.aljazeera.com/politics/",
        ],
        "link_selector": "a[href]",
        "article_pattern": r"aljazeera\.com/(news|opinions|features|economy|politics)/\d{4}/",
        "max_pages": 30,
    },
    "aljazeera_ar": {
        "seed_urls": [
            "https://www.aljazeera.net/news/",
            "https://www.aljazeera.net/politics/",
            "https://www.aljazeera.net/ebusiness/",
        ],
        "link_selector": "a[href]",
        "article_pattern": r"aljazeera\.net/(news|politics|ebusiness)/\d{4}/",
        "max_pages": 30,
    },
    "alarabiya_en": {
        "seed_urls": [
            "https://english.alarabiya.net/News/middle-east",
            "https://english.alarabiya.net/News/gulf",
            "https://english.alarabiya.net/News/world",
            "https://english.alarabiya.net/business",
        ],
        "link_selector": "a[href]",
        "article_pattern": r"alarabiya\.net/\w+/\d{4}/\d{2}/\d{2}/",
        "max_pages": 30,
    },
    "arabnews": {
        "seed_urls": [
            "https://www.arabnews.com/middleeast",
            "https://www.arabnews.com/saudi-arabia",
            "https://www.arabnews.com/world",
        ],
        "link_selector": "a[href]",
        "article_pattern": r"arabnews\.com/node/\d+",
        "max_pages": 30,
    },
    "bbc_arabic": {
        "seed_urls": [
            "https://www.bbc.com/arabic",
            "https://www.bbc.com/arabic/topics/cjgn73g98rqt",
            "https://www.bbc.com/arabic/topics/c2dwqd1zr92t",
        ],
        "link_selector": "a[href]",
        "article_pattern": r"bbc\.com/arabic/(articles|world|middleeast|science|business)[\w/-]+",
        "max_pages": 20,
    },
    "middleeasteye": {
        "seed_urls": [
            "https://www.middleeasteye.net/news",
            "https://www.middleeasteye.net/opinion",
            "https://www.middleeasteye.net/discover",
        ],
        "link_selector": "a[href]",
        "article_pattern": r"middleeasteye\.net/(news|opinion|discover)/.+",
        "max_pages": 400,
    },
    "reuters": {
        "seed_urls": [
            "https://www.reuters.com/world/middle-east/",
        ],
        "link_selector": "a[href]",
        "article_pattern": r"reuters\.com/world/middle-east/[\w-]+-\d{4}-\d{2}-\d{2}",
        "max_pages": 150,
    },
}

# ============================================================================
# LINK HARVESTING — Passive discovery from pages we scrape
# Regex patterns to identify article URLs on each domain
# ============================================================================
LINK_HARVEST_PATTERNS = {
    "aljazeera.com": r"/(news|opinions|features|economy|politics)/\d{4}/\d{1,2}/\d{1,2}/",
    "aljazeera.net": r"/(news|politics|ebusiness|opinions)/\d{4}/\d{1,2}/\d{1,2}/",
    "alarabiya.net": r"/\w+/\d{4}/\d{2}/\d{2}/",
    "arabnews.com": r"/node/\d+",
    "bbc.com": r"/arabic/(articles|world|middleeast|business|science)[\w/-]+",
    "middleeasteye.net": r"/(news|opinion|discover)/[\w/-]+",
    "reuters.com": r"/world/middle-east/[\w-]+",
}

# ============================================================================
# GAP-FILL URL SOURCES — Pre-built GitHub lists (LAST priority)
# ============================================================================
PREBUILT_URL_SOURCES = {
    "alarabiya_en": "https://raw.githubusercontent.com/HussamHallak/1-5-million-Arabic-and-English-news-stories-urls-dataset/refs/heads/main/Dataset/alarabiya_sitemap_links_set.txt",
    "aljazeera_ar": "https://raw.githubusercontent.com/HussamHallak/1-5-million-Arabic-and-English-news-stories-urls-dataset/refs/heads/main/Dataset/aljazeera_Arabic_sitemap_links_set.txt",
    "aljazeera_en": "https://raw.githubusercontent.com/HussamHallak/1-5-million-Arabic-and-English-news-stories-urls-dataset/refs/heads/main/Dataset/aljazeera_English_sitemap_links_set.txt",
    "arabnews": "https://raw.githubusercontent.com/HussamHallak/1-5-million-Arabic-and-English-news-stories-urls-dataset/refs/heads/main/Dataset/arabnews_sitemap_links_set.txt",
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
    "aljazeera_ar": "https://www.aljazeera.net/",
    "aljazeera_en": "https://www.aljazeera.com/",
    "alarabiya_en": "https://english.alarabiya.net/",
    "arabnews": "https://www.arabnews.com/",
    "bbc_arabic": "https://www.bbc.com/arabic",
    "middleeasteye": "https://www.middleeasteye.net/",
    "reuters": "https://www.reuters.com/",
}

# ============================================================================
# API Configuration — Gap-filling
# ============================================================================
NEWSAPI_ENDPOINT = "https://newsapi.org/v2/everything"
NEWSAPI_KEYWORDS = ["Middle East", "Arab", "Reuters", "BBC Arabic", "Gaza", "Israel"]
NEWSAPI_MAX_REQUESTS_PER_DAY = 100  # Per key

RAPIDAPI_REUTERS_HOST = "reuters-business-and-financial-news.p.rapidapi.com"
RAPIDAPI_REUTERS_TOPICS = ["world", "middle-east", "politics"]

# ============================================================================
# OpenRouter AI Configuration — Extraction enhancement
# ============================================================================
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODEL = "google/gemma-4-26b-a4b-it:free"
OPENROUTER_TIMEOUT = 30  # seconds
OPENROUTER_MAX_TOKENS = 2048
OPENROUTER_MAX_INPUT_CHARS = 4000  # truncate HTML sent to AI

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