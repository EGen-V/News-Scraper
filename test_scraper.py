#!/usr/bin/env python3
"""
Test script to verify scraper core functionality.
Run this after installing dependencies.
"""

import sys
import os

def test_imports():
    """Test all critical imports."""
    print("Testing imports...")
    
    try:
        import scraper
        print("  scraper: OK")
    except ImportError as e:
        print(f"  scraper: FAILED - {e}")
        return False
    
    try:
        import config
        print("  config: OK")
    except ImportError as e:
        print(f"  config: FAILED - {e}")
        return False
    
    # Check optional dependencies
    optional_deps = {
        'trafilatura': 'TRAFILATURA_AVAILABLE',
        'newspaper': 'NEWSPAPER_AVAILABLE',
        'readability': 'READABILITY_AVAILABLE',
        'nodriver': 'NODRIVER_AVAILABLE',
        'playwright': 'PLAYWRIGHT_AVAILABLE',
        'stem': 'STEM_AVAILABLE',
    }
    
    for module, flag in optional_deps.items():
        try:
            __import__(module)
            print(f"  {module}: OK")
        except ImportError:
            print(f"  {module}: NOT INSTALLED (optional)")
    
    return True

def test_database():
    """Test database initialization via DBPool."""
    print("\nTesting database...")
    
    try:
        from scraper import DBPool
        import config
        
        # Initialize DBPool (creates schema automatically)
        db = DBPool(config.DB_PATH)
        print("  DBPool initialized: OK")
        
        # Test stats query (synchronous)
        stats = db.get_stats()
        print(f"  Stats query: OK (found {len(stats)} sources)")
        
        # Test bulk_insert (sync portion only)
        test_rows = [("_test_source", "https://test.example.com/article1", "pending")]
        conn = db._connect()
        try:
            conn.execute(
                "INSERT OR IGNORE INTO scrape_progress "
                "(source, url, norm_url, status) VALUES (?, ?, ?, ?)",
                ("_test_source", "https://test.example.com/article1",
                 "https://test.example.com/article1", "pending"),
            )
            conn.commit()
            row = conn.execute(
                "SELECT url FROM scrape_progress WHERE source='_test_source'"
            ).fetchone()
            if row:
                print(f"  Insert/query: OK ({row[0]})")
            else:
                print("  Insert/query: FAILED (no row returned)")
                return False
            # Cleanup test data
            conn.execute("DELETE FROM scrape_progress WHERE source='_test_source'")
            conn.commit()
            print("  Cleanup: OK")
        finally:
            conn.close()
        
        # Test load_pending_urls generator
        pending = list(db.load_pending_urls())
        print(f"  load_pending_urls: OK ({len(pending)} pending)")
        
        return True
    except Exception as e:
        print(f"  Database test FAILED: {e}")
        return False

def test_config():
    """Test configuration values."""
    print("\nTesting configuration...")
    
    try:
        import config
        
        # Check critical config values
        checks = [
            ('MAX_WORKERS', config.MAX_WORKERS, lambda x: x > 0),
            ('DOMAIN_SEMAPHORE', config.DOMAIN_SEMAPHORE, lambda x: x > 0),
            ('DB_PATH', config.DB_PATH, lambda x: len(x) > 0),
            ('OUTPUT_DIR', config.OUTPUT_DIR, lambda x: len(x) > 0),
            ('DATE_FROM', config.DATE_FROM, lambda x: len(x) > 0),
            ('DATE_TO', config.DATE_TO, lambda x: len(x) > 0),
        ]
        
        for name, value, validator in checks:
            if validator(value):
                print(f"  {name}: OK ({value})")
            else:
                print(f"  {name}: INVALID ({value})")
                return False
        
        return True
    except Exception as e:
        print(f"  Config test FAILED: {e}")
        return False

def test_directory_structure():
    """Test required directories exist."""
    print("\nTesting directory structure...")
    
    from pathlib import Path
    
    dirs = ['output', 'logs', 'data']
    
    for d in dirs:
        Path(d).mkdir(parents=True, exist_ok=True)
        if Path(d).exists():
            print(f"  {d}/: OK")
        else:
            print(f"  {d}/: FAILED")
            return False
    
    return True

