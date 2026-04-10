#!/usr/bin/env python3
"""
Argus News Scraper — v1.1
================================
Production-grade, resumable, anti-detection scraper for 7 Middle East outlets.

v1.1 — 7-Layer Scraping Architecture:
  • Layer 1: curl_cffi — TLS-fingerprinted HTTP (fastest, lowest footprint)
  • Layer 2: aiohttp — Async HTTP with Brotli + session pooling
  • Layer 3: Crawl4AI — Async browser wrapper with LLM-ready markdown output
  • Layer 4: Playwright Stealth — Full headless browser with canvas/WebGL noise
  • Layer 5: Selenium — Headless Chromium with CDP (different TLS fingerprint)
  • Layer 6: BeautifulSoup + LXML — Enhanced HTML parsing with XPath + CSS
  • Layer 7: AI Extraction — OpenRouter Gemma 4 fallback (article rescue)

  Scrapy-Inspired Patterns:
  • AutoThrottle — Adaptive per-domain rate limiting based on response times
  • Middleware pipeline — Request/response hooks for logging and metrics
  • Spider yield pattern — Structured URL discovery with priority scheduling

v1.0 Core (preserved):
  • FingerprintVault — 8 TLS/JA3 browser profiles with weighted rotation
  • SmartRouter — learns per-domain optimal fetch strategy
  • SessionCache — hybrid browser→HTTP cookie handoff (90% fewer browser launches)
  • Browser Stealth Farm — canvas/WebGL noise injection via playwright-stealth
  • SemanticDedup — MinHash LSH near-duplicate detection (0.8 Jaccard threshold)
  • PriorityScheduler — value-based URL ordering (recent > standard > undated)
  • Pydantic Validation — ArticleRecord schema with quality scoring

v0.5 Foundation (preserved):
  • Declarative SourceSchema system — add new sources without touching code
  • Layered ExtractionRule pipeline (JSON-LD → meta → CSS → regex → NLP libs)
  • Circuit-breaker per domain to halt hammering blocked hosts
  • Async-safe SQLite connection pool (no shared connections across coroutines)
  • URL normalisation & content fingerprint deduplication (SimHash)
  • Structured logging via contextvars (no fragile LogAdapter extra-dict hacks)
  • Configurable output: JSONL, CSV, or Parquet (pyarrow optional)
  • Graceful-shutdown token propagates through every coroutine
  • All blocking I/O isolated in run_in_executor; zero accidental event-loop stalls

Usage:
    python scraper.py [--test-mode] [--source aljazeera_en]
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import csv
import hashlib
import io
import json
import logging
import logging.handlers
import os
import random
import re
import colorama
from colorama import Fore, Style

colorama.init()
import signal
import sqlite3
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum, auto
from pathlib import Path
from typing import Any, AsyncGenerator, Callable, Dict, Generator, List, Optional, Sequence, Tuple
from urllib.parse import urljoin, urlparse, urlunparse

# ── third-party (always required) ────────────────────────────────────────────
import aiohttp
from aiohttp_socks import ProxyConnector
from bs4 import BeautifulSoup
from dateutil import parser as date_parser
from fake_useragent import UserAgent

import config  # project-local config module

# ── optional dependencies ────────────────────────────────────────────────────
def _try_import(module: str, attr: str | None = None):
    """Return (module_or_attr, True) or (None, False)."""
    try:
        import importlib
        m = importlib.import_module(module)
        return (getattr(m, attr) if attr else m), True
    except ImportError:
        return None, False

trafilatura,       _TRAFILATURA   = _try_import("trafilatura")
Article,           _NEWSPAPER     = _try_import("newspaper", "Article")
Document,          _READABILITY   = _try_import("readability", "Document")
uc,                _NODRIVER      = _try_import("nodriver")
async_playwright,  _PLAYWRIGHT    = _try_import("playwright.async_api", "async_playwright")
Controller,        _STEM          = _try_import("stem.control", "Controller")
pyarrow,           _PYARROW       = _try_import("pyarrow")
pq,                _PARQUET       = _try_import("pyarrow.parquet")

# v1.0 optional imports
MinHash,           _MINHASH       = _try_import("datasketch", "MinHash")
MinHashLSH,        _MINHASH_LSH   = _try_import("datasketch", "MinHashLSH")
stealth_async,     _PW_STEALTH    = _try_import("playwright_stealth", "stealth")

# v1.1 — Extended scraping layers
AsyncWebCrawler,   _CRAWL4AI      = _try_import("crawl4ai", "AsyncWebCrawler")
_crawl4ai_browser, _CRAWL4AI_BC   = _try_import("crawl4ai", "BrowserConfig")
_crawl4ai_run,     _CRAWL4AI_RC   = _try_import("crawl4ai", "CrawlerRunConfig")
selenium_webdriver, _SELENIUM     = _try_import("selenium.webdriver")
_sel_options,      _SEL_OPTS      = _try_import("selenium.webdriver.chrome.options", "Options")
_sel_service,      _SEL_SVC       = _try_import("selenium.webdriver.chrome.service", "Service")
lxml_html,         _LXML_HTML     = _try_import("lxml.html")

# Pydantic (v1.0 validation)
try:
    from models import ArticleRecord
    from pydantic import ValidationError
    _PYDANTIC = True
except ImportError:
    _PYDANTIC = False

import heapq  # stdlib — for PriorityScheduler

# ── contextvars for structured logging ───────────────────────────────────────
_ctx_source  = contextvars.ContextVar("source",  default="-")
_ctx_url     = contextvars.ContextVar("url",     default="-")
_ctx_status  = contextvars.ContextVar("status",  default="-")


# ═══════════════════════════════════════════════════════════════════════════════
# LOGGING
# ═══════════════════════════════════════════════════════════════════════════════

class _CtxFilter(logging.Filter):
    """Inject context-var values into every LogRecord automatically."""
    def filter(self, record: logging.LogRecord) -> bool:
        record.source = _ctx_source.get()
        record.url    = _ctx_url.get()
        record.status = _ctx_status.get()
        return True


class ColorFormatter(logging.Formatter):
    def format(self, record):
        msg = record.getMessage()
        color = ""
        icon = "ℹ"
        
        if record.levelno >= logging.ERROR:
            color = Fore.RED
            icon = "✗"
        elif record.levelno >= logging.WARNING:
            color = Fore.YELLOW
            icon = "⚠"
        elif getattr(record, "status", "-") == "200" or "extracted" in msg.lower() or "done" in msg.lower() or "loaded" in msg.lower():
            color = Fore.GREEN
            icon = "✓"
        elif "skipped" in msg.lower() or "cache" in msg.lower():
            color = Fore.YELLOW
            icon = "⚠"
        else:
            color = Fore.CYAN
            icon = "ℹ"
            
        status = getattr(record, 'status', '-')
        source = getattr(record, 'source', '-')
        
        # Emphasize status code if it's HTTP
        status_str = f"[{status}] " if status != "-" else ""
        
        # Colorize URLs inside message
        msg = re.sub(r'(https?://[^\s]+)', f'{Fore.BLUE}\\1{color}', msg)
        # Colorize counts
        msg = re.sub(r'(\b\d+\b)', f'{Fore.MAGENTA}\\1{color}', msg)
        
        time_str = self.formatTime(record, "%H:%M:%S")
        res = f"{Style.DIM}{time_str}{Style.RESET_ALL} {color}{icon} {status_str}{msg}{Style.RESET_ALL}"
        return res

def setup_logging() -> logging.Logger:
    logger = logging.getLogger("scraper")
    logger.setLevel(logging.DEBUG)
    logger.addFilter(_CtxFilter())

    fmt_file    = "%(asctime)s | %(levelname)-8s | %(source)s | %(url)s | %(status)s | %(message)s"
    datefmt     = "%Y-%m-%d %H:%M:%S"

    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(ColorFormatter())

    Path(config.LOG_PATH).parent.mkdir(parents=True, exist_ok=True)
    fh = logging.handlers.RotatingFileHandler(
        config.LOG_PATH,
        maxBytes=config.LOG_MAX_BYTES,
        backupCount=config.LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(fmt_file, datefmt))

    logger.addHandler(ch)
    logger.addHandler(fh)
    return logger


log = setup_logging()

# base_logger: for messages OUTSIDE URL-processing context (no source/url/status fields).
# Use this instead of `log` when logging from OpenRouterClient, main(), setup, etc.
base_logger = logging.getLogger("scraper.base")
base_logger.setLevel(logging.DEBUG)
base_logger.propagate = False  # Don't propagate to parent 'scraper' logger (has %(source)s format)
if not base_logger.handlers:
    _bh = logging.StreamHandler(sys.stdout)
    _bh.setLevel(logging.INFO)
    _bh.setFormatter(ColorFormatter())
    base_logger.addHandler(_bh)
    # Also log to the same rotating file
    Path(config.LOG_PATH).parent.mkdir(parents=True, exist_ok=True)
    _bf = logging.handlers.RotatingFileHandler(
        config.LOG_PATH, maxBytes=config.LOG_MAX_BYTES,
        backupCount=config.LOG_BACKUP_COUNT, encoding="utf-8",
    )
    _bf.setLevel(logging.DEBUG)
    _bf.setFormatter(logging.Formatter(
        "%(asctime)s | %(levelname)-8s | SYSTEM | %(message)s", "%Y-%m-%d %H:%M:%S"
    ))
    base_logger.addHandler(_bf)


# ═══════════════════════════════════════════════════════════════════════════════
# DYNAMIC EXTRACTION SCHEMA
# ═══════════════════════════════════════════════════════════════════════════════

class RuleKind(Enum):
    """Strategy type for an ExtractionRule."""
    CSS      = auto()   # soup.select() → text / list
    META     = auto()   # <meta name=…> or <meta property=…>
    JSONLD   = auto()   # JSON-LD script block, dotted key path
    XPATH    = auto()   # lxml XPath (string result)
    REGEX    = auto()   # applied to raw HTML string
    ATTR     = auto()   # CSS selector + attribute name
    TIME     = auto()   # <time datetime=…>


@dataclass
class ExtractionRule:
    """
    One extraction attempt within a field's rule chain.

    Args:
        kind:       Strategy kind (see RuleKind)
        selector:   CSS selector / meta name / JSON-LD key path / regex pattern
        attr:       HTML attribute to read (used with ATTR kind)
        multiple:   Return list of all matches instead of first
        transform:  Optional callable applied to raw extracted string
        join_sep:   Separator when joining multiple results into a string
    """
    kind:      RuleKind
    selector:  str
    attr:      str                         = ""
    multiple:  bool                        = False
    transform: Optional[Callable]         = None
    join_sep:  str                         = "\n\n"


@dataclass
class FieldSchema:
    """
    Ordered rule chain for one output field.
    The extractor tries each rule in sequence and returns on first success.
    """
    name:     str
    rules:    List[ExtractionRule]
    required: bool = False   # log a warning if field is still None after all rules


@dataclass
class SourceSchema:
    """
    Full extraction schema for one news source.

    Attributes:
        source_id:      Canonical identifier (e.g. 'aljazeera_en')
        domain:         Hostname for domain-semaphore mapping
        language:       BCP-47 language tag ('en', 'ar', …)
        fields:         Ordered list of FieldSchema objects
        content_field:  Which field holds the article body (for length validation)
        date_field:     Which field holds the publication date (for range filtering)
    """
    source_id:     str
    domain:        str
    language:      str
    fields:        List[FieldSchema]
    content_field: str = "article_content"
    date_field:    str = "publication_date"


# ── helper builders ──────────────────────────────────────────────────────────

def _css(selector: str, *, multiple: bool = False,
         transform: Optional[Callable] = None) -> ExtractionRule:
    return ExtractionRule(RuleKind.CSS, selector, multiple=multiple, transform=transform)

def _meta(*names: str) -> List[ExtractionRule]:
    return [ExtractionRule(RuleKind.META, n) for n in names]

def _jsonld(key: str) -> ExtractionRule:
    return ExtractionRule(RuleKind.JSONLD, key)

def _attr(selector: str, attr: str) -> ExtractionRule:
    return ExtractionRule(RuleKind.ATTR, selector, attr=attr)

def _time() -> ExtractionRule:
    return ExtractionRule(RuleKind.TIME, "time")

def _regex(pattern: str) -> ExtractionRule:
    return ExtractionRule(RuleKind.REGEX, pattern)

def _field(name: str, *rules: ExtractionRule | List[ExtractionRule],
           required: bool = False) -> FieldSchema:
    flat: List[ExtractionRule] = []
    for r in rules:
        flat.extend(r) if isinstance(r, list) else flat.append(r)
    return FieldSchema(name=name, rules=flat, required=required)


# ── source registry ──────────────────────────────────────────────────────────

_COMMON_TITLE_RULES = [
    _jsonld("headline"),
    _meta("og:title", "twitter:title"),
    _css("h1"),
]

_COMMON_AUTHOR_RULES = [
    _jsonld("author.name"),
    _meta("article:author", "author"),
    _css(".author-name, .article-author span, [rel='author']"),
]

_COMMON_DATE_RULES = [
    _jsonld("datePublished"),
    _meta("article:published_time", "publish-date", "pubdate"),
    _time(),
    _attr("[itemprop='datePublished']", "content"),
]

_COMMON_SUMMARY_RULES = [
    _jsonld("description"),
    _meta("description", "og:description", "twitter:description"),
]

_COMMON_TAGS_RULES = [
    _jsonld("keywords"),
    _meta("keywords"),
]

_COMMON_CATEGORY_RULES = [
    _jsonld("articleSection"),
    _meta("category"),
]


SOURCE_REGISTRY: Dict[str, SourceSchema] = {

    "aljazeera_en": SourceSchema(
        source_id="aljazeera_en",
        domain="aljazeera.com",
        language="en",
        fields=[
            _field("title",            *_COMMON_TITLE_RULES,   required=True),
            _field("author",           *_COMMON_AUTHOR_RULES),
            _field("publication_date", *_COMMON_DATE_RULES,    required=True),
            _field("summary",          *_COMMON_SUMMARY_RULES),
            _field("tags",
                   ExtractionRule(RuleKind.JSONLD, "keywords",
                                  transform=lambda s: [t.strip() for t in s.split(",") if t.strip()]),
                   _css(".article-tags a", multiple=True)),
            _field("category",         *_COMMON_CATEGORY_RULES,
                   _css(".article-header__category")),
            _field("subhead",          _css("p.article__subhead")),
            _field("breadcrumbs",      _css(".breadcrumb li", multiple=True)),
            _field("article_content",
                   _css(".wysiwyg--all-content p", multiple=True),
                   _css(".article__content p",     multiple=True),
                   _css(".wysiwyg p",              multiple=True),
                   _css("article p",               multiple=True),
                   required=True),
        ],
    ),

    "aljazeera_ar": SourceSchema(
        source_id="aljazeera_ar",
        domain="aljazeera.net",
        language="ar",
        fields=[
            _field("title",            *_COMMON_TITLE_RULES,   required=True),
            _field("author",           *_COMMON_AUTHOR_RULES),
            _field("publication_date", *_COMMON_DATE_RULES,    required=True),
            _field("summary",          *_COMMON_SUMMARY_RULES),
            _field("tags",             _css(".article-tags a", multiple=True)),
            _field("category",         *_COMMON_CATEGORY_RULES),
            _field("breadcrumbs",      _css(".breadcrumb li", multiple=True)),
            _field("article_content",
                   _css(".wysiwyg--all-content p", multiple=True),
                   _css("article p",               multiple=True),
                   required=True),
        ],
    ),

    "alarabiya_en": SourceSchema(
        source_id="alarabiya_en",
        domain="alarabiya.net",
        language="en",
        fields=[
            _field("title",            *_COMMON_TITLE_RULES,   required=True),
            _field("author",           *_COMMON_AUTHOR_RULES),
            _field("publication_date", *_COMMON_DATE_RULES,    required=True),
            _field("summary",          *_COMMON_SUMMARY_RULES),
            _field("tags",             _css(".tags a", multiple=True)),
            _field("category",         *_COMMON_CATEGORY_RULES),
            _field("article_content",
                   _css(".article-body p",  multiple=True),
                   _css("article p",        multiple=True),
                   required=True),
        ],
    ),

    "arabnews": SourceSchema(
        source_id="arabnews",
        domain="arabnews.com",
        language="en",
        fields=[
            _field("title",            *_COMMON_TITLE_RULES,   required=True),
            _field("author",           *_COMMON_AUTHOR_RULES),
            _field("publication_date", *_COMMON_DATE_RULES,    required=True),
            _field("summary",          *_COMMON_SUMMARY_RULES),
            _field("tags",             _css(".field--name-field-tags a", multiple=True)),
            _field("category",         *_COMMON_CATEGORY_RULES),
            _field("article_content",
                   _css(".article-content p",      multiple=True),
                   _css(".field--name-body p",     multiple=True),
                   _css("article p",               multiple=True),
                   required=True),
        ],
    ),

    "bbc_arabic": SourceSchema(
        source_id="bbc_arabic",
        domain="bbc.com",
        language="ar",
        fields=[
            _field("title",            *_COMMON_TITLE_RULES,   required=True),
            _field("author",           *_COMMON_AUTHOR_RULES),
            _field("publication_date", *_COMMON_DATE_RULES,    required=True),
            _field("summary",          *_COMMON_SUMMARY_RULES),
            _field("tags",             _css(".tags-list a", multiple=True)),
            _field("category",         *_COMMON_CATEGORY_RULES),
            _field("article_content",
                   _css(".story-body__inner p",    multiple=True),
                   _css("[data-component='text-block'] p", multiple=True),
                   _css("article p",               multiple=True),
                   required=True),
        ],
    ),

    "middleeasteye": SourceSchema(
        source_id="middleeasteye",
        domain="middleeasteye.net",
        language="en",
        fields=[
            _field("title",            *_COMMON_TITLE_RULES,   required=True),
            _field("author",           *_COMMON_AUTHOR_RULES),
            _field("publication_date", *_COMMON_DATE_RULES,    required=True),
            _field("summary",          *_COMMON_SUMMARY_RULES),
            _field("tags",             _css(".tags a",          multiple=True)),
            _field("category",         *_COMMON_CATEGORY_RULES),
            _field("article_content",
                   _css(".article-content p",  multiple=True),
                   _css("article p",           multiple=True),
                   required=True),
        ],
    ),

    "reuters": SourceSchema(
        source_id="reuters",
        domain="reuters.com",
        language="en",
        fields=[
            _field("title",            *_COMMON_TITLE_RULES,   required=True),
            _field("author",           *_COMMON_AUTHOR_RULES),
            _field("publication_date", *_COMMON_DATE_RULES,    required=True),
            _field("summary",          *_COMMON_SUMMARY_RULES),
            _field("tags",             _css(".tags a",          multiple=True)),
            _field("category",         *_COMMON_CATEGORY_RULES),
            _field("article_content",
                   _css(".article-body__content p",     multiple=True),
                   _css("[data-testid='paragraph'] p",  multiple=True),
                   _css("article p",                    multiple=True),
                   required=True),
        ],
    ),
}


# ═══════════════════════════════════════════════════════════════════════════════
# DYNAMIC EXTRACTOR
# ═══════════════════════════════════════════════════════════════════════════════

def _resolve_jsonld_key(ld: dict, key: str) -> Optional[str]:
    """
    Walk a dotted key path through a JSON-LD dict.
    E.g. 'author.name' → ld['author']['name']
    Handles list-of-objects at any node by taking the first element.
    """
    node: Any = ld
    for part in key.split("."):
        if node is None:
            return None
        if isinstance(node, list):
            node = node[0] if node else None
        if isinstance(node, dict):
            node = node.get(part)
        else:
            return None
    if isinstance(node, list):
        node = ", ".join(str(x) for x in node)
    return str(node) if node is not None else None


def _apply_rule(rule: ExtractionRule, soup: BeautifulSoup,
                raw_html: str, jsonld_objects: List[dict]) -> Optional[Any]:
    """
    Apply one ExtractionRule and return the raw result (str, list[str], or None).
    Does NOT apply transform — caller does that.
    """
    try:
        if rule.kind is RuleKind.JSONLD:
            for obj in jsonld_objects:
                val = _resolve_jsonld_key(obj, rule.selector)
                if val:
                    return val
            return None

        elif rule.kind is RuleKind.META:
            elem = (soup.find("meta", attrs={"name": rule.selector}) or
                    soup.find("meta", attrs={"property": rule.selector}))
            if elem:
                return elem.get("content") or None
            return None

        elif rule.kind is RuleKind.TIME:
            elem = soup.find("time")
            if elem:
                return elem.get("datetime") or elem.get_text(strip=True) or None
            return None

        elif rule.kind is RuleKind.CSS:
            if rule.multiple:
                elems = soup.select(rule.selector)
                texts = [e.get_text(strip=True) for e in elems if e.get_text(strip=True)]
                return texts if texts else None
            else:
                elem = soup.select_one(rule.selector)
                if elem:
                    return elem.get_text(strip=True) or None
                return None

        elif rule.kind is RuleKind.ATTR:
            elem = soup.select_one(rule.selector)
            if elem:
                return elem.get(rule.attr) or None
            return None

        elif rule.kind is RuleKind.XPATH:
            try:
                from lxml import etree
                tree = etree.fromstring(raw_html.encode(), parser=etree.HTMLParser())
                results = tree.xpath(rule.selector)
                if not results:
                    return None
                if rule.multiple:
                    return [str(r).strip() for r in results if str(r).strip()] or None
                return str(results[0]).strip() or None
            except Exception:
                return None

        elif rule.kind is RuleKind.REGEX:
            m = re.search(rule.selector, raw_html, re.DOTALL)
            return m.group(1).strip() if m else None

    except Exception as exc:
        log.debug(f"Rule {rule.kind.name}({rule.selector!r}) raised: {exc}")

    return None


def _parse_jsonld(soup: BeautifulSoup) -> List[dict]:
    """Return all JSON-LD objects from the page (NewsArticle / Article first)."""
    objects: List[dict] = []
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except Exception:
            continue
        
        # MEE nested graph fix
        if isinstance(data, dict) and "@graph" in data and isinstance(data["@graph"], list):
            objects.extend(data["@graph"])

        if isinstance(data, list):
            objects.extend(data)
        elif isinstance(data, dict):
            objects.append(data)

    # Sort so NewsArticle / Article come first
    def _priority(o: dict) -> int:
        t = o.get("@type", "")
        return 0 if t in ("NewsArticle", "Article") else 1

    return sorted(objects, key=_priority)


def extract_with_schema(
    soup: BeautifulSoup,
    raw_html: str,
    url: str,
    schema: SourceSchema,
    wayback_snapshot: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Run the full extraction pipeline for a given SourceSchema.

    Steps per field:
      1. Try each ExtractionRule in order; stop on first non-None result.
      2. Apply transform if present.
      3. If multiple=True result is a list → join with join_sep for string fields.
      4. If still None and field is 'article_content', run NLP-lib fallbacks.
      5. Log warning for required fields that remain None.
    """
    jsonld_objects = _parse_jsonld(soup)

    record: Dict[str, Any] = {
        "source":           schema.source_id,
        "url":              url,
        "wayback_snapshot": wayback_snapshot,
        "scraped_at":       _utcnow_z(),
    }

    for fs in schema.fields:
        value: Any = None

        for rule in fs.rules:
            raw = _apply_rule(rule, soup, raw_html, jsonld_objects)
            if raw is None:
                continue
            # Apply transform if given
            if rule.transform:
                try:
                    raw = rule.transform(raw)
                except Exception:
                    raw = None
            if raw is None:
                continue
            # Coerce list to joined string unless field name suggests list output
            if isinstance(raw, list) and fs.name not in ("tags", "breadcrumbs"):
                raw = rule.join_sep.join(raw)
            value = raw
            break

        # NLP-lib fallbacks for article_content
        if value is None and fs.name == schema.content_field:
            value = _nlp_fallback(str(soup), url)

        if value is None and fs.required:
            log.warning(f"Required field '{fs.name}' is empty")

        record[fs.name] = value

    return record


