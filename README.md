<p align="center">
  <img src="static/logo.png" alt="Argus News Scraper Logo" width="400">
</p>

# 👁️ Argus News Scraper v1.1

<div align="center">

![Python Version](https://img.shields.io/badge/python-3.10%2B-blue.svg)
![License](https://img.shields.io/badge/license-MIT-green.svg)
![Status](https://img.shields.io/badge/build-passing-brightgreen.svg)
![AI Features](https://img.shields.io/badge/AI-OpenRouter-magenta)

</div>

> **Argus:** In Greek mythology, Argus Panoptes was a giant with a hundred eyes, renowned as the ultimate, unblinking watchman. Much like its namesake, this tool relentlessly observes and captures data across millions of endpoints without ever missing a detail.

---

## 📖 Executive Summary
**Argus** is a production-grade, high-throughput asynchronous news scraper tailored for the Middle East region. It specializes in extracting meaningful data from protected news outlets while filtering out noise (sports, entertainment, tech). By leveraging advanced anti-detection measures and AI-driven metadata enrichment, Argus provides researchers with clean, structured datasets in both `.jsonl` and auto-paginated `.xlsx` formats.

---

## 🚀 Key Features

- **👁️ Panoptic Coverage**: Simultaneously tracks 7 major Middle East publications with unblinking precision.
- **🛡️ 7-Layer Fetch Architecture**: Adaptive routing between `curl_cffi`, `aiohttp`, `Crawl4AI`, `Playwright Stealth`, `Selenium`, `BeautifulSoup` + `LXML`, and `AI Extraction`.
- **🚦 AutoThrottle & SmartRouter**: Scrapy-inspired adaptive rate limiting based on dynamic server latency, combined with historical strategy learning.
- **🧠 Caveman AI Extraction**: Fallback NLP chain utilizing OpenRouter to autonomously categorize and tag articles when metadata is missing.
- **🍪 SessionCache**: Drastically reduces browser overhead by capturing and reusing clearance cookies for standard HTTP requests.
- **📉 Semantic Deduplication**: MinHash LSH detection ensures your dataset contains unique content, not near-duplicate reports.

---

## 🛠️ Installation & Setup

### 1. Requirements
- Python 3.10+
- Chromium (for Playwright/Selenium)
- Redis (Optional, for advanced caching)
- Tor (Optional, for IP rotation)

### 2. Getting Started
```bash
# Clone the repository
git clone https://github.com/ErebusTN/argus-scraper.git
cd argus-scraper

# Install dependencies
pip install -r requirements.txt

# Setup Playwright
playwright install chromium

# Launch the Argus pipeline
chmod +x run.sh
./run.sh
```

> [!TIP]
> **New to Argus?** For a comprehensive step-by-step setup and troubleshooting guide, please refer to the [Quick Start Guide](QUICKSTART.md).

---

## 📋 Configuration
Edit `config.py` to tune the engine to your environment:
- `MAX_WORKERS`: Adjust concurrency intensity.
- `CATEGORY_BLACKLIST`: Filter out specific topics (default: sport, health, tech, etc.).
- `DATE_FROM` / `DATE_TO`: Define your archival window.

---

## 🖥️ Visual Logging
Argus features a high-visibility, color-coded console output designed for long-running monitoring sessions.

```text
20:45:00 ℹ SemanticDedup: Active (threshold=0.8)
20:45:01 ℹ 🚀 ARGUS SCRAPER v1.1 | Target: Multiple Sources
20:45:01 ✓ [200] Processed: /world/middle-east/2026-04.html
20:45:02 ⚠ WAYBACK: snapshot=20231105
20:45:03 ✗ [404] Failed to retrieve: /dead-link...
20:45:04 ✓ [200] Processed: /world/middle-east/news (1,842 chars)
```

---

## 📊 Data Output
All data is stored in the `output/` directory as:
- **`.jsonl`**: Raw structured records.
- **`.xlsx`**: Formatted spreadsheet partitioned into 1,000,000 row segments.

---
## 📜 License
<div align="center">

MIT License. Built for researchers and data enthusiasts.

</div>