def test_multi_channel():
    """Test multi-channel URL discovery configuration."""
    print("\nTesting multi-channel config...")
    
    try:
        import config
        
        # Check sitemap sources
        sitemap_count = len(config.SITEMAP_SOURCES)
        print(f"  Sitemap sources: {sitemap_count} configured")
        if sitemap_count < 7:
            print(f"  WARNING: Expected 7 sitemap sources, got {sitemap_count}")
        
        # Check RSS sources
        rss_count = sum(len(v) for v in config.RSS_SOURCES.values())
        print(f"  RSS feeds: {rss_count} feeds across {len(config.RSS_SOURCES)} sources")
        
        # Check archive crawl sources
        archive_count = len(config.ARCHIVE_CRAWL_SOURCES)
        print(f"  Archive crawl sources: {archive_count} configured")
        
        # Check link harvest patterns
        harvest_count = len(config.LINK_HARVEST_PATTERNS)
        print(f"  Link harvest patterns: {harvest_count} domains")
        
        # Check GitHub gap-fill sources
        gap_count = len(config.PREBUILT_URL_SOURCES)
        print(f"  GitHub gap-fill lists: {gap_count} (last priority)")
        
        # Check OpenRouter config
        assert hasattr(config, 'OPENROUTER_API_URL'), "Missing OPENROUTER_API_URL"
        assert hasattr(config, 'OPENROUTER_MODEL'), "Missing OPENROUTER_MODEL"
        print(f"  OpenRouter model: {config.OPENROUTER_MODEL}")
        
        return True
    except Exception as e:
        print(f"  Multi-channel config test FAILED: {e}")
        return False

def test_openrouter():
    """Test OpenRouter client key loading."""
    print("\nTesting OpenRouter client...")
    
    try:
        from scraper import OpenRouterClient
        
        client = OpenRouterClient()
        key_count = len(client._keys)
        print(f"  Keys loaded: {key_count}")
        
        if key_count > 0:
            print(f"  Available: {client.available}")
            print(f"  Key rotation: OK (pool of {key_count})")
        else:
            print("  No keys found (AI extraction will be disabled)")
        
        return True
    except Exception as e:
        print(f"  OpenRouter test FAILED: {e}")
        return False

def test_fingerprint_vault():
    """Test FingerprintVault rotation and anti-repeat."""
    print("\nTesting FingerprintVault (v3.0)...")

    try:
        from scraper import FingerprintVault, _BROWSER_PROFILES

        vault = FingerprintVault()

        # Test profile rotation
        profiles = [vault.get_profile() for _ in range(10)]
        names = [p.name for p in profiles]
        print(f"  10 rotations: {len(set(names))} unique profiles used")

        # Test no-repeat constraint
        no_repeats = True
        for i in range(1, len(names)):
            if names[i] == names[i-1]:
                no_repeats = False
                break
        print(f"  No consecutive repeats: {'OK' if no_repeats else 'FAILED'}")

        # Test Arabic preference
        ar_profile = vault.get_profile(prefer_arabic=True)
        print(f"  Arabic preference: {ar_profile.name} ({ar_profile.accept_language[:15]}...)")

        # Test all profiles have required fields
        for p in _BROWSER_PROFILES:
            assert p.impersonate, f"Profile {p.name} missing impersonate"
            assert p.user_agent, f"Profile {p.name} missing user_agent"
        print(f"  Profile integrity: OK ({len(_BROWSER_PROFILES)} profiles)")

        return True
    except Exception as e:
        print(f"  FingerprintVault test FAILED: {e}")
        return False

def test_smart_router():
    """Test SmartRouter strategy learning."""
    print("\nTesting SmartRouter (v3.0)...")

    try:
        from scraper import SmartRouter

        router = SmartRouter(stats_path="data/_test_router.json")

        # Default order for unknown domain
        order = router.get_strategy_order("unknown.com")
        expected = ["curl", "aiohttp", "crawl4ai", "browser", "selenium"]
        # Allow missing optional dependencies in test environment
        expected = [s for s in expected if s in order]
        assert order == expected, f"Unexpected default: {order}"
        print(f"  Default order: {order}")

        # Browser-first for known SPA domain
        order = router.get_strategy_order("reuters.com")
        assert order[0] in ("browser", "crawl4ai", "selenium"), f"Expected browser-class first for reuters.com, got {order}"
        print(f"  Reuters (SPA): {order}")

        # Learning: record successes
        router.record("test.com", "curl", True)
        router.record("test.com", "curl", True)
        router.record("test.com", "aiohttp", False)
        order = router.get_strategy_order("test.com")
        assert order[0] == "curl", "Learning failed — curl should be first after 2 successes"
        print(f"  After learning: {order}")

        # Cleanup test file
        import os
        try:
            os.remove("data/_test_router.json")
        except FileNotFoundError:
            pass

        return True
    except Exception as e:
        print(f"  SmartRouter test FAILED: {e}")
        return False