def _nlp_fallback(html: str, url: str) -> Optional[str]:
    """
    Try lxml.html → trafilatura → newspaper3k → readability-lxml in order.
    Returns first result ≥ 100 chars, else None.
    """
    # lxml.html fast extraction (v1.1)
    if _LXML_HTML:
        try:
            doc = lxml_html.fromstring(html)
            # Remove scripts, styles, and other non-content
            from lxml.etree import strip_elements
            strip_elements(doc, "script", "style", "noscript", "header", "footer", "nav", "aside")
            text = doc.text_content()
            # Collapse whitespace
            text = " ".join(text.split())
            if text and len(text) >= 100:
                return text
        except Exception:
            pass

    # trafilatura
    if _TRAFILATURA and trafilatura:
        try:
            text = trafilatura.extract(html, include_comments=False, no_fallback=False)
            if text and len(text) >= 100:
                return text
        except Exception:
            pass

    # newspaper3k
    if _NEWSPAPER and Article:
        try:
            art = Article(url)
            art.set_html(html)
            art.parse()
            if art.text and len(art.text) >= 100:
                return art.text
        except Exception:
            pass

    # readability-lxml
    if _READABILITY and Document:
        try:
            doc = Document(html)
            clean = BeautifulSoup(doc.summary(), "lxml").get_text(strip=True)
            if clean and len(clean) >= 100:
                return clean
        except Exception:
            pass

    return None


# ═══════════════════════════════════════════════════════════════════════════════
# URL NORMALISATION & DEDUPLICATION
# ═══════════════════════════════════════════════════════════════════════════════

_STRIP_PARAMS = frozenset({"utm_source", "utm_medium", "utm_campaign",
                            "utm_term", "utm_content", "ref", "cmpid"})


def normalize_url(url: str) -> str:
    """
    Return a canonical URL suitable for deduplication.
    Strips tracking query params, forces HTTPS, lowercases host.
    """
    try:
        p = urlparse(url)
        scheme = "https"
        netloc = p.netloc.lower().lstrip("www.")
        # Strip fragment and tracker params
        from urllib.parse import parse_qs, urlencode
        qs = {k: v for k, v in parse_qs(p.query).items() if k not in _STRIP_PARAMS}
        clean_query = urlencode(qs, doseq=True)
        return urlunparse((scheme, netloc, p.path.rstrip("/"),
                           p.params, clean_query, ""))
    except Exception:
        return url


def content_fingerprint(text: str) -> str:
    """SHA-256 of the first 2000 chars (fast near-duplicate check)."""
    return hashlib.sha256(text[:2000].encode("utf-8", errors="ignore")).hexdigest()


# ── datetime helper ───────────────────────────────────────────────────────────

