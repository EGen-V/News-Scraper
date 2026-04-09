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
    """Test database initialization."""
    print("\nTesting database...")
    
    try:
        from scraper import init_db, get_stats
        import sqlite3
        
        # Initialize database
        conn = init_db()
        print("  Database initialized: OK")
        
        # Test stats query
        stats = get_stats(conn)
        print(f"  Stats query: OK (found {len(stats)} sources)")
        
        conn.close()
        print("  Database closed: OK")
        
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

def main():
    """Run all tests."""
    print("=" * 70)
    print("Scraper Test Suite")
    print("=" * 70)
    
    results = []
    
    # Run tests
    results.append(('Imports', test_imports()))
    results.append(('Config', test_config()))
    results.append(('Directory Structure', test_directory_structure()))
    results.append(('Database', test_database()))
    
    # Summary
    print("\n" + "=" * 70)
    print("Test Summary")
    print("=" * 70)
    
    passed = sum(1 for _, r in results if r)
    total = len(results)
    
    for name, result in results:
        status = "PASS" if result else "FAIL"
        print(f"  {name}: {status}")
    
    print(f"\nTotal: {passed}/{total} tests passed")
    
    if passed == total:
        print("\nAll tests passed! Ready to run scraper.")
        return 0
    else:
        print("\nSome tests failed. Check errors above.")
        return 1

if __name__ == "__main__":
    sys.exit(main())