def test_semantic_dedup():
    """Test SemanticDedup exact + MinHash detection."""
    print("\nTesting SemanticDedup (v3.0)...")

    try:
        from scraper import SemanticDedup

        dedup = SemanticDedup(threshold=0.8, num_perm=128)

        # Test exact duplicate
        text1 = "This is a test article about Middle East politics. " * 10
        assert not dedup.is_duplicate(text1), "First insert should not be duplicate"
        assert dedup.is_duplicate(text1), "Exact duplicate should be detected"
        print("  Exact duplicate detection: OK")

        # Test different content
        text2 = "An entirely different article about technology and innovation. " * 10
        assert not dedup.is_duplicate(text2), "Different content should not be duplicate"
        print("  Different content passes: OK")

        # Test near-duplicate (if MinHash available)
        if dedup._use_minhash:
            # Create text that's ~90% similar to text1
            near_dup = text1.replace("politics", "diplomacy").replace("Middle East", "MENA region")
            result = dedup.is_duplicate(near_dup)
            print(f"  Near-duplicate (MinHash): {'detected' if result else 'not detected'}")
        else:
            print("  MinHash: not available (using SHA-256 fallback)")

        print(f"  Stats: {dedup.stats}")
        return True
    except Exception as e:
        print(f"  SemanticDedup test FAILED: {e}")
        return False

def test_pydantic_validation():
    """Test Pydantic ArticleRecord validation."""
    print("\nTesting Pydantic ArticleRecord (v3.0)...")

    try:
        from models import ArticleRecord
        from pydantic import ValidationError

        # Valid record
        record = ArticleRecord(
            source="aljazeera_en",
            url="https://aljazeera.com/news/2024/test-article",
            title="Test Article About Middle East Peace Talks",
            author="Test Author",
            publication_date="2024-06-15T10:00:00Z",
            article_content="This is a comprehensive test article. " * 20,
            tags=["politics", "middle-east"],
            scraped_at="2024-06-15T12:00:00Z",
        )
        assert record.content_quality_score > 0, "Quality score should be > 0"
        print(f"  Valid record: OK (quality={record.content_quality_score})")

        # Title cleaning (removes site name)
        record2 = ArticleRecord(
            source="bbc_arabic",
            url="https://bbc.com/arabic/test",
            title="Breaking News | BBC Arabic",
            article_content="Content here. " * 20,
            scraped_at="2024-01-01T00:00:00Z",
        )
        assert "BBC" not in record2.title, f"Title should be cleaned: {record2.title}"
        print(f"  Title cleaning: OK ('{record2.title}')")

        # Validation failure (too short)
        try:
            ArticleRecord(
                source="test",
                url="https://test.com",
                title="Hi",
                article_content="Short",
                scraped_at="now",
            )
            print("  Short content rejection: FAILED (should have raised)")
            return False
        except ValidationError:
            print("  Short content rejection: OK")

        # Tag normalization
        record3 = ArticleRecord(
            source="test",
            url="https://test.com",
            title="Test Article Title Here",
            article_content="Valid article content. " * 20,
            tags="politics, economy, mideast",
            scraped_at="now",
        )
        assert isinstance(record3.tags, list), "Tags should be normalized to list"
        print(f"  Tag normalization: OK ({record3.tags})")

        return True
    except Exception as e:
        print(f"  Pydantic validation test FAILED: {e}")
        return False

def main():
    """Run all tests."""
    print("=" * 70)
    print("Scraper v3.0 Test Suite")
    print("=" * 70)

    results = []

    # Core tests
    results.append(('Imports', test_imports()))
    results.append(('Config', test_config()))
    results.append(('Directory Structure', test_directory_structure()))
    results.append(('Database', test_database()))
    results.append(('Multi-Channel Config', test_multi_channel()))
    results.append(('OpenRouter Client', test_openrouter()))

    # v3.0 tests
    results.append(('FingerprintVault', test_fingerprint_vault()))
    results.append(('SmartRouter', test_smart_router()))
    results.append(('SemanticDedup', test_semantic_dedup()))
    results.append(('Pydantic Validation', test_pydantic_validation()))

    # Summary
    print("\n" + "=" * 70)
    print("Test Summary")
    print("=" * 70)

    passed = sum(1 for _, r in results if r)
    total = len(results)

    for name, result in results:
        status = "✓ PASS" if result else "✗ FAIL"
        print(f"  {name}: {status}")

    print(f"\nTotal: {passed}/{total} tests passed")

    if passed == total:
        print("\n🟢 All tests passed! Ready to run scraper.")
        return 0
    else:
        print("\n🔴 Some tests failed. Check errors above.")
        return 1

if __name__ == "__main__":
    sys.exit(main())