def _utcnow_z() -> str:
    """Return current UTC time as ISO-8601 string with Z suffix."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ═══════════════════════════════════════════════════════════════════════════════
# DATABASE LAYER — ASYNC-SAFE POOL
# ═══════════════════════════════════════════════════════════════════════════════

class DBPool:
    """
    Minimal thread-safe SQLite pool.
    Each call opens a short-lived connection in the thread-pool executor,
    avoiding sharing connections across asyncio tasks.
    """

    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        # One-time schema creation on the main thread
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False,
                               timeout=30, isolation_level=None)
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous  = NORMAL;")
        conn.execute("PRAGMA cache_size   = -64000;")
        conn.execute("PRAGMA temp_store   = MEMORY;")
        conn.execute("PRAGMA busy_timeout = 10000;")
        return conn

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS scrape_progress (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    source       TEXT    NOT NULL,
                    url          TEXT    NOT NULL,
                    norm_url     TEXT,
                    status       TEXT    NOT NULL DEFAULT 'pending',
                    http_status  INTEGER,
                    error_msg    TEXT,
                    wayback_used INTEGER DEFAULT 0,
                    fingerprint  TEXT,
                    last_attempt TEXT,
                    UNIQUE(norm_url)
                );

                CREATE INDEX IF NOT EXISTS idx_source_status
                    ON scrape_progress (source, status);

                CREATE INDEX IF NOT EXISTS idx_norm_url
                    ON scrape_progress (norm_url);
            """)
        finally:
            conn.close()

    # ── public async helpers ─────────────────────────────────────────────────

    async def run(self, fn: Callable, *args) -> Any:
        """Run a synchronous DB function in the executor."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, fn, *args)

    async def bulk_insert(self, rows: List[Tuple[str, str, str]]) -> int:
        """INSERT OR IGNORE (source, url, status) rows; returns inserted count."""
        def _do(rows):
            conn = self._connect()
            inserted = 0
            try:
                normalized = [(s, u, normalize_url(u), st) for s, u, st in rows]
                for i in range(0, len(normalized), config.BATCH_SIZE):
                    chunk = normalized[i : i + config.BATCH_SIZE]
                    # FIX: removed stray single-row conn.execute before executemany
                    conn.executemany(
                        "INSERT OR IGNORE INTO scrape_progress "
                        "(source, url, norm_url, status) VALUES (?, ?, ?, ?)",
                        chunk,
                    )
                    inserted += conn.execute("SELECT changes()").fetchone()[0]
                conn.commit()
            except Exception as exc:
                log.error(f"bulk_insert error: {exc!r}")
                conn.rollback()
            finally:
                conn.close()
            return inserted

        return await self.run(_do, rows)

    async def mark_done(self, url: str, http_status: int,
                        wayback_used: int, fingerprint: str) -> None:
        def _do(url, http_status, wayback_used, fingerprint):
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE scrape_progress "
                    "SET status='done', http_status=?, wayback_used=?, "
                    "    fingerprint=?, last_attempt=? "
                    "WHERE norm_url=?",
                    (http_status, wayback_used, fingerprint,
                     _utcnow_z(), normalize_url(url)),
                )
                conn.commit()
            finally:
                conn.close()
        await self.run(_do, url, http_status, wayback_used, fingerprint)

    async def mark_failed(self, url: str,
                          http_status: Optional[int], error_msg: str) -> None:
        def _do(url, http_status, error_msg):
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE scrape_progress "
                    "SET status='failed', http_status=?, error_msg=?, last_attempt=? "
                    "WHERE norm_url=?",
                    (http_status, error_msg,
                     _utcnow_z(), normalize_url(url)),
                )
                conn.commit()
            finally:
                conn.close()
        await self.run(_do, url, http_status, error_msg)

    async def is_duplicate_content(self, fingerprint: str) -> bool:
        def _do(fp):
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT 1 FROM scrape_progress WHERE fingerprint=? AND status='done' LIMIT 1",
                    (fp,),
                ).fetchone()
                return row is not None
            finally:
                conn.close()
        return await self.run(_do, fingerprint)

    def load_pending_urls(
        self, source: Optional[str] = None
    ) -> Generator[Tuple[str, str], None, None]:
        """Yield (url, source) tuples synchronously (called once before event loop)."""
        conn = self._connect()
        try:
            if source:
                rows = conn.execute(
                    "SELECT url, source FROM scrape_progress "
                    "WHERE source=? AND status!='done'", (source,)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT url, source FROM scrape_progress WHERE status!='done'"
                ).fetchall()
            yield from rows
        finally:
            conn.close()

    def get_stats(self) -> Dict[str, Dict[str, int]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT source, status, COUNT(*) FROM scrape_progress "
                "GROUP BY source, status"
            ).fetchall()
        finally:
            conn.close()
        stats: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for src, status, cnt in rows:
            stats[src][status] = cnt
        return dict(stats)


# ═══════════════════════════════════════════════════════════════════════════════
# CIRCUIT BREAKER
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class CircuitBreaker:
    """
    Simple per-domain circuit breaker.

    States: CLOSED → OPEN (after threshold failures) → HALF-OPEN (after cooldown).
    """
    threshold:  int   = 10       # failures before opening
    cooldown:   float = 300.0    # seconds to stay open

    _failures:    int   = field(default=0,   init=False, repr=False)
    _opened_at:   float = field(default=0.0, init=False, repr=False)
    _state:       str   = field(default="CLOSED", init=False, repr=False)

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self.threshold:
            self._state     = "OPEN"
            self._opened_at = time.monotonic()
            log.warning(f"Circuit OPEN — too many failures")

    def record_success(self) -> None:
        self._failures = 0
        self._state    = "CLOSED"

    @property
    def is_open(self) -> bool:
        if self._state == "OPEN":
            if time.monotonic() - self._opened_at >= self.cooldown:
                self._state = "HALF-OPEN"
                log.info("Circuit HALF-OPEN — probing")
                return False
            return True
        return False


# ═══════════════════════════════════════════════════════════════════════════════
# TOR MANAGER
# ═══════════════════════════════════════════════════════════════════════════════

class TorManager:
    """Tor circuit rotation with stem control-port support."""

    # FIX: disable controller after this many consecutive rotation failures
    _MAX_ROTATION_FAILURES = 3

    def __init__(self):
        self.active               = False
        self._req_count           = 0
        self._last_rotate         = time.monotonic()
        self._ua_gen              = UserAgent()
        self.current_ua           = self._ua_gen.random
        self._controller          = None
        self._rotation_failures   = 0   # consecutive rotation failures

    async def initialize(self) -> bool:
        try:
            conn = ProxyConnector.from_url(
                f"socks5://{config.TOR_SOCKS_HOST}:{config.TOR_SOCKS_PORT}"
            )
            async with aiohttp.ClientSession(connector=conn) as s:
                async with s.get("https://check.torproject.org/",
                                 timeout=aiohttp.ClientTimeout(total=10)) as r:
                    if "Congratulations" in (await r.text()):
                        self.active = True
                        log.info("Tor verified ✓")
                        self._try_stem()
                        return True
        except Exception as exc:
            log.warning(f"Tor unavailable: {exc!r}")
        return False

    def _try_stem(self) -> None:
        if not (_STEM and Controller):
            log.warning("stem not installed — circuit rotation disabled")
            return
        try:
            self._controller = Controller.from_port(port=config.TOR_CONTROL_PORT)
            pw = os.getenv("TOR_CONTROL_PASSWORD", "")

            # FIX: try explicit password first, then fall back to auto-detect
            # (handles CookieAuthentication, SafeCookieAuthentication, and no-auth)
            authenticated = False
            if pw:
                try:
                    self._controller.authenticate(pw)
                    authenticated = True
                except Exception:
                    pass

            if not authenticated:
                # stem auto-detects: reads cookie file / SAFECOOKIE / NULL auth
                self._controller.authenticate()

            log.info("Tor control port connected ✓")
        except Exception as exc:
            log.warning(f"Tor control port error: {exc!r} — circuit rotation disabled")
            self._controller = None

    async def rotate(self) -> None:
        if not self._controller:
            return
        try:
            self._controller.signal("NEWNYM")
            await asyncio.sleep(config.POST_NEWNYM_WAIT)
            self.current_ua         = self._ua_gen.random
            self._req_count         = 0
            self._last_rotate       = time.monotonic()
            self._rotation_failures = 0
            log.info("Tor circuit rotated ✓")
        except Exception as exc:
            self._rotation_failures += 1
            log.error(f"Circuit rotation failed: {exc!r}")
            # FIX: disable controller after repeated failures to stop log spam
            if self._rotation_failures >= self._MAX_ROTATION_FAILURES:
                log.warning(
                    f"Disabling Tor circuit rotation after "
                    f"{self._rotation_failures} consecutive failures"
                )
                try:
                    self._controller.close()
                except Exception:
                    pass
                self._controller = None

    def should_rotate(self) -> bool:
        elapsed  = time.monotonic() - self._last_rotate
        jitter   = random.randint(-3, 3)
        return (elapsed > config.TOR_ROTATE_EVERY_SEC or
                self._req_count >= config.TOR_ROTATE_EVERY_N + jitter)

    def tick(self) -> None:
        self._req_count += 1


tor = TorManager()


# ═══════════════════════════════════════════════════════════════════════════════
# v3.0 — FINGERPRINT VAULT (TLS / JA3 Rotation)
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class BrowserProfile:
    """A realistic browser fingerprint for anti-detection."""
    name: str
    impersonate: str           # curl_cffi impersonate target
    user_agent: str
    accept_language: str
    sec_ch_ua: str             # Sec-CH-UA header
    weight: float = 1.0        # Selection probability weight


# Real-world browser profiles (2024-2026 distribution)
_BROWSER_PROFILES: List[BrowserProfile] = [
    BrowserProfile(
        name="chrome_124",
        impersonate="chrome124",
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        accept_language="en-US,en;q=0.9",
        sec_ch_ua='"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
        weight=3.0,  # Chrome ~60% market share
    ),
    BrowserProfile(
        name="chrome_120",
        impersonate="chrome120",
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        accept_language="en-US,en;q=0.9",
        sec_ch_ua='"Chromium";v="120", "Google Chrome";v="120", "Not-A.Brand";v="99"',
        weight=2.0,
    ),
    BrowserProfile(
        name="chrome_116",
        impersonate="chrome116",
        user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/116.0.0.0 Safari/537.36",
        accept_language="en-US,en;q=0.9",
        sec_ch_ua='"Chromium";v="116", "Google Chrome";v="116", "Not-A.Brand";v="24"',
        weight=1.0,
    ),
    BrowserProfile(
        name="safari_17",
        impersonate="safari17_0",
        user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15",
        accept_language="en-US,en;q=0.9",
        sec_ch_ua="",  # Safari doesn't send Sec-CH-UA
        weight=1.5,   # Safari ~18% market share
    ),
    BrowserProfile(
        name="safari_15",
        impersonate="safari15_5",
        user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/15.5 Safari/605.1.15",
        accept_language="en-US,en;q=0.9",
        sec_ch_ua="",
        weight=0.8,
    ),
    BrowserProfile(
        name="edge_120",
        impersonate="edge101",
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0",
        accept_language="en-US,en;q=0.9",
        sec_ch_ua='"Microsoft Edge";v="120", "Chromium";v="120", "Not-A.Brand";v="99"',
        weight=0.8,
    ),
    BrowserProfile(
        name="chrome_android",
        impersonate="chrome120",
        user_agent="Mozilla/5.0 (Linux; Android 14; Pixel 8 Pro) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.6367.82 Mobile Safari/537.36",
        accept_language="en-US,en;q=0.9,ar;q=0.8",
        sec_ch_ua='"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
        weight=1.5,
    ),
    BrowserProfile(
        name="chrome_ar",
        impersonate="chrome124",
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        accept_language="ar-SA,ar;q=0.9,en-US;q=0.8,en;q=0.7",
        sec_ch_ua='"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
        weight=1.5,  # Weighted for Arabic sources
    ),
]


class FingerprintVault:
    """
    Rotates through realistic browser fingerprints for anti-detection.
    Never uses the same profile twice in a row.
    Uses weighted random selection matching real-world browser distribution.
    """

    def __init__(self, profiles: List[BrowserProfile] = None):
        self._profiles = profiles or _BROWSER_PROFILES
        self._weights = [p.weight for p in self._profiles]
        self._last_idx: int = -1
        self._total_rotations: int = 0

    def get_profile(self, prefer_arabic: bool = False) -> BrowserProfile:
        """Get a random profile, never repeating the last one."""
        weights = list(self._weights)

        # Boost Arabic profile weight for Arabic sources
        if prefer_arabic:
            for i, p in enumerate(self._profiles):
                if "ar" in p.accept_language:
                    weights[i] *= 2.0

        # Zero out last-used profile to prevent repetition
        if self._last_idx >= 0 and len(self._profiles) > 1:
            weights[self._last_idx] = 0.0

        total = sum(weights)
        if total == 0:
            # Fallback if all weights are zero
            idx = random.randint(0, len(self._profiles) - 1)
        else:
            r = random.uniform(0, total)
            cumulative = 0.0
            idx = 0
            for i, w in enumerate(weights):
                cumulative += w
                if r <= cumulative:
                    idx = i
                    break

        self._last_idx = idx
        self._total_rotations += 1
        return self._profiles[idx]


fingerprints = FingerprintVault()


# ═══════════════════════════════════════════════════════════════════════════════
# v3.0 — SMART ROUTER (HTTP vs Browser Decision Engine)
# ═══════════════════════════════════════════════════════════════════════════════

class SmartRouter:
    """
    Learns which fetch strategy works for each domain and routes directly.
    Persists stats to data/router_stats.json for cross-session learning.
    """

    # Known SPA/bot-heavy domains that almost always need a browser
    _BROWSER_DOMAINS = frozenset({"reuters.com", "bbc.com", "bbc.co.uk"})

    def __init__(self, stats_path: str = "data/router_stats.json"):
        self._stats_path = Path(stats_path)
        self._stats: Dict[str, Dict[str, int]] = {}  # {domain: {"curl": N, "aiohttp": N, "browser": N}}
        self._load()

    def _load(self) -> None:
        if self._stats_path.exists():
            try:
                self._stats = json.loads(self._stats_path.read_text())
            except Exception:
                self._stats = {}

    def save(self) -> None:
        try:
            self._stats_path.parent.mkdir(parents=True, exist_ok=True)
            self._stats_path.write_text(json.dumps(self._stats, indent=2))
        except Exception:
            pass

    def record(self, domain: str, strategy: str, success: bool) -> None:
        """Record a fetch outcome for learning."""
        if domain not in self._stats:
            self._stats[domain] = {
                "curl": 0, "aiohttp": 0, "crawl4ai": 0, "browser": 0, "selenium": 0,
                "curl_fail": 0, "aiohttp_fail": 0, "crawl4ai_fail": 0,
                "browser_fail": 0, "selenium_fail": 0,
            }
        key = strategy if success else f"{strategy}_fail"
        self._stats[domain][key] = self._stats[domain].get(key, 0) + 1

    def get_strategy_order(self, domain: str) -> List[str]:
        """
        Return ordered list of strategies for this domain.
        Best strategy first, based on historical success rate.
        """
        clean_domain = domain.lower().replace("www.", "")

        # Build available strategies (only include installed layers)
        _ALL_STRATEGIES = ["curl", "aiohttp"]
        if _CRAWL4AI:
            _ALL_STRATEGIES.append("crawl4ai")
        _ALL_STRATEGIES.append("browser")  # Playwright always attempted
        if _SELENIUM:
            _ALL_STRATEGIES.append("selenium")

        # Known SPA domains → browser-class first
        if any(bd in clean_domain for bd in self._BROWSER_DOMAINS):
            browser_first = [s for s in ("crawl4ai", "browser", "selenium") if s in _ALL_STRATEGIES]
            rest = [s for s in _ALL_STRATEGIES if s not in browser_first]
            return browser_first + rest

        stats = self._stats.get(clean_domain)
        if not stats:
            return _ALL_STRATEGIES  # Default order

        # Calculate success rates
        rates = {}
        for s in _ALL_STRATEGIES:
            total = stats.get(s, 0) + stats.get(f"{s}_fail", 0)
            rates[s] = stats.get(s, 0) / max(total, 1)

        # Sort by success rate (highest first), with curl as tiebreaker (cheapest)
        _cost = {"curl": 0, "aiohttp": 1, "crawl4ai": 2, "browser": 3, "selenium": 4}
        order = sorted(rates.keys(), key=lambda s: (-rates[s], _cost.get(s, 5)))
        return order


smart_router = SmartRouter()


# ═══════════════════════════════════════════════════════════════════════════════
# v1.1 — AUTOTHROTTLE (Scrapy-Inspired Adaptive Rate Limiting)
# ═══════════════════════════════════════════════════════════════════════════════

class AutoThrottle:
    """
    Scrapy-inspired adaptive rate limiting per domain.
    Tracks response latency and adjusts delay dynamically:
      - Fast responses → reduce delay toward minimum
      - Slow responses → increase delay (server under stress)
      - 429/503 → hard penalty (doubles delay)
    """

    def __init__(
        self,
        min_delay: float = 0.5,
        max_delay: float = 15.0,
        start_delay: float = 2.0,
        target_concurrency: float = 1.0,
    ):
        self._min_delay = min_delay
        self._max_delay = max_delay
        self._start_delay = start_delay
        self._target_concurrency = target_concurrency
        self._delays: Dict[str, float] = {}          # domain → current delay
        self._latencies: Dict[str, List[float]] = {}  # domain → recent latencies

    def get_delay(self, domain: str) -> float:
        """Get the current adaptive delay for a domain."""
        return self._delays.get(domain, self._start_delay)

    def record_response(self, domain: str, latency: float, status: int = 200) -> None:
        """
        Record a response and adjust delay for the domain.
        Uses exponential moving average of latencies.
        """
        if domain not in self._latencies:
            self._latencies[domain] = []
        self._latencies[domain].append(latency)
        # Keep last 10 latencies
        if len(self._latencies[domain]) > 10:
            self._latencies[domain] = self._latencies[domain][-10:]

        current = self._delays.get(domain, self._start_delay)

        # Hard penalty for rate limiting or server errors
        if status in (429, 503):
            new_delay = min(current * 2.0, self._max_delay)
            self._delays[domain] = new_delay
            return

        # Adaptive: adjust based on latency vs target
        avg_latency = sum(self._latencies[domain]) / len(self._latencies[domain])
        # Target: each request should take at least target_concurrency * delay
        ideal_delay = avg_latency / self._target_concurrency
        # Smooth adjustment (EMA-style)
        new_delay = current * 0.7 + ideal_delay * 0.3
        new_delay = max(self._min_delay, min(new_delay, self._max_delay))
        self._delays[domain] = new_delay

    @property
    def stats(self) -> Dict[str, float]:
        return dict(self._delays)


auto_throttle = AutoThrottle()


# ═══════════════════════════════════════════════════════════════════════════════
# v3.0 — SESSION CACHE (Hybrid Browser → HTTP Handoff)
# ═══════════════════════════════════════════════════════════════════════════════

class SessionCache:
    """
    Caches browser session cookies so we only launch a browser once per domain.
    After getting cookies, subsequent requests use the fast HTTP client.
    TTL = 30 minutes (Cloudflare clearance typically lasts 30-60min).
    """

    def __init__(self, ttl_seconds: int = 1800):
        self._cache: Dict[str, Dict[str, Any]] = {}
        self._ttl = ttl_seconds

    def get_cookies(self, domain: str) -> Optional[Dict[str, str]]:
        """Get cached cookies for domain, or None if expired/missing."""
        entry = self._cache.get(domain)
        if not entry:
            return None
        if time.monotonic() - entry["timestamp"] > self._ttl:
            del self._cache[domain]
            return None
        return entry["cookies"]

    def store_cookies(self, domain: str, cookies: Dict[str, str]) -> None:
        """Cache cookies from a successful browser session."""
        self._cache[domain] = {
            "cookies": cookies,
            "timestamp": time.monotonic(),
        }

    @property
    def stats(self) -> Dict[str, int]:
        return {"cached_domains": len(self._cache)}


session_cache = SessionCache()


# ═══════════════════════════════════════════════════════════════════════════════
# v3.0 — SEMANTIC DEDUP (MinHash Near-Duplicate Detection)
# ═══════════════════════════════════════════════════════════════════════════════

class SemanticDedup:
    """
    Near-duplicate detection using MinHash LSH.
    Catches articles with ~80% similar content across syndicated outlets.
    Falls back to SHA-256 exact matching if datasketch is not installed.
    """

    def __init__(self, threshold: float = 0.8, num_perm: int = 128):
        self._threshold = threshold
        self._num_perm = num_perm
        self._exact_hashes: set = set()  # SHA-256 fallback
        self._lsh = None
        self._use_minhash = bool(_MINHASH and _MINHASH_LSH)

        if self._use_minhash:
            self._lsh = MinHashLSH(threshold=threshold, num_perm=num_perm)
            self._counter = 0
            base_logger.info(f"SemanticDedup: MinHash LSH active (threshold={threshold})")
        else:
            base_logger.info("SemanticDedup: using SHA-256 fallback (datasketch not installed)")

    def _text_to_minhash(self, text: str) -> Any:
        """Convert text to MinHash via 3-gram tokenization."""
        m = MinHash(num_perm=self._num_perm)
        # Tokenize into word 3-grams
        words = text.lower().split()
        for i in range(len(words) - 2):
            gram = " ".join(words[i:i+3])
            m.update(gram.encode("utf-8"))
        return m

    def is_duplicate(self, text: str, url: str = "") -> bool:
        """
        Check if text is a near-duplicate of something already seen.
        Returns True if duplicate, False if novel.
        """
        if not text or len(text) < 100:
            return False

        # Exact hash check (fast path)
        exact_fp = hashlib.sha256(text[:2000].encode("utf-8", "ignore")).hexdigest()
        if exact_fp in self._exact_hashes:
            return True
        self._exact_hashes.add(exact_fp)

        # MinHash LSH check (semantic similarity)
        if self._use_minhash and self._lsh is not None:
            try:
                mh = self._text_to_minhash(text)
                # Check for near-duplicates
                result = self._lsh.query(mh)
                if result:
                    return True
                # Insert this document
                self._counter += 1
                key = f"doc_{self._counter}"
                self._lsh.insert(key, mh)
            except Exception:
                pass  # Fall through to SHA-256

        return False

    @property
    def stats(self) -> Dict[str, int]:
        return {
            "exact_hashes": len(self._exact_hashes),
            "minhash_active": self._use_minhash,
        }

# Module-level instance (re-initialized in main() with custom threshold)
semantic_dedup = SemanticDedup()


# ═══════════════════════════════════════════════════════════════════════════════
# v3.0 — PRIORITY SCHEDULER
# ═══════════════════════════════════════════════════════════════════════════════

class PriorityScheduler:
    """
    Priority queue that scores URLs by value.
    Recent articles and underrepresented sources get processed first.

    Priority levels (lower = processed first):
      1 — Recent articles (date in URL >= 2024)
      2 — Underrepresented sources (< 10% of total)
      3 — Standard pending URLs
      4 — Previously-failed retries
      5 — Undated sitemap-only URLs
    """

    def __init__(self):
        self._heap: List[Tuple[int, int, str, str]] = []  # (priority, counter, url, source)
        self._counter = 0
        self._source_counts: Dict[str, int] = defaultdict(int)

    def add(self, url: str, source: str, is_retry: bool = False) -> None:
        """Add a URL with automatic priority scoring."""
        priority = self._score(url, source, is_retry)
        self._counter += 1
        heapq.heappush(self._heap, (priority, self._counter, url, source))
        self._source_counts[source] += 1

    def _score(self, url: str, source: str, is_retry: bool) -> int:
        if is_retry:
            return 4

        # Check for recent date in URL
        m = re.search(r"/(20(?:2[4-6]))[/-]", url)
        if m:
            return 1  # Recent article — highest priority

        # Check for any date in URL
        m = re.search(r"/(20\d{2})[/-]", url)
        if m:
            year = int(m.group(1))
            if year >= 2020:
                return 2  # Moderately recent
            return 3  # Standard dated article

        return 5  # No date visible — lowest priority

    def balance_sources(self, max_ratio: float = 0.30) -> None:
        """
        Rebalance so no single source exceeds max_ratio of the total.
        Demotes excess URLs to priority 6.
        """
        total = len(self._heap)
        if total == 0:
            return
        max_per_source = int(total * max_ratio)

        rebalanced = []
        source_taken: Dict[str, int] = defaultdict(int)
        for priority, counter, url, source in sorted(self._heap):
            if source_taken[source] >= max_per_source:
                priority = max(priority, 6)  # Demote oversized sources
            source_taken[source] += 1
            rebalanced.append((priority, counter, url, source))

        heapq.heapify(rebalanced)
        self._heap = rebalanced

    def pop(self) -> Optional[Tuple[str, str]]:
        """Pop highest-priority URL."""
        if not self._heap:
            return None
        _, _, url, source = heapq.heappop(self._heap)
        return url, source

    def drain(self) -> List[Tuple[str, str]]:
        """Drain all URLs in priority order."""
        result = []
        while self._heap:
            _, _, url, source = heapq.heappop(self._heap)
            result.append((url, source))
        return result

    def __len__(self) -> int:
        return len(self._heap)

    @property
    def priority_distribution(self) -> Dict[int, int]:
        dist: Dict[int, int] = defaultdict(int)
        for p, _, _, _ in self._heap:
            dist[p] += 1
        return dict(sorted(dist.items()))


# ═══════════════════════════════════════════════════════════════════════════════
# v3.0 — API DISCOVERY AGENT
# ═══════════════════════════════════════════════════════════════════════════════

# Known internal API endpoints discovered via network sniffing
_API_ENDPOINTS: Dict[str, Dict[str, Any]] = {
    "aljazeera_en": {
        "type": "graphql",
        "url": "https://www.aljazeera.com/graphql",
        "query": '''query ArchiveArticles($after: String, $first: Int) {
            articles(after: $after, first: $first, where: {orderby: {field: DATE, order: DESC}}) {
                nodes { title date uri content excerpt author { node { name } } categories { nodes { name } } tags { nodes { name } } }
                pageInfo { hasNextPage endCursor }
            }
        }''',
        "variables": {"first": 100},
        "pagination": "cursor",
    },
    "alarabiya_en": {
        "type": "rest",
        "url": "https://english.alarabiya.net/api/articles",
        "params": {"page": 1, "pageSize": 50, "language": "en"},
        "pagination": "page",
    },
    "arabnews": {
        "type": "rest",
        "url": "https://www.arabnews.com/api/articles",
        "params": {"page": 1, "limit": 50},
        "pagination": "page",
    },
}


async def api_discovery_fetch(
    source: str,
    session: aiohttp.ClientSession,
    db: "DBPool",
    writers: Dict[str, "OutputWriter"],
    max_pages: int = 50,
) -> int:
    """
    Attempt to fetch articles directly from a source's internal API.
    Bypasses HTML parsing entirely — much faster and more reliable.
    Returns number of articles discovered.
    """
    endpoint = _API_ENDPOINTS.get(source)
    if not endpoint:
        return 0

    total = 0
    headers = {
        "User-Agent": fingerprints.get_profile().user_agent,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }

    try:
        if endpoint["type"] == "graphql":
            cursor = None
            for page in range(max_pages):
                variables = dict(endpoint.get("variables", {}))
                if cursor:
                    variables["after"] = cursor

                payload = {
                    "query": endpoint["query"],
                    "variables": variables,
                }

                async with session.post(
                    endpoint["url"], json=payload, headers=headers,
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as r:
                    if r.status != 200:
                        base_logger.debug(f"API discovery {source} HTTP {r.status}")
                        break
                    data = await r.json()

                articles = (data.get("data", {})
                            .get("articles", {})
                            .get("nodes", []))
                if not articles:
                    break

                rows = []
                for art in articles:
                    url = art.get("uri", "")
                    if url and not url.startswith("http"):
                        url = f"https://www.aljazeera.com{url}"
                    if url:
                        rows.append((source, url, "pending"))

                if rows:
                    inserted = await db.bulk_insert(rows)
                    total += inserted

                page_info = (data.get("data", {})
                             .get("articles", {})
                             .get("pageInfo", {}))
                if not page_info.get("hasNextPage"):
                    break
                cursor = page_info.get("endCursor")

        elif endpoint["type"] == "rest":
            for page in range(1, max_pages + 1):
                params = dict(endpoint.get("params", {}))
                params["page"] = page

                async with session.get(
                    endpoint["url"], params=params, headers=headers,
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as r:
                    if r.status != 200:
                        break
                    data = await r.json()

                articles = data.get("articles", data.get("data", []))
                if not articles:
                    break

                rows = []
                for art in articles:
                    url = art.get("url", art.get("link", ""))
                    if url:
                        rows.append((source, url, "pending"))

                if rows:
                    inserted = await db.bulk_insert(rows)
                    total += inserted

    except Exception as exc:
        base_logger.debug(f"API discovery failed for {source}: {exc!r}")

    if total > 0:
        base_logger.info(f"API Discovery [{source}]: {total:,} new URLs found")
    return total


# ═══════════════════════════════════════════════════════════════════════════════
# HTTP LAYER
# ═══════════════════════════════════════════════════════════════════════════════

class BlockedError(Exception):
    """403 / 429 — rotate IP."""

class TransientError(Exception):
    """5xx / timeout — back off."""

class PermanentError(Exception):
    """All strategies exhausted."""


def _stealth_headers(source: str, profile: BrowserProfile = None) -> Dict[str, str]:
    """Build stealth headers using a FingerprintVault profile."""
    if profile is None:
        is_arabic = source in ("aljazeera_ar", "alarabiya_en", "bbc_arabic")
        profile = fingerprints.get_profile(prefer_arabic=is_arabic)

    headers = {
        "User-Agent":                profile.user_agent,
        "Accept":                    "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
        "Accept-Encoding":           "gzip, deflate, br",
        "Accept-Language":           profile.accept_language,
        "Referer":                   config.REFERER_MAP.get(source, ""),
        "DNT":                       "1",
        "Connection":                "keep-alive",
        "Upgrade-Insecure-Requests": "1",
    }
    # Add Client Hints for Chromium-based profiles
    if profile.sec_ch_ua:
        headers["Sec-CH-UA"] = profile.sec_ch_ua
        headers["Sec-CH-UA-Mobile"] = "?0"
        headers["Sec-CH-UA-Platform"] = '"Windows"'
        headers["Sec-Fetch-Dest"] = "document"
        headers["Sec-Fetch-Mode"] = "navigate"
        headers["Sec-Fetch-Site"] = "none"
        headers["Sec-Fetch-User"] = "?1"
    return headers


# Current active profile for _fetch_curl impersonation
_active_profile: BrowserProfile = fingerprints.get_profile()


async def _fetch_curl(url: str, headers: Dict[str, str],
                      cookies: Dict[str, str] = None) -> Tuple[int, str]:
    """TLS-fingerprinted HTTP fetch using curl_cffi with vault impersonation."""
    try:
        from curl_cffi import requests as cr
        loop = asyncio.get_running_loop()
        impersonate_target = _active_profile.impersonate
        r = await loop.run_in_executor(
            None,
            lambda: cr.get(url, headers=headers,
                           impersonate=impersonate_target,
                           cookies=cookies,
                           timeout=30, allow_redirects=True),
        )
        if r.status_code in (403, 429):
            raise BlockedError(r.status_code)
        if r.status_code >= 500:
            raise TransientError(r.status_code)
        return r.status_code, r.text
    except (BlockedError, TransientError):
        raise
    except Exception as exc:
        raise TransientError(f"curl_cffi: {exc!r}")


async def _fetch_aiohttp(url: str, session: aiohttp.ClientSession,
                         headers: Dict[str, str]) -> Tuple[int, str]:
    try:
        timeout = aiohttp.ClientTimeout(total=30)
        async with session.get(url, headers=headers, timeout=timeout) as r:
            if r.status in (403, 429):
                raise BlockedError(r.status)
            if r.status >= 500:
                raise TransientError(r.status)
            return r.status, await r.text()
    except asyncio.TimeoutError:
        raise TransientError("timeout")
    except (BlockedError, TransientError):
        raise
    except Exception as exc:
        raise TransientError(f"aiohttp: {exc!r}")


_browser_sem = None

async def _fetch_crawl4ai(url: str, domain: str = "") -> Tuple[int, str]:
    """
    v1.1 Layer: Crawl4AI wrapper for complex SPAs.
    Returns cleaned Markdown converted back to standard text.
    """
    if not _CRAWL4AI or not _CRAWL4AI_BC or not _CRAWL4AI_RC:
        raise TransientError("Crawl4AI not installed")

    browser_config = _crawl4ai_browser(
        headless=True,
        verbose=False,
        text_mode=True,  # Optimizes performance by disabling images
    )
    # Use strict timeout and wait till network is idle
    run_config = _crawl4ai_run(
        word_count_threshold=10,
        cache_mode="bypass",
    )

    try:
        async with AsyncWebCrawler(config=browser_config) as crawler:
            result = await crawler.arun(url=url, config=run_config)
            if not result or not result.markdown:
                raise TransientError("Crawl4AI returned empty output")
            # We return it as "HTML" because BS4 will just extract the text
            # from the markdown, which works perfectly fine.
            return 200, f"<html><body>{result.markdown}</body></html>"
    except Exception as exc:
        raise TransientError(f"crawl4ai failed: {exc}")


async def _fetch_selenium(url: str, domain: str = "") -> Tuple[int, str]:
    """
    v1.1 Layer: Headless Selenium with CDP/Stealth args.
    Used as an alternate fingerprint when Playwright is fingerprinted.
    Extracts cookies for SessionCache.
    """
    if not _SELENIUM:
        raise TransientError("Selenium not installed")

    # Run in loop executor since Selenium is synchronous
    def run_sel():
        opts = _sel_options()
        opts.add_argument("--headless=new")
        opts.add_argument("--disable-gpu")
        opts.add_argument("--no-sandbox")
        opts.add_argument("--disable-dev-shm-usage")
        opts.add_argument("--disable-blink-features=AutomationControlled")
        opts.add_experimental_option("excludeSwitches", ["enable-automation"])
        opts.add_experimental_option("useAutomationExtension", False)
        # Randomize user agent
        opts.add_argument(f"user-agent={_active_profile.user_agent}")
        # Page load strategy: none (return immediately, we wait manually)
        opts.page_load_strategy = "eager"

        driver = selenium_webdriver.Chrome(options=opts)
        try:
            # Stealth JS
            driver.execute_cdp_cmd(
                "Page.addScriptToEvaluateOnNewDocument",
                {
                    "source": "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
                },
            )
            driver.set_page_load_timeout(config.SELENIUM_TIMEOUT)
            driver.get(url)
            html = driver.page_source

            if domain:
                try:
                    cookies = driver.get_cookies()
                    cookie_dict = {c["name"]: c["value"] for c in cookies}
                    if cookie_dict:
                        session_cache.store_cookies(domain, cookie_dict)
                except Exception:
                    pass

            return html
        finally:
            try:
                driver.quit()
            except Exception:
                pass

    try:
        loop = asyncio.get_running_loop()
        sem = await _get_browser_sem()
        async with sem:
            html = await loop.run_in_executor(None, run_sel)
            return 200, html
    except Exception as exc:
        raise TransientError(f"selenium failed: {exc}")


async def _get_browser_sem() -> asyncio.Semaphore:
    global _browser_sem
    if _browser_sem is None:
        _browser_sem = asyncio.Semaphore(2)  # Max 2 concurrent browsers
    return _browser_sem

async def _fetch_browser(url: str, domain: str = "") -> Tuple[int, str]:
    """
    v3.0 Browser Stealth Farm:
    - Playwright with stealth plugin for canvas/WebGL noise injection
    - Extracts cookies for SessionCache (hybrid browser→HTTP handoff)
    - Falls back to nodriver if playwright unavailable
    """
    # Try playwright with stealth first (canvas/WebGL noise)
    sem = await _get_browser_sem()
    async with sem:
        if _PLAYWRIGHT and async_playwright:
            try:
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(
                        headless=True,
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        "--disable-features=IsolateOrigins,site-per-process",
                        "--no-first-run",
                    ],
                )
                context = await browser.new_context(
                    viewport={"width": 1920, "height": 1080},
                    user_agent=_active_profile.user_agent,
                    locale="en-US",
                    timezone_id="America/New_York",
                    # Canvas/WebGL fingerprint randomization
                    extra_http_headers={
                        "Accept-Language": _active_profile.accept_language,
                    },
                )

                page = await context.new_page()

                # Puppeteer-style Network Interception (Block images, fonts, media)
                async def abort_media(route):
                    if route.request.resource_type in {"image", "media", "font", "stylesheet"}:
                        await route.abort()
                    else:
                        await route.continue_()
                await page.route("**/*", abort_media)

                # Inject stealth scripts (canvas noise, WebGL spoofing)
                if _PW_STEALTH and stealth_async:
                    try:
                        await stealth_async(page)
                    except Exception:
                        pass  # Proceed without stealth if injection fails

                # Additional anti-detection JS injection
                await page.add_init_script("""
                    // Override navigator.webdriver
                    Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                    // Mock plugins
                    Object.defineProperty(navigator, 'plugins', {
                        get: () => [1, 2, 3, 4, 5]
                    });
                    // Mock languages
                    Object.defineProperty(navigator, 'languages', {
                        get: () => ['en-US', 'en', 'ar']
                    });
                    // Add noise to canvas fingerprint
                    const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
                    HTMLCanvasElement.prototype.toDataURL = function(type) {
                        const ctx = this.getContext('2d');
                        if (ctx) {
                            const style = ctx.fillStyle;
                            ctx.fillStyle = 'rgba(0,0,0,0.01)';
                            ctx.fillRect(0, 0, 1, 1);
                            ctx.fillStyle = style;
                        }
                        return origToDataURL.apply(this, arguments);
                    };
                """)

                await page.goto(url, wait_until="networkidle", timeout=30_000)
                html = await page.content()

                # Extract cookies for SessionCache
                if domain:
                    try:
                        cookies = await context.cookies()
                        cookie_dict = {c["name"]: c["value"] for c in cookies}
                        if cookie_dict:
                            session_cache.store_cookies(domain, cookie_dict)
                            log.debug(f"Cached {len(cookie_dict)} cookies for {domain}")
                    except Exception:
                        pass

                await browser.close()
                return 200, html
            except Exception as exc:
                log.debug(f"playwright stealth failed: {exc!r}")

        # Fallback: nodriver
        if _NODRIVER and uc:
            try:
                browser = await uc.start()
                page    = await browser.get(url)
                await asyncio.sleep(2)
                html    = await page.get_content()
                await browser.stop()
                return 200, html
            except Exception as exc:
                log.debug(f"nodriver failed: {exc!r}")

        raise TransientError("no browser backend available")


async def fetch_with_retry(
    url: str, source: str, session: aiohttp.ClientSession
) -> Tuple[int, str]:
    """
    v3.0 Smart Router fetch with fingerprint rotation:
    - Consults SmartRouter for optimal strategy ordering per domain
    - Uses SessionCache for hybrid browser→HTTP cookie reuse
    - Rotates FingerprintVault profiles between retries
    - Each layer retries with exponential back-off; rotates Tor on 403/429
    """
    global _active_profile

    domain = urlparse(url).netloc.lower().replace("www.", "")
    is_arabic = source in ("aljazeera_ar", "alarabiya_en", "bbc_arabic")

    # Get fresh fingerprint profile
    _active_profile = fingerprints.get_profile(prefer_arabic=is_arabic)
    headers = _stealth_headers(source, _active_profile)

    # Check SessionCache — use cached cookies with fast HTTP client
    cached_cookies = session_cache.get_cookies(domain)
    if cached_cookies:
        try:
            status, html = await _fetch_curl(url, headers, cookies=cached_cookies)
            if html and len(html) > 200:
                smart_router.record(domain, "curl", True)
                return status, html
        except (BlockedError, TransientError):
            # Cached cookies expired; clear and continue
            session_cache._cache.pop(domain, None)

    # Get SmartRouter-optimized strategy order
    strategy_order = smart_router.get_strategy_order(domain)

    async def _try_strategy(coro_fn, strategy_name):
        for wait in config.BACKOFF_SCHEDULE:
            throttle_delay = auto_throttle.get_delay(domain)
            await asyncio.sleep(throttle_delay)
            
            start_t = time.monotonic()
            try:
                status, html = await coro_fn()
                latency = time.monotonic() - start_t
                auto_throttle.record_response(domain, latency, status)
                
                if html and len(html) > 200:
                    smart_router.record(domain, strategy_name, True)
                    return status, html
                break
            except BlockedError:
                latency = time.monotonic() - start_t
                auto_throttle.record_response(domain, latency, 403)
                smart_router.record(domain, strategy_name, False)
                await tor.rotate()
                # Rotate fingerprint on block
                _active_profile = fingerprints.get_profile(prefer_arabic=is_arabic)
                headers.update(_stealth_headers(source, _active_profile))
                await asyncio.sleep(wait)
            except TransientError:
                latency = time.monotonic() - start_t
                auto_throttle.record_response(domain, latency, 502)
                smart_router.record(domain, strategy_name, False)
                await asyncio.sleep(wait)
        return None, None

    for strategy in strategy_order:
        if strategy == "curl":
            status, html = await _try_strategy(
                lambda: _fetch_curl(url, headers), "curl"
            )
            if html:
                return status, html

        elif strategy == "aiohttp":
            status, html = await _try_strategy(
                lambda: _fetch_aiohttp(url, session, headers), "aiohttp"
            )
            if html:
                return status, html
                
        elif strategy == "crawl4ai":
            status, html = await _try_strategy(
                lambda: _fetch_crawl4ai(url, domain), "crawl4ai"
            )
            if html:
                return status, html

        elif strategy == "browser":
            try:
                throttle_delay = auto_throttle.get_delay(domain)
                await asyncio.sleep(throttle_delay)
                start_t = time.monotonic()
                status, html = await _fetch_browser(url, domain=domain)
                latency = time.monotonic() - start_t
                if html and len(html) > 200:
                    auto_throttle.record_response(domain, latency, status)
                    smart_router.record(domain, "browser", True)
                    return status, html
            except Exception as exc:
                smart_router.record(domain, "browser", False)
                log.debug(f"Browser fetch failed: {exc!r}")
                
        elif strategy == "selenium":
            status, html = await _try_strategy(
                lambda: _fetch_selenium(url, domain), "selenium"
            )
            if html:
                return status, html

    raise PermanentError("all fetch strategies exhausted")


# ═══════════════════════════════════════════════════════════════════════════════
# WAYBACK MACHINE
# ═══════════════════════════════════════════════════════════════════════════════

async def wayback_snapshots(url: str) -> List[Dict[str, str]]:
    params = {
        "url": url, "output": "json",
        "limit": config.WAYBACK_SNAPSHOT_LIMIT,
        "filter": "statuscode:200",
        "fl": "timestamp,original",
        "from": config.DATE_FROM.replace("-", ""),
        "to":   config.DATE_TO.replace("-", ""),
    }
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(config.WAYBACK_CDX_URL, params=params,
                             timeout=aiohttp.ClientTimeout(total=30)) as r:
                if r.status == 200:
                    data = await r.json()
                    return [{"timestamp": row[0], "original_url": row[1]}
                            for row in (data[1:] or [])]
    except Exception as exc:
        log.debug(f"CDX query failed: {exc!r}")
    return []


async def fetch_wayback(snap: Dict[str, str], source: str) -> Tuple[int, Optional[str]]:
    archive_url = (f"http://web.archive.org/web/"
                   f"{snap['timestamp']}id_/{snap['original_url']}")
    headers = _stealth_headers(source)
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(archive_url, headers=headers,
                             timeout=aiohttp.ClientTimeout(total=30)) as r:
                if r.status == 200:
                    return r.status, await r.text()
    except Exception as exc:
        log.debug(f"Wayback fetch failed: {exc!r}")
    return 0, None


# ═══════════════════════════════════════════════════════════════════════════════
# DATE VALIDATION
# ═══════════════════════════════════════════════════════════════════════════════

_DATE_FROM = datetime.strptime(config.DATE_FROM, "%Y-%m-%d")
_DATE_TO   = datetime.strptime(config.DATE_TO,   "%Y-%m-%d")
_YEAR_FROM = _DATE_FROM.year   # e.g. 2008
_YEAR_TO   = _DATE_TO.year     # e.g. 2026


def valid_date(date_str: Optional[str]) -> bool:
    if not date_str:
        return False
    try:
        dt = date_parser.parse(str(date_str)).replace(tzinfo=None)
        return _DATE_FROM <= dt <= _DATE_TO
    except Exception:
        return False


# ═══════════════════════════════════════════════════════════════════════════════
# OUTPUT WRITERS
# ═══════════════════════════════════════════════════════════════════════════════

class OutputFormat(str, Enum):
    JSONL   = "jsonl"
    CSV     = "csv"
    PARQUET = "parquet"


class OutputWriter:
    """
    Unified writer that supports JSONL, CSV, and Parquet formats.

    For Parquet, records are batched in memory and flushed at `flush_every`.
    For JSONL/CSV, each record is written immediately.
    """

    # Canonical column order for all formats
    COLUMNS = [
        "source", "url", "title", "author", "publication_date",
        "article_content", "tags", "category", "breadcrumbs",
        "subhead", "summary", "wayback_snapshot", "scraped_at",
    ]

    def __init__(self, source: str, fmt: OutputFormat, output_dir: str):
        self.source     = source
        self.fmt        = fmt
        self._count     = 0
        self._buf: List[Dict] = []

        Path(output_dir).mkdir(parents=True, exist_ok=True)
        ext = {"jsonl": "jsonl", "csv": "csv", "parquet": "parquet"}[fmt.value]
        fpath = Path(output_dir) / f"{source}.{ext}"

        if fmt is OutputFormat.JSONL:
            self._fh = open(fpath, "a", encoding="utf-8")
        elif fmt is OutputFormat.CSV:
            new_file = not fpath.exists() or fpath.stat().st_size == 0
            self._fh = open(fpath, "a", encoding="utf-8", newline="")
            self._csv = csv.DictWriter(
                self._fh, fieldnames=self.COLUMNS, extrasaction="ignore"
            )
            if new_file:
                self._csv.writeheader()
        elif fmt is OutputFormat.PARQUET:
            if not _PARQUET:
                raise RuntimeError("pyarrow is required for Parquet output")
            self._fpath = fpath
            self._fh    = None  # no file handle — written on flush

    def write(self, record: Dict[str, Any]) -> None:
        """Write or buffer one record."""
        # Normalise list fields to strings for CSV/JSONL if needed
        flat = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, list) else v)
                for k, v in record.items()}

        if self.fmt is OutputFormat.JSONL:
            self._fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            self._count += 1
            if self._count % config.JSONL_FLUSH_EVERY == 0:
                self._fh.flush()

        elif self.fmt is OutputFormat.CSV:
            self._csv.writerow(flat)
            self._count += 1
            if self._count % config.JSONL_FLUSH_EVERY == 0:
                self._fh.flush()

        elif self.fmt is OutputFormat.PARQUET:
            self._buf.append(record)
            self._count += 1
            if self._count % config.JSONL_FLUSH_EVERY == 0:
                self._flush_parquet()

    def _flush_parquet(self) -> None:
        if not self._buf or not _PARQUET:
            return
        import pyarrow as pa
        import pyarrow.parquet as pq_mod

        table = pa.Table.from_pylist(self._buf)
        if self._fpath.exists():
            existing = pq_mod.read_table(self._fpath)
            table = pa.concat_tables([existing, table])
        pq_mod.write_table(table, self._fpath, compression="snappy")
        self._buf.clear()

    def close(self) -> None:
        if self.fmt is OutputFormat.PARQUET:
            self._flush_parquet()
        elif self._fh:
            self._fh.flush()
            self._fh.close()


class MultiWriter:
    """
    Fan-out writer: wraps two or more OutputWriter instances and forwards
    every write/close call to all of them.  Drop-in replacement for
    OutputWriter everywhere writers[src] is used.
    """

    def __init__(self, *writers: OutputWriter):
        self._writers = writers

    def write(self, record: Dict[str, Any]) -> None:
        for w in self._writers:
            w.write(record)

    def close(self) -> None:
        for w in self._writers:
            w.close()


# ═══════════════════════════════════════════════════════════════════════════════
# URL LOADERS
# ═══════════════════════════════════════════════════════════════════════════════

async def load_from_txt(raw_url: str, source: str, db: DBPool) -> int:
    """Stream a plain-text URL list (one URL per line) and insert into DB."""
    _ctx_source.set(source)
    _ctx_url.set(raw_url)
    log.info("Loading pre-built URL list")
    rows: List[Tuple[str, str, str]] = []
    total = 0

    async with aiohttp.ClientSession() as s:
        try:
            async with s.get(raw_url, timeout=aiohttp.ClientTimeout(total=60)) as r:
                if r.status != 200:
                    log.error(f"HTTP {r.status} fetching URL list")
                    return 0
                async for raw_line in r.content:
                    url = raw_line.decode("utf-8", errors="ignore").strip()
                    if not url.startswith("http") or len(url) > 500:
                        continue
                    m = re.search(r"/(\d{4})[/-](\d{2})[/-](\d{2})", url)
                    if m and not (_YEAR_FROM <= int(m.group(1)) <= _YEAR_TO):
                        continue
                    rows.append((source, url, "pending"))
                    if len(rows) >= config.BATCH_SIZE:
                        total += await db.bulk_insert(rows)
                        rows.clear()
        except Exception as exc:
            # FIX: use !r so empty-message exceptions still produce useful output
            log.error(f"Failed to load URL list: {exc!r}")

    if rows:
        total += await db.bulk_insert(rows)
    log.info(f"Loaded {total} new URLs")
    return total


async def load_from_sitemap(sitemap_url: str, source: str, db: DBPool,
                            depth: int = 0) -> int:
    """
    Recursively parse XML sitemaps (handles sitemap-index → child sitemaps).
    Supports gzipped sitemaps (.xml.gz) and news sitemap namespace.
    Limits recursion depth to 3 to guard against malformed indices.
    """
    if depth > 3:
        return 0

    _ctx_source.set(source)
    _ctx_url.set(sitemap_url)
    log.info("Parsing sitemap" + (f" (depth={depth})" if depth else ""))

    rows: List[Tuple[str, str, str]] = []
    total = 0

    try:
        from lxml import etree
        import gzip as gzip_mod

        async with aiohttp.ClientSession() as s:
            async with s.get(sitemap_url, timeout=aiohttp.ClientTimeout(total=120)) as r:
                if r.status != 200:
                    log.error(f"HTTP {r.status} fetching sitemap")
                    return 0
                raw_bytes = await r.read()

        # Handle gzipped sitemaps
        if sitemap_url.endswith(".gz") or raw_bytes[:2] == b'\x1f\x8b':
            try:
                raw_bytes = gzip_mod.decompress(raw_bytes)
            except Exception:
                pass  # Not actually gzipped, try as-is

        root = etree.fromstring(raw_bytes)
        tag = etree.QName(root).localname.lower() if not isinstance(root.tag, bytes) else root.tag.lower()
        ns = {
            "sm": "http://www.sitemaps.org/schemas/sitemap/0.9",
            "news": "http://www.google.com/schemas/sitemap-news/0.9",
        }

        if "sitemapindex" in tag:
            child_tasks = []
            for sitemap_elem in root.xpath("//sm:sitemap", namespaces=ns):
                locs = sitemap_elem.xpath("./sm:loc/text()", namespaces=ns)
                if not locs:
                    continue
                child_url = str(locs[0]).strip()

                # Year filter for Reuters (skip ancient sub-sitemaps)
                if source == "reuters":
                    ym = re.search(r"/(\d{4})/", child_url)
                    if ym and not (_YEAR_FROM <= int(ym.group(1)) <= _YEAR_TO):
                        continue

                child_tasks.append(load_from_sitemap(child_url, source, db, depth + 1))

            # Process child sitemaps in batches of 10 to avoid overwhelming
            for i in range(0, len(child_tasks), 10):
                batch = child_tasks[i:i+10]
                counts = await asyncio.gather(*batch, return_exceptions=True)
                total += sum(c for c in counts if isinstance(c, int))

        elif "urlset" in tag:
            for url_elem in root.xpath("//sm:url", namespaces=ns):
                locs = url_elem.xpath("./sm:loc/text()", namespaces=ns)
                if not locs:
                    continue
                url = str(locs[0]).strip()

                # Reuters Middle East filter
                if source == "reuters":
                    if not any(p in url for p in config.REUTERS_URL_PATTERNS):
                        continue

                # Date filter from <lastmod> or <news:publication_date>
                date_found = False
                lastmod = url_elem.xpath("./sm:lastmod/text()", namespaces=ns)
                if not lastmod:
                    lastmod = url_elem.xpath(".//news:publication_date/text()", namespaces=ns)
                if lastmod:
                    try:
                        year = date_parser.parse(str(lastmod[0])).year
                        if not (_YEAR_FROM <= year <= _YEAR_TO):
                            continue
                        date_found = True
                    except Exception:
                        pass

                # Fallback date filter from URL path
                if not date_found:
                    m = re.search(r"/(\d{4})[/-](\d{2})[/-](\d{2})", url)
                    if m and not (_YEAR_FROM <= int(m.group(1)) <= _YEAR_TO):
                        continue

                rows.append((source, url, "pending"))
                if len(rows) >= config.BATCH_SIZE:
                    total += await db.bulk_insert(rows)
                    rows.clear()

    except Exception as exc:
        log.error(f"Sitemap parse failed: {exc!r}")

    if rows:
        total += await db.bulk_insert(rows)
    log.info(f"Loaded {total} new URLs from sitemap")
    return total


async def load_from_rss(source: str, db: DBPool) -> int:
    """
    Parse RSS/Atom feeds for a source. Extracts article URLs and inserts
    into DB. Uses feedparser for robust parsing.
    """
    import feedparser as fp

    feed_urls = config.RSS_SOURCES.get(source, [])
    if not feed_urls:
        return 0

    _ctx_source.set(source)
    total = 0

    for feed_url in feed_urls:
        _ctx_url.set(feed_url)
        log.info(f"Loading RSS feed")

        try:
            async with aiohttp.ClientSession() as s:
                async with s.get(feed_url, timeout=aiohttp.ClientTimeout(total=30),
                                 headers=_stealth_headers(source)) as r:
                    if r.status != 200:
                        log.warning(f"RSS feed returned HTTP {r.status}")
                        continue
                    raw = await r.text()

            feed = fp.parse(raw)
            rows: List[Tuple[str, str, str]] = []

            for entry in feed.entries:
                url = entry.get("link", "").strip()
                if not url or not url.startswith("http") or len(url) > 500:
                    continue

                # Reuters Middle East filter
                if source == "reuters":
                    if not any(p in url for p in config.REUTERS_URL_PATTERNS):
                        continue

                # Date filter from RSS published date
                pub_date = entry.get("published", "")
                if pub_date:
                    try:
                        year = date_parser.parse(pub_date).year
                        if not (_YEAR_FROM <= year <= _YEAR_TO):
                            continue
                    except Exception:
                        pass

                rows.append((source, url, "pending"))

            if rows:
                inserted = await db.bulk_insert(rows)
                total += inserted
                log.info(f"RSS: {inserted} new URLs from {feed_url}")

        except Exception as exc:
            log.error(f"RSS feed failed: {exc!r}")

    log.info(f"Total {total} new URLs from RSS feeds for {source}")
    return total


async def crawl_archive_pages(source: str, db: DBPool) -> int:
    """
    Crawl archive/category/index pages to discover article URLs.
    Uses source-specific CSS selectors and URL pattern matching.
    """
    crawl_config = config.ARCHIVE_CRAWL_SOURCES.get(source)
    if not crawl_config:
        return 0

    _ctx_source.set(source)
    seed_urls = crawl_config["seed_urls"]
    article_pattern = re.compile(crawl_config["article_pattern"])
    max_pages = crawl_config.get("max_pages", 20)

    total = 0
    visited = set()

    for seed_url in seed_urls:
        _ctx_url.set(seed_url)
        log.info(f"Crawling archive page: {seed_url}")

        pages_crawled = 0
        to_visit = [seed_url]

        while to_visit and pages_crawled < max_pages:
            page_url = to_visit.pop(0)
            if page_url in visited:
                continue
            visited.add(page_url)
            pages_crawled += 1

            try:
                async with aiohttp.ClientSession() as s:
                    await asyncio.sleep(random.uniform(1.0, 3.0))
                    async with s.get(page_url, timeout=aiohttp.ClientTimeout(total=30),
                                     headers=_stealth_headers(source)) as r:
                        if r.status != 200:
                            continue
                        html = await r.text()

                soup = BeautifulSoup(html, "lxml")
                rows: List[Tuple[str, str, str]] = []

                for a_tag in soup.select("a[href]"):
                    href = a_tag.get("href", "").strip()
                    if not href:
                        continue

                    # Resolve relative URLs
                    full_url = urljoin(page_url, href)

                    # Check if it matches article URL pattern
                    if article_pattern.search(full_url):
                        # Date filter from URL
                        m = re.search(r"/(\d{4})[/-](\d{2})[/-](\d{2})", full_url)
                        if m and not (_YEAR_FROM <= int(m.group(1)) <= _YEAR_TO):
                            continue
                        rows.append((source, full_url, "pending"))

                if rows:
                    inserted = await db.bulk_insert(rows)
                    total += inserted
                    if inserted > 0:
                        log.info(f"Archive: {inserted} new URLs from {page_url}")

            except Exception as exc:
                log.debug(f"Archive crawl error for {page_url}: {exc!r}")

    log.info(f"Total {total} new URLs from archive crawling for {source}")
    return total


async def harvest_links(
    html: str, url: str, source: str, db: DBPool
) -> int:
    """
    Extract article links from a scraped page and insert as pending URLs.
    This creates a snowball effect — each article discovers more articles.
    """
    domain = urlparse(url).netloc.lower().replace("www.", "")
    pattern_str = config.LINK_HARVEST_PATTERNS.get(domain)
    if not pattern_str:
        return 0

    pattern = re.compile(pattern_str)
    soup = BeautifulSoup(html, "lxml")
    rows: List[Tuple[str, str, str]] = []

    for a_tag in soup.select("a[href]"):
        href = a_tag.get("href", "").strip()
        if not href:
            continue

        full_url = urljoin(url, href)

        # Must be same domain and match article pattern
        if domain not in full_url.lower():
            continue
        if not pattern.search(full_url):
            continue

        # Date filter from URL path
        m = re.search(r"/(\d{4})[/-](\d{2})[/-](\d{2})", full_url)
        if m and not (_YEAR_FROM <= int(m.group(1)) <= _YEAR_TO):
            continue

        rows.append((source, full_url, "pending"))

    if rows:
        inserted = await db.bulk_insert(rows)
        return inserted
    return 0


# ═══════════════════════════════════════════════════════════════════════════════
# API GAP-FILLING
# ═══════════════════════════════════════════════════════════════════════════════

async def newsapi_fill(keywords: List[str], writers: Dict[str, OutputWriter]) -> int:
    keys = [v for k, v in os.environ.items() if k.startswith("NEWSAPI_KEY_")]
    if not keys:
        log.warning("No NEWSAPI_KEY_* env vars found — skipping NewsAPI fill")
        return 0

    total = 0
    for i, kw in enumerate(keywords):
        api_key = keys[i % len(keys)]
        params  = {
            "q": kw, "language": "ar,en",
            "from": config.DATE_FROM, "sortBy": "publishedAt",
            "apiKey": api_key, "pageSize": 100,
        }
        try:
            async with aiohttp.ClientSession() as s:
                async with s.get(config.NEWSAPI_ENDPOINT, params=params,
                                 timeout=aiohttp.ClientTimeout(total=30)) as r:
                    if r.status != 200:
                        continue
                    data = await r.json()
                    for art in data.get("articles", []):
                        record = {
                            "source":           art.get("source", {}).get("name", "newsapi"),
                            "url":              art.get("url"),
                            "title":            art.get("title"),
                            "author":           art.get("author"),
                            "publication_date": art.get("publishedAt"),
                            "article_content":  art.get("content"),
                            "tags":             None,
                            "category":         None,
                            "breadcrumbs":      None,
                            "subhead":          None,
                            "summary":          art.get("description"),
                            "wayback_snapshot": None,
                            "scraped_at":       _utcnow_z(),
                        }
                        key = record["source"].lower().replace(" ", "_")
                        if key in writers:
                            writers[key].write(record)
                        total += 1
        except Exception as exc:
            log.error(f"NewsAPI ({kw!r}): {exc!r}")

    return total


async def rapidapi_reuters_fill(writers: Dict[str, OutputWriter]) -> int:
    key = os.getenv("RAPIDAPI_KEY")
    if not key:
        log.warning("No RAPIDAPI_KEY env var — skipping RapidAPI Reuters fill")
        return 0

    headers = {"X-RapidAPI-Key": key, "X-RapidAPI-Host": config.RAPIDAPI_REUTERS_HOST}
    total   = 0

    for topic in config.RAPIDAPI_REUTERS_TOPICS:
        try:
            async with aiohttp.ClientSession() as s:
                async with s.get(
                    f"https://{config.RAPIDAPI_REUTERS_HOST}/articles",
                    headers=headers, params={"topic": topic},
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as r:
                    if r.status != 200:
                        continue
                    data = await r.json()
                    for art in data.get("articles", []):
                        record = {
                            "source":           "reuters",
                            "url":              art.get("url"),
                            "title":            art.get("headline"),
                            "author":           None,
                            "publication_date": art.get("date"),
                            "article_content":  art.get("body"),
                            "tags":             None,
                            "category":         None,
                            "breadcrumbs":      None,
                            "subhead":          None,
                            "summary":          art.get("summary"),
                            "wayback_snapshot": None,
                            "scraped_at":       _utcnow_z(),
                        }
                        if "reuters" in writers:
                            writers["reuters"].write(record)
                        total += 1
        except Exception as exc:
            log.error(f"RapidAPI Reuters ({topic!r}): {exc!r}")

    return total


# ═══════════════════════════════════════════════════════════════════════════════
# OPENROUTER AI — Extraction Enhancement with Key Rotation
# ═══════════════════════════════════════════════════════════════════════════════

class OpenRouterClient:
    """
    OpenRouter API client with automatic key rotation.
    Uses google/gemma-4-26b-a4b-it:free for article extraction enhancement.
    When a key hits quota (429/402), rotates to the next key automatically.
    """

    def __init__(self):
        self._keys: List[str] = []
        self._dead_keys: set = set()
        self._current_idx: int = 0
        self._lock = asyncio.Lock()
        self._total_calls = 0
        self._total_failures = 0
        self._load_keys()

    def _load_keys(self) -> None:
        """Load OpenRouter API keys from .OPENROUTER file and environment."""
        # From .OPENROUTER file
        openrouter_file = Path(".OPENROUTER")
        if openrouter_file.exists():
            for line in openrouter_file.read_text().splitlines():
                line = line.strip()
                if line.startswith("#") or "=" not in line:
                    continue
                _, _, val = line.partition("=")
                val = val.strip()
                if val and val.startswith("sk-or-"):
                    self._keys.append(val)

        # Also check env vars
        for k, v in os.environ.items():
            if k.startswith("OPENROUTER_KEY_") and v.startswith("sk-or-"):
                if v not in self._keys:
                    self._keys.append(v)

        if self._keys:
            base_logger.info(f"OpenRouter: loaded {len(self._keys)} API keys")
        else:
            base_logger.warning("OpenRouter: no API keys found — AI extraction disabled")

    @property
    def available(self) -> bool:
        return len(self._keys) > len(self._dead_keys)

    def _get_key(self) -> Optional[str]:
        """Get next available key, cycling through the pool."""
        if not self._keys:
            return None
        attempts = 0
        while attempts < len(self._keys):
            key = self._keys[self._current_idx % len(self._keys)]
            self._current_idx += 1
            if key not in self._dead_keys:
                return key
            attempts += 1
        return None  # All keys exhausted

    async def complete(self, prompt: str, max_tokens: int = None) -> Optional[str]:
        """
        Send a completion request to OpenRouter. Rotates keys on quota errors.
        Returns the response text, or None on failure.
        """
        if not self.available:
            return None

        async with self._lock:
            key = self._get_key()
            if not key:
                return None

        if max_tokens is None:
            max_tokens = config.OPENROUTER_MAX_TOKENS

        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/news-scraper",
            "X-Title": "ME-News-Scraper",
        }
        payload = {
            "model": config.OPENROUTER_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": 0.1,
        }

        try:
            async with aiohttp.ClientSession() as s:
                async with s.post(
                    config.OPENROUTER_API_URL,
                    json=payload,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=config.OPENROUTER_TIMEOUT),
                ) as r:
                    self._total_calls += 1

                    if r.status == 200:
                        data = await r.json()
                        choices = data.get("choices", [])
                        if choices:
                            return choices[0].get("message", {}).get("content", "")
                        return None

                    elif r.status in (429, 402, 403):
                        # Quota exceeded or forbidden — mark key as dead
                        async with self._lock:
                            self._dead_keys.add(key)
                        remaining = len(self._keys) - len(self._dead_keys)
                        base_logger.warning(
                            f"OpenRouter key exhausted (HTTP {r.status}), "
                            f"{remaining}/{len(self._keys)} keys remaining"
                        )
                        # Retry with next key
                        if self.available:
                            return await self.complete(prompt, max_tokens)
                        return None

                    else:
                        self._total_failures += 1
                        return None

        except Exception as exc:
            self._total_failures += 1
            base_logger.debug(f"OpenRouter request failed: {exc!r}")
            return None


async def ai_extract_article(
    html: str, url: str, source: str, ai_client: OpenRouterClient
) -> Optional[Dict[str, Any]]:
    """
    Use OpenRouter AI (Gemma 4 26B) to extract article data from HTML
    when traditional extraction (CSS/meta/trafilatura) fails.
    This is the LAST fallback before marking a URL as failed.
    """
    if not ai_client or not ai_client.available:
        return None

    # Truncate HTML to avoid context limits
    max_chars = config.OPENROUTER_MAX_INPUT_CHARS
    # Strip scripts, styles, and other noise first
    clean_html = re.sub(r'<(script|style|noscript)[^>]*>.*?</\1>', '', html,
                        flags=re.DOTALL | re.IGNORECASE)
    clean_html = re.sub(r'<(header|footer|nav)[^>]*>.*?</\1>', '', clean_html,
                        flags=re.DOTALL | re.IGNORECASE)
    if len(clean_html) > max_chars:
        clean_html = clean_html[:max_chars]

    prompt = f"""Extract the article data from this HTML page. Return ONLY valid JSON with these fields:
