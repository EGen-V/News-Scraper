"""
Scrapy 2.14.0 Spider for Middle East News
Native async/await support, built-in retries, and middleware.
Run with: scrapy runspider scrapy_spider.py -o output.jl
"""

import scrapy
from scrapy.crawler import CrawlerProcess
from scrapy.utils.project import get_project_settings
from pydantic import ValidationError
from models import NewsArticle, AlJazeeraEnglishArticle
from bs4 import BeautifulSoup
import config

class NewsSpider(scrapy.Spider):
    name = "middle_east_news"
    
    custom_settings = {
        "CONCURRENT_REQUESTS": config.MAX_WORKERS,
        "DOWNLOAD_DELAY": config.DELAY_BASE,
        "RANDOMIZE_DOWNLOAD_DELAY": True,
        "DOWNLOADER_MIDDLEWARES": {
            "scrapy.downloadermiddlewares.useragent.UserAgentMiddleware": None,
            "scrapy_user_agents.middlewares.RandomUserAgentMiddleware": 400,
        },
        "ITEM_PIPELINES": {
            "__main__.ValidationPipeline": 300,
        },
        "FEEDS": {
            f"{config.OUTPUT_DIR}/%(name)s.jsonl": {"format": "jsonlines", "encoding": "utf-8"},
        },
    }

    def start_requests(self):
        # Load URLs from DB or sitemaps (simplified for example)
        # In production, you'd integrate with your SQLite checkpointing
        for source, url_list in config.PREBUILT_URL_SOURCES.items():
            # Fetch URLs from GitHub raw
            yield scrapy.Request(url_list, callback=self.parse_url_list, meta={"source": source})

    def parse_url_list(self, response):
        source = response.meta["source"]
        urls = response.text.splitlines()
        for url in urls:
            if url.startswith("http"):
                yield scrapy.Request(url, callback=self.parse_article, meta={"source": source})

    def parse_article(self, response):
        source = response.meta["source"]
        soup = BeautifulSoup(response.text, "lxml")
        
        if "aljazeera" in source:
            data = extract_aljazeera(soup, response.url)
        else:
            data = extract_generic(soup, response.url, source)
        
        data["url"] = response.url
        data["source"] = source
        data["scraped_at"] = datetime.utcnow().isoformat() + "Z"
        
        yield data

class ValidationPipeline:
    def process_item(self, item, spider):
        try:
            if item.get("source") == "aljazeera_en":
                validated = AlJazeeraEnglishArticle(**item)
            else:
                validated = NewsArticle(**item)
            return validated.model_dump()
        except ValidationError as e:
            spider.logger.error(f"Validation failed for {item.get('url')}: {e}")
            raise scrapy.exceptions.DropItem(f"Validation failed: {e}")