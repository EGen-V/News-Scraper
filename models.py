"""
Pydantic V2 models for Argus News Scraper.
Ensures all scraped articles meet quality standards before writing to disk.

v3.0: Added ArticleRecord (flexible validation), quality scoring,
      boilerplate detection, and tag normalization.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Union

from dateutil import parser as date_parser
from pydantic import (
    BaseModel, ConfigDict, Field, HttpUrl,
    field_validator, model_validator,
)

import config


# ── Boilerplate patterns to reject ──────────────────────────────────────────
_BOILERPLATE_PATTERNS = re.compile(
    r"(cookie\s*policy|privacy\s*policy|terms\s*of\s*service|"
    r"accept\s*all\s*cookies|subscribe\s*to\s*our\s*newsletter|"
    r"sign\s*up\s*for\s*free|javascript\s*is\s*disabled|"
    r"enable\s*javascript|loading\.{3,}|please\s*wait)",
    re.IGNORECASE,
)


# ═══════════════════════════════════════════════════════════════════════════════
# FLEXIBLE ARTICLE RECORD (used in process_url pipeline)
# ═══════════════════════════════════════════════════════════════════════════════

class ArticleRecord(BaseModel):
    """
    Flexible article record for the extraction pipeline.
    Validates data quality but accepts various input formats.
    """
    model_config = ConfigDict(str_strip_whitespace=True, extra="allow")

    source: str
    url: str
    title: str = Field(min_length=3, max_length=1000)
    author: Optional[str] = None
    publication_date: Optional[str] = None
    article_content: str = Field(min_length=100)
    tags: Optional[Union[List[str], str]] = None
    category: Optional[str] = None
    breadcrumbs: Optional[Union[List[str], str]] = None
    subhead: Optional[str] = None
    summary: Optional[str] = None
    wayback_snapshot: Optional[str] = None
    scraped_at: str = ""
    extraction_method: Optional[str] = None
    content_quality_score: Optional[float] = None

    @field_validator("title")
    @classmethod
    def clean_title(cls, v: str) -> str:
        """Remove trailing site names and clean up."""
        v = re.sub(
            r"\s*[\|–—-]\s*(Al Jazeera|Reuters|BBC|Arab News|"
            r"Middle East Eye|Al Arabiya).*$",
            "", v, flags=re.IGNORECASE
        )
        v = v.strip(" \t\n|–—-")
        if len(v) < 3:
            raise ValueError("Title too short after cleaning")
        return v

    @field_validator("publication_date")
    @classmethod
    def normalise_date(cls, v: Optional[str]) -> Optional[str]:
        """Normalise dates to ISO 8601 format."""
        if not v:
            return None
        try:
            dt = date_parser.parse(v, fuzzy=True)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            return v  # Keep original if parse fails

    @field_validator("article_content")
    @classmethod
    def validate_content(cls, v: str) -> str:
        """Reject if >50% of content is boilerplate."""
        lines = v.split("\n")
        boilerplate_lines = sum(
            1 for line in lines if _BOILERPLATE_PATTERNS.search(line)
        )
        if len(lines) > 0 and boilerplate_lines / max(len(lines), 1) > 0.5:
            raise ValueError("Content is >50% boilerplate")
        return v

    @field_validator("tags", mode="before")
    @classmethod
    def normalise_tags(cls, v: Any) -> Optional[List[str]]:
        """Normalize tags to a list of strings."""
        if v is None:
            return None
        if isinstance(v, str):
            return [t.strip() for t in v.split(",") if t.strip()]
        if isinstance(v, list):
            return [str(t).strip() for t in v if t]
        return None

    @model_validator(mode="after")
    def compute_quality_score(self) -> "ArticleRecord":
        """Compute a 0.0–1.0 quality score based on field completeness."""
        score = 0.0
        # Title quality
        if self.title and len(self.title) > 10:
            score += 0.2
        # Content length
        content_len = len(self.article_content) if self.article_content else 0
        if content_len > 500:
            score += 0.3
        elif content_len > 200:
            score += 0.15
        # Has date
        if self.publication_date:
            score += 0.15
        # Has author
        if self.author:
            score += 0.1
        # Has tags
        if self.tags and len(self.tags) > 0:
            score += 0.1
        # Has summary
        if self.summary and len(str(self.summary)) > 20:
            score += 0.15

        self.content_quality_score = round(min(score, 1.0), 2)
        return self


# ═══════════════════════════════════════════════════════════════════════════════
# STRICT ARTICLE MODEL (for final output validation)
# ═══════════════════════════════════════════════════════════════════════════════

class NewsArticle(BaseModel):
    """Base model for all news articles (strict validation)."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source: str = Field(..., min_length=3)
    url: HttpUrl
    title: Optional[str] = Field(None, min_length=5)
    author: Optional[str] = None
    publication_date: Optional[datetime] = None
    article_content: Optional[str] = Field(None, min_length=100)
    tags: Optional[List[str]] = None
    category: Optional[str] = None
    breadcrumbs: Optional[List[str]] = None
    subhead: Optional[str] = None
    summary: Optional[str] = None
    wayback_snapshot: Optional[str] = None
    scraped_at: datetime = Field(default_factory=datetime.utcnow)

    @field_validator("publication_date", mode="before")
    @classmethod
    def parse_date(cls, v):
        if v is None:
            return None
        if isinstance(v, datetime):
            return v
        try:
            return date_parser.parse(v)
        except Exception:
            raise ValueError(f"Invalid date format: {v}")

    @field_validator("publication_date")
    @classmethod
    def date_in_range(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v is None:
            return None
        date_from = datetime.strptime(config.DATE_FROM, "%Y-%m-%d")
        date_to = datetime.strptime(config.DATE_TO, "%Y-%m-%d")
        v_naive = v.replace(tzinfo=None) if v.tzinfo else v
        if not (date_from <= v_naive <= date_to):
            raise ValueError(
                f"Date {v.date()} outside range "
                f"({config.DATE_FROM} to {config.DATE_TO})"
            )
        return v

    @field_validator("article_content")
    @classmethod
    def content_not_empty(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and len(v.strip()) < 100:
            raise ValueError("Article content too short (<100 chars)")
        return v


class AlJazeeraEnglishArticle(NewsArticle):
    """Al Jazeera English articles with all 10 fields required."""
    title: str = Field(..., min_length=5)
    article_content: str = Field(..., min_length=100)
    tags: Optional[List[str]] = None
    category: Optional[str] = None
    breadcrumbs: Optional[List[str]] = None
    subhead: Optional[str] = None
    summary: Optional[str] = None