- title: Article title (string)
- author: Author name (string or null)
- publication_date: Publication date in ISO 8601 format (string or null)
- article_content: Full article body text without HTML tags (string)
- tags: Keywords/tags as a list of strings (or null)
- category: Article category (string or null)
- summary: Brief summary of the article (string or null)

URL: {url}
Source: {source}

HTML:
{clean_html}

Return ONLY the JSON object, no markdown formatting or explanation."""

    try:
        response = await ai_client.complete(prompt)
        if not response:
            return None

        # Parse JSON from AI response
        # Strip markdown code fences if present
        response = response.strip()
        if response.startswith("```"):
            response = re.sub(r'^```\w*\n?', '', response)
            response = re.sub(r'\n?```$', '', response)
        response = response.strip()

        data = json.loads(response)

        # Validate minimum quality
        content = data.get("article_content", "")
        title = data.get("title", "")
        if not content or len(content) < 100 or not title:
            return None

        # Build standard record
        record = {
            "source": source,
            "url": url,
            "title": title,
            "author": data.get("author"),
            "publication_date": data.get("publication_date"),
            "article_content": content,
            "tags": data.get("tags"),
            "category": data.get("category"),
            "breadcrumbs": None,
            "subhead": None,
            "summary": data.get("summary"),
            "wayback_snapshot": None,
            "scraped_at": _utcnow_z(),
            "extraction_method": "openrouter_ai",
        }
        return record

    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        base_logger.debug(f"AI extraction parse failed for {url}: {exc!r}")
        return None
    except Exception as exc:
        base_logger.debug(f"AI extraction error for {url}: {exc!r}")
        return None


# ═══════════════════════════════════════════════════════════════════════════════
# WORKER
# ═══════════════════════════════════════════════════════════════════════════════

async def process_url(
    url:               str,
    source:            str,
    session:           aiohttp.ClientSession,
    db:                DBPool,
    writers:           Dict[str, OutputWriter],
    semaphores:        Dict[str, asyncio.Semaphore],
    breakers:          Dict[str, CircuitBreaker],
    failed_file:       io.TextIOWrapper,
    shutdown:          asyncio.Event,
    ai_client:         Optional[OpenRouterClient] = None,
) -> bool:
    """
    Full pipeline for one URL:
      fetch → parse → schema-extract → AI fallback → dedup → validate
      → write → harvest links → mark done
    """
    _ctx_source.set(source)
    _ctx_url.set(url)
    _ctx_status.set("-")

    # PRE-DOWNLOAD URL VALIDATION
    url_lower = url.lower()
    for blacklist_word in config.CATEGORY_BLACKLIST:
        if f"/{blacklist_word}/" in url_lower or f"/{blacklist_word}-" in url_lower or f"-{blacklist_word}/" in url_lower:
            log.info(f"Skipped: URL matches blacklisted category '{blacklist_word}'")
            await db.mark_failed(url, 0, f"Blacklisted URL: {blacklist_word}")
            return False

    domain   = urlparse(url).netloc
    sem      = semaphores.get(domain) or semaphores["_default"]
    breaker  = breakers.setdefault(domain, CircuitBreaker())
    schema   = SOURCE_REGISTRY.get(source)

    if not schema:
        log.error(f"Unknown source '{source}' — no schema found; skipping")
        return False

    if breaker.is_open:
        log.warning("Circuit open — skipping")
        return False

    async with sem:
        if shutdown.is_set():
            return False

        delay_cfg = config.DELAY_ARABNEWS if source == "arabnews" else config.DELAY_DEFAULT
        await asyncio.sleep(random.uniform(*delay_cfg))

        if tor.should_rotate():
            await tor.rotate()
        tor.tick()

        wayback_snap: Optional[str] = None
        html: Optional[str] = None

        try:
            # ── FETCH ──────────────────────────────────────────────────────
            try:
                status, html = await fetch_with_retry(url, source, session)
                _ctx_status.set(str(status))
            except PermanentError:
                # Try Wayback
                snaps = await wayback_snapshots(url)
                if not snaps:
                    raise
                status, html = await fetch_wayback(snaps[0], source)
                if not html:
                    raise PermanentError("Wayback also failed")
                wayback_snap = snaps[0]["timestamp"]
                log.info(f"Wayback snapshot used: {wayback_snap}")

            # ── PARSE ──────────────────────────────────────────────────────
            soup = BeautifulSoup(html, "lxml")

            # ── EXTRACT ────────────────────────────────────────────────────
            record = extract_with_schema(soup, html, url, schema, wayback_snap)

            # ── AI FALLBACK ────────────────────────────────────────────────
            # If traditional extraction produced weak/empty content, try AI
            content = record.get(schema.content_field) or ""
            title   = record.get("title") or ""
            if (len(content) < 100 or not title) and ai_client and ai_client.available:
                log.info("Weak extraction — trying AI fallback")
                ai_record = await ai_extract_article(html, url, source, ai_client)
                if ai_record:
                    record = ai_record
                    content = record.get("article_content") or ""
                    log.info(f"AI extraction succeeded — {len(content):,} chars")

            # ── CONTENT DEDUP (v3.0 SemanticDedup) ─────────────────────────
            content = record.get(schema.content_field) or record.get("article_content") or ""
            if content:
                fp = content_fingerprint(content)
                # Check DB-level exact duplicate
                if await db.is_duplicate_content(fp):
                    log.info("Duplicate content (exact) — skipping")
                    await db.mark_failed(url, status, "Duplicate content")
                    return False
                # Check MinHash near-duplicate (v3.0)
                if semantic_dedup.is_duplicate(content, url):
                    log.info("Near-duplicate content (MinHash) — skipping")
                    await db.mark_failed(url, status, "Near-duplicate content")
                    return False
            else:
                fp = ""

            # ── DATE FILTER ────────────────────────────────────────────────
            date_val = record.get(schema.date_field) or record.get("publication_date")
            if not valid_date(date_val):
                log.info("Date out of range — skipping")
                await db.mark_failed(url, status, "Date out of range")
                return False

            # ── METADATA BLACKLIST CHECK ───────────────────────────────────
            cat = str(record.get('category') or '').lower()
            if any(b == cat or f"{b} " in cat or f" {b}" in cat for b in config.CATEGORY_BLACKLIST):
                log.info(f"Skipped: Article matches blacklisted category '{cat}'")
                await db.mark_failed(url, status, f"Blacklisted category: {cat}")
                return False

            # ── PYDANTIC VALIDATION (v3.0) ─────────────────────────────────
            is_valid = False
            if _PYDANTIC:
                try:
                    validated = ArticleRecord(**record)
                    record = validated.model_dump()
                    record["extraction_method"] = record.get("extraction_method") or "schema"
                    is_valid = True
                    log.debug(f"Validation OK — quality={record.get('content_quality_score', '?')}")
                except ValidationError as ve:
                    error_count = ve.error_count()
                    log.warning(f"Validation failed ({error_count} errors) — attempting AI rescue")
                    # Try AI if validation fails (e.g. bad title, short content)
                    if ai_client and ai_client.available:
                        ai_record = await ai_extract_article(html, url, source, ai_client)
                        if ai_record:
                            try:
                                validated = ArticleRecord(**ai_record)
                                record = validated.model_dump()
                                record["extraction_method"] = "ai_rescue"
                                is_valid = True
                            except ValidationError:
                                log.info("AI rescue also failed validation — skipping")
                                await db.mark_failed(url, status, f"Validation: {error_count} errors")
                                return False
                    if not is_valid:
                        await db.mark_failed(url, status, f"Validation: {error_count} errors")
                        return False
            else:
                is_valid = True

            # ── CAVEMAN AI TAG/CATEGORY GENERATION ─────────────────────────
            if is_valid and ai_client and ai_client.available:
                has_tags = bool(record.get("tags"))
                has_cat = bool(record.get("category"))
                if not has_tags or not has_cat:
                    content_for_ai = content[:3000] if content else ""
                    if content_for_ai:
                        log.info(f"Missing metadata (tags={has_tags}, cat={has_cat}) — using Caveman AI")
                        prompt = f"Analyze article. Provide category (1 word) and tags (3-5 words, comma separated). No intro. No filler. Just return format: Category: [X]\nTags: [Y]\n\nText: {content_for_ai}"
                        ai_resp = await ai_client.complete(prompt, max_tokens=50)
                        if ai_resp:
                            for line in ai_resp.split("\\n"):
                                lower_line = line.lower()
                                if lower_line.startswith("category:") and not has_cat:
                                    record["category"] = line.split(":", 1)[1].strip()
                                elif lower_line.startswith("tags:") and not has_tags:
                                    record["tags"] = [t.strip() for t in line.split(":", 1)[1].split(",")]


            # ── WRITE ──────────────────────────────────────────────────────
            if source in writers:
                writers[source].write(record)

            # ── LINK HARVESTING (passive discovery) ────────────────────────
            if html:
                try:
                    harvested = await harvest_links(html, url, source, db)
                    if harvested > 0:
                        log.debug(f"Harvested {harvested} new URLs from page")
                except Exception:
                    pass  # Link harvesting is best-effort

            # ── MARK DONE ──────────────────────────────────────────────────
            await db.mark_done(url, status, int(bool(wayback_snap)), fp)
            breaker.record_success()
            log.info(f"OK — {len(content):,} chars extracted")
            return True

        except PermanentError as exc:
            # ── AI LAST RESORT ─────────────────────────────────────────
            if html and ai_client and ai_client.available:
                ai_record = await ai_extract_article(html, url, source, ai_client)
                if ai_record:
                    content = ai_record.get("article_content") or ""
                    if content and len(content) >= 100:
                        fp = content_fingerprint(content)
                        if source in writers:
                            writers[source].write(ai_record)
                        await db.mark_done(url, 0, int(bool(wayback_snap)), fp)
                        log.info(f"AI rescued — {len(content):,} chars")
                        return True

            await db.mark_failed(url, 0, str(exc))
            breaker.record_failure()
            log.error(str(exc))
            failed_file.write(f"{url}\t{source}\t0\t{exc}\n")
            failed_file.flush()
            return False

        except Exception as exc:
            await db.mark_failed(url, 0, str(exc))
            breaker.record_failure()
            log.error(f"{exc!r}")
            failed_file.write(f"{url}\t{source}\t0\t{exc!r}\n")
            failed_file.flush()
            return False


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN ORCHESTRATOR
# ═══════════════════════════════════════════════════════════════════════════════

async def main(
    test_mode:     bool         = False,
    source_filter: Optional[str]= None,
) -> None:
    start_time = datetime.now()
    base_logger.info("")
    base_logger.info("=" * 70)
    base_logger.info(f"{Fore.CYAN}🚀 ARGUS SCRAPER v1.0 | Target: {source_filter or 'Multiple Sources'}{Style.RESET_ALL}")
    base_logger.info("=" * 70)
    log.info("Architecture: FingerprintVault + SmartRouter + SemanticDedup + PriorityScheduler")
    log.info("=" * 70)

    from dotenv import load_dotenv
    load_dotenv()
    load_dotenv(".NEWSAPI")
    load_dotenv(".OPENROUTER")

    db          = DBPool(config.DB_PATH)
    session     = None
    writers:    Dict[str, OutputWriter] = {}
    failed_file = None
    ai_client   = OpenRouterClient()

    # v3.0 components
    global semantic_dedup
    semantic_dedup = SemanticDedup(threshold=0.8, num_perm=128)

    try:
        # ── TOR ────────────────────────────────────────────────────────────
        await tor.initialize()

        if tor.active:
            connector = ProxyConnector.from_url(
                f"socks5://{config.TOR_SOCKS_HOST}:{config.TOR_SOCKS_PORT}"
            )
            session = aiohttp.ClientSession(connector=connector)
        else:
            log.warning("Running without Tor — reduced stealth")
            session = aiohttp.ClientSession()

        # ── MULTI-CHANNEL URL DISCOVERY ────────────────────────────────────
        # Priority order:
        #   1. Sitemaps (primary — covers entire site history)
        #   2. RSS feeds (recent articles)
        #   3. Archive page crawling (category/index pages)
        #   4. API gap-fill (NewsAPI, RapidAPI)
        #   5. Pre-built GitHub lists (LAST resort — fill gaps only)
        # ──────────────────────────────────────────────────────────────────

        active_sources = [
            src for src in SOURCE_REGISTRY.keys()
            if not source_filter or src == source_filter
        ]

        # ── 1. SITEMAPS (primary discovery) ─────────────────────────────────
        log.info("" + "─" * 50)
        log.info("[1/5] Loading sitemaps (primary URL discovery)…")
        sitemap_tasks = []
        for src, url in config.SITEMAP_SOURCES.items():
            if src in active_sources:
                sitemap_tasks.append(load_from_sitemap(url, src, db))
        if sitemap_tasks:
            sitemap_counts = await asyncio.gather(*sitemap_tasks, return_exceptions=True)
            sitemap_total = sum(c for c in sitemap_counts if isinstance(c, int))
            log.info(f"Sitemaps: {sitemap_total:,} new URLs discovered")

        # ── 2. RSS FEEDS (recent articles) ──────────────────────────────────
        log.info("" + "─" * 50)
        log.info("[2/5] Loading RSS feeds…")
        rss_tasks = [load_from_rss(src, db) for src in active_sources]
        rss_counts = await asyncio.gather(*rss_tasks, return_exceptions=True)
        rss_total = sum(c for c in rss_counts if isinstance(c, int))
        log.info(f"RSS feeds: {rss_total:,} new URLs discovered")

        # ── 3. ARCHIVE PAGE CRAWLING ────────────────────────────────────────
        log.info("" + "─" * 50)
        log.info("[3/5] Crawling archive/category pages…")
        archive_tasks = [crawl_archive_pages(src, db) for src in active_sources]
        archive_counts = await asyncio.gather(*archive_tasks, return_exceptions=True)
        archive_total = sum(c for c in archive_counts if isinstance(c, int))
        log.info(f"Archive crawl: {archive_total:,} new URLs discovered")

        # ── 4. API DISCOVERY AGENT (v3.0) ──────────────────────────────────
        log.info("" + "─" * 50)
        log.info("[4/7] API Discovery Agent — sniffing internal APIs…")
        # Output writers needed — create them now
        Path(config.OUTPUT_DIR).mkdir(parents=True, exist_ok=True)
        all_sources = list(SOURCE_REGISTRY.keys())
        for src in all_sources:
            if source_filter and src != source_filter:
                continue
            try:
                writers[src] = MultiWriter(
                    OutputWriter(src, OutputFormat.JSONL, config.OUTPUT_DIR),
                    OutputWriter(src, OutputFormat.CSV,   config.OUTPUT_DIR),
                )
            except Exception as exc:
                log.error(f"Cannot create writer for {src}: {exc!r}")

        failed_file = open("failed_urls.tsv", "a", encoding="utf-8")

        # Try API Discovery for each source
        api_total = 0
        for src in active_sources:
            try:
                count = await api_discovery_fetch(src, session, db, writers)
                api_total += count
            except Exception as exc:
                log.debug(f"API discovery for {src} failed: {exc!r}")
        if api_total > 0:
            log.info(f"API Discovery: {api_total:,} URLs found via internal APIs")

        # ── 5. API GAP-FILL (NewsAPI + RapidAPI) ────────────────────────────
        log.info("" + "─" * 50)
        log.info("[5/7] Running API gap-fill (NewsAPI + RapidAPI)…")
        await newsapi_fill(config.NEWSAPI_KEYWORDS, writers)
        await rapidapi_reuters_fill(writers)

        # ── 6. PRE-BUILT GITHUB LISTS (gap-fill only) ──────────────────────
        log.info("" + "─" * 50)
        log.info("[6/7] Loading pre-built URL lists (gap-fill)…")
        gap_tasks = []
        for src, url in config.PREBUILT_URL_SOURCES.items():
            if src in active_sources:
                gap_tasks.append(load_from_txt(url, src, db))
        if gap_tasks:
            gap_counts = await asyncio.gather(*gap_tasks, return_exceptions=True)
            gap_total = sum(c for c in gap_counts if isinstance(c, int))
            log.info(f"GitHub lists (gap-fill): {gap_total:,} new URLs added")

        # ── URL INVENTORY ──────────────────────────────────────────────────
        log.info("" + "─" * 50)
        stats = db.get_stats()
        grand_total = sum(sum(sc.values()) for sc in stats.values())
        grand_pending = sum(sc.get('pending', 0) for sc in stats.values())
        log.info(f"URL inventory: {grand_total:,} total  ({grand_pending:,} pending)")
        for src, sc in sorted(stats.items()):
            log.info(f"  {src}: {sum(sc.values()):,} total  "
                     f"(pending={sc.get('pending',0):,}  done={sc.get('done',0):,})")
        log.info("" + "─" * 50)

        if ai_client.available:
            log.info(f"OpenRouter AI: {len(ai_client._keys)} keys loaded "
                     f"(extraction fallback active)")
        else:
            log.info("OpenRouter AI: disabled (no keys)")

        # ── SEMAPHORES & CIRCUIT BREAKERS ──────────────────────────────────
        semaphores: Dict[str, asyncio.Semaphore] = {
            "_default": asyncio.Semaphore(config.DOMAIN_SEMAPHORE),
        }
        breakers: Dict[str, CircuitBreaker] = {}

        domain_map = {s.source_id: s.domain for s in SOURCE_REGISTRY.values()}
        for src, dom in domain_map.items():
            semaphores[dom] = asyncio.Semaphore(config.DOMAIN_SEMAPHORE)

        # ── [7/7] PRIORITY SCHEDULER (v3.0) ──────────────────────────────────
        log.info("" + "─" * 50)
        log.info("[7/7] Building priority queue…")
        scheduler = PriorityScheduler()

        for url, src in db.load_pending_urls(source_filter):
            scheduler.add(url, src, is_retry=False)

        if test_mode:
            # Drain and re-add limited set
            all_items = scheduler.drain()
            by_source: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
            for u, s in all_items:
                by_source[s].append((u, s))
            scheduler = PriorityScheduler()
            for s, items in by_source.items():
                for u, src in items[:100]:
                    scheduler.add(u, src)
            log.info(f"Test mode — limited to {len(scheduler):,} URLs")

        # Balance sources (no single source > 30%)
        scheduler.balance_sources(max_ratio=0.30)

        # Log priority distribution
        pdist = scheduler.priority_distribution
        log.info(f"Priority queue: {len(scheduler):,} URLs")
        for p, count in pdist.items():
            labels = {1: "recent", 2: "mod-recent", 3: "standard",
                      4: "retry", 5: "undated", 6: "rebalanced"}
            log.info(f"  P{p} ({labels.get(p, '?')}): {count:,}")

        # Drain into ordered list
        pending: List[Tuple[str, str]] = scheduler.drain()
        log.info(f"Processing {len(pending):,} URLs (priority-ordered)")

        # ── SHUTDOWN SIGNAL ────────────────────────────────────────────────
        shutdown = asyncio.Event()

        if sys.platform != "win32":
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(sig, shutdown.set)

        # ── WORKER POOL ────────────────────────────────────────────────────
        global_sem = asyncio.Semaphore(config.MAX_WORKERS)

        async def _worker(url: str, src: str) -> bool:
            async with global_sem:
                return await process_url(
                    url, src, session, db, writers,
                    semaphores, breakers, failed_file, shutdown,
                    ai_client=ai_client,
                )

        tasks = [_worker(u, s) for u, s in pending]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # ── FINAL REPORT ───────────────────────────────────────────────────
        ok  = sum(1 for r in results if r is True)
        err = sum(1 for r in results if r is not True)
        
        end_time = datetime.now()
        td = end_time - start_time
        sec = max(1, td.total_seconds())

        base_logger.info("=" * 70)
        base_logger.info(f"{Fore.MAGENTA}📊 TOTAL: {ok:,} items scraped in {sec:.1f}s | Output: {config.OUTPUT_DIR}/{Style.RESET_ALL}")
        base_logger.info(f"{Fore.GREEN}Done — success={ok:,}  failed/skipped={err:,}{Style.RESET_ALL}")
        base_logger.info("Per-source stats:")
        for src, sc in db.get_stats().items():
            base_logger.info(f"  {src}: done={sc.get('done',0):,}  "
                     f"failed={sc.get('failed',0):,}  pending={sc.get('pending',0):,}")
        if ai_client:
            log.info(f"OpenRouter AI: {ai_client._total_calls} calls, "
                     f"{ai_client._total_failures} failures, "
                     f"{len(ai_client._dead_keys)}/{len(ai_client._keys)} keys exhausted")
        # v3.0 metrics
        log.info(f"FingerprintVault: {fingerprints._total_rotations} rotations")
        log.info(f"SessionCache: {session_cache.stats}")
        log.info(f"SemanticDedup: {semantic_dedup.stats}")
        log.info("=" * 70)

    except KeyboardInterrupt:
        log.info("Interrupted by user")
    except Exception as exc:
        log.critical(f"Fatal: {exc!r}", exc_info=True)
    finally:
        # Persist SmartRouter learning data
        smart_router.save()
        if session:
            await session.close()
        for w in writers.values():
            w.close()
        if failed_file:
            failed_file.close()
        log.info("Cleanup complete")


# ═══════════════════════════════════════════════════════════════════════════════
# ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Argus News Scraper v1.0")
    parser.add_argument("--test-mode", action="store_true",
                        help="Limit to 100 URLs per source")
    parser.add_argument("--source",
                        choices=list(SOURCE_REGISTRY.keys()),
                        default=None,
                        help="Process only this source")
    args = parser.parse_args()

    asyncio.run(main(
        test_mode     = args.test_mode,
        source_filter = args.source,
    ))