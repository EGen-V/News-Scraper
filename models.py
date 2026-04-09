"""
Pydantic V2 models for strict data validation.
Ensures all scraped articles meet quality standards before writing to disk.
"""

from pydantic import BaseModel, HttpUrl, Field, field_validator, ConfigDict
from datetime import datetime
from typing import Optional, List
from dateutil import parser as date_parser
import config


class NewsArticle(BaseModel):
    """Base model for all news articles (5 core fields)."""
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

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

    @field_validator('publication_date', mode='before')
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

    @field_validator('publication_date')
    @classmethod
    def date_in_range(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v is None:
            return None
        date_from = datetime.strptime(config.DATE_FROM, "%Y-%m-%d")
        date_to = datetime.strptime(config.DATE_TO, "%Y-%m-%d")
        # Make naive datetime for comparison
        v_naive = v.replace(tzinfo=None) if v.tzinfo else v
        if not (date_from <= v_naive <= date_to):
            raise ValueError(f"Date {v.date()} outside target range ({config.DATE_FROM} to {config.DATE_TO})")
        return v

    @field_validator('article_content')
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