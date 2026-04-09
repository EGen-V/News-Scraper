#!/usr/bin/env python3
"""
Database Tools for Middle East News Scraper

Utilities for inspecting, managing, and recovering scraper progress.

Usage:
    python3 db_tools.py stats
    python3 db_tools.py failed --source aljazeera_en
    python3 db_tools.py retry-failed --source aljazeera_en
    python3 db_tools.py reset --source aljazeera_en
    python3 db_tools.py export --output progress.csv
    python3 db_tools.py import --file new_urls.csv
    python3 db_tools.py duplicates
    python3 db_tools.py vacuum

Author: ErebusTN
Date: 2026-04-09
"""

import sqlite3
import sys
import argparse
import csv
from pathlib import Path
from collections import defaultdict
from typing import Optional, List, Tuple
import config


class DatabaseTools:
    """Tools for managing scraper progress database."""
    
    def __init__(self, db_path: str = None):
        self.db_path = db_path or config.DB_PATH
        self.conn = None
        
    def connect(self):
        """Connect to database."""
        if not Path(self.db_path).exists():
            print(f"Error: Database not found at {self.db_path}")
            print("Run the scraper first to initialize the database")
            sys.exit(1)
        
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        
    def close(self):
        """Close database connection."""
        if self.conn:
            self.conn.close()
    
    def show_stats(self):
        """Display current scraping statistics."""
        print("\n" + "=" * 70)
        print("SCRAPER PROGRESS STATISTICS")
        print("=" * 70)
        
        cursor = self.conn.cursor()
        
        # Overall stats
        cursor.execute("""
            SELECT 
                COUNT(*) as total,
                SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END) as done,
                SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) as failed,
                SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) as pending
            FROM scrape_progress
        """)
        
        row = cursor.fetchone()
        print(f"\nOVERALL:")
        print(f"  Total URLs:  {row['total']:,}")
        print(f"  Completed:   {row['done']:,} ({row['done']/row['total']*100:.1f}%)")
        print(f"  Failed:      {row['failed']:,} ({row['failed']/row['total']*100:.1f}%)")
        print(f"  Pending:     {row['pending']:,} ({row['pending']/row['total']*100:.1f}%)")
        
        # Per-source stats
        cursor.execute("""
            SELECT 
                source,
                COUNT(*) as total,
                SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END) as done,
                SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) as failed,
                SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) as pending,
                SUM(CASE WHEN wayback_used = 1 THEN 1 ELSE 0 END) as wayback
            FROM scrape_progress
            GROUP BY source
            ORDER BY source
        """)
        
        print("\nBY SOURCE:")
        print(f"{'Source':<20} {'Total':>8} {'Done':>8} {'Failed':>8} {'Pending':>8} {'Wayback':>8}")
        print("-" * 70)
        
        for row in cursor.fetchall():
            print(f"{row['source']:<20} {row['total']:>8,} {row['done']:>8,} "
                  f"{row['failed']:>8,} {row['pending']:>8,} {row['wayback']:>8,}")
        
        # Recent activity
        cursor.execute("""
            SELECT COUNT(*) as count
            FROM scrape_progress
            WHERE last_attempt >= datetime('now', '-1 hour')
        """)
        
        recent = cursor.fetchone()['count']
        print(f"\nRECENT ACTIVITY:")
        print(f"  URLs processed in last hour: {recent:,}")
        
        # Database size
        db_size = Path(self.db_path).stat().st_size / (1024 * 1024)
        print(f"\nDATABASE INFO:")
        print(f"  Path: {self.db_path}")
        print(f"  Size: {db_size:.2f} MB")
    
    def list_failed(self, source: Optional[str] = None, limit: int = 100):
        """List failed URLs."""
        print("\n" + "=" * 70)
        print("FAILED URLs")
        print("=" * 70)
        
        cursor = self.conn.cursor()
        
        if source:
            cursor.execute("""
                SELECT url, source, http_status, error_msg, last_attempt
                FROM scrape_progress
                WHERE source = ? AND status = 'failed'
                ORDER BY last_attempt DESC
                LIMIT ?
            """, (source, limit))
        else:
            cursor.execute("""
                SELECT url, source, http_status, error_msg, last_attempt
                FROM scrape_progress
                WHERE status = 'failed'
                ORDER BY last_attempt DESC
                LIMIT ?
            """, (limit,))
        
        rows = cursor.fetchall()
        
        if not rows:
            print("\nNo failed URLs found")
            return []
        
        print(f"\nShowing {len(rows)} most recent failures:\n")
        print(f"{'URL':<60} {'Status':>6} {'Error':<30}")
        print("-" * 100)
        
        for row in rows:
            url_short = row['url'][:58] + '..' if len(row['url']) > 60 else row['url']
            error_short = (row['error_msg'][:28] + '..') if row['error_msg'] and len(row['error_msg']) > 30 else (row['error_msg'] or 'N/A')
            print(f"{url_short:<60} {row['http_status']:>6} {error_short:<30}")
        
        return rows
    
    def retry_failed(self, source: Optional[str] = None):
        """Reset failed URLs to pending status for retry."""
        cursor = self.conn.cursor()
        
        if source:
            cursor.execute("""
                UPDATE scrape_progress
                SET status = 'pending', error_msg = NULL, last_attempt = NULL
                WHERE source = ? AND status = 'failed'
            """, (source,))
        else:
            cursor.execute("""
                UPDATE scrape_progress
                SET status = 'pending', error_msg = NULL, last_attempt = NULL
                WHERE status = 'failed'
            """)
        
        affected = cursor.rowcount
        self.conn.commit()
        
        print(f"\nReset {affected:,} failed URLs to pending status")
        print("These URLs will be retried on next scraper run")
        
        return affected
    
    def reset_source(self, source: str):
        """Delete all progress for a source (re-scrape from scratch)."""
        if not source:
            print("Error: --source parameter required")
            return 0
        
        cursor = self.conn.cursor()
        
        # Get count before deletion
        cursor.execute(
            "SELECT COUNT(*) as count FROM scrape_progress WHERE source = ?",
            (source,)
        )
        count = cursor.fetchone()['count']
        
        # Confirm
        print(f"\nThis will delete ALL {count:,} URLs for source: {source}")
        response = input("Are you sure? (yes/no): ")
        
        if response.lower() != 'yes':
            print("Cancelled")
            return 0
        
        # Delete
        cursor.execute("DELETE FROM scrape_progress WHERE source = ?", (source,))
        self.conn.commit()
        
        print(f"\nDeleted {count:,} URLs for {source}")
        print("Re-run scraper to fetch URLs from scratch")
        
        return count
    
    def export_progress(self, output_path: str):
        """Export progress to CSV file."""
        print(f"\nExporting progress to: {output_path}")
        
        cursor = self.conn.cursor()
        cursor.execute("""
            SELECT source, url, status, http_status, error_msg, 
                   wayback_used, last_attempt
            FROM scrape_progress
            ORDER BY source, status
        """)
        
        rows = cursor.fetchall()
        
        with open(output_path, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(['source', 'url', 'status', 'http_status', 
                           'error_msg', 'wayback_used', 'last_attempt'])
            
            for row in rows:
                writer.writerow([
                    row['source'],
                    row['url'],
                    row['status'],
                    row['http_status'],
                    row['error_msg'],
                    row['wayback_used'],
                    row['last_attempt']
                ])
        
        print(f"Exported {len(rows):,} URLs")
        return len(rows)
    
    def import_urls(self, input_path: str):
        """Import URLs from CSV file."""
        print(f"\nImporting URLs from: {input_path}")
        
        if not Path(input_path).exists():
            print(f"Error: File not found: {input_path}")
            return 0
        
        cursor = self.conn.cursor()
        imported = 0
        
        with open(input_path, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            
            for row in reader:
                source = row.get('source')
                url = row.get('url')
                
                if not source or not url:
                    continue
                
                try:
                    cursor.execute(
                        """
                        INSERT OR IGNORE INTO scrape_progress 
                        (source, url, status) VALUES (?, ?, 'pending')
                        """,
                        (source, url)
                    )
                    
                    if cursor.rowcount > 0:
                        imported += 1
                        
                        if imported % 1000 == 0:
                            self.conn.commit()
                            print(f"  Imported {imported:,} URLs...")
                
                except Exception as e:
                    print(f"  Error importing {url}: {e}")
        
        self.conn.commit()
        print(f"\nImported {imported:,} new URLs")
        return imported
    
    def find_duplicates(self):
        """Find duplicate URLs across sources."""
        print("\n" + "=" * 70)
        print("DUPLICATE URLS")
        print("=" * 70)
        
        cursor = self.conn.cursor()
        
        cursor.execute("""
            SELECT url, GROUP_CONCAT(source, ', ') as sources, COUNT(*) as count
            FROM scrape_progress
            GROUP BY url
            HAVING count > 1
            ORDER BY count DESC
            LIMIT 100
        """)
        
        rows = cursor.fetchall()
        
        if not rows:
            print("\nNo duplicate URLs found")
            return []
        
        print(f"\nFound {len(rows)} duplicate URLs (showing first 100):\n")
        print(f"{'URL':<60} {'Count':>6} {'Sources':<30}")
        print("-" * 100)
        
        for row in rows:
            url_short = row['url'][:58] + '..' if len(row['url']) > 60 else row['url']
            sources_short = row['sources'][:28] + '..' if len(row['sources']) > 30 else row['sources']
            print(f"{url_short:<60} {row['count']:>6} {sources_short:<30}")
        
        # Get total count
        cursor.execute("""
            SELECT COUNT(DISTINCT url) as count
            FROM (
                SELECT url
                FROM scrape_progress
                GROUP BY url
                HAVING COUNT(*) > 1
            )
        """)
        
        total = cursor.fetchone()['count']
        print(f"\nTotal duplicate URLs: {total:,}")
        
        return rows
    
    def vacuum_database(self):
        """Vacuum database to reclaim space and optimize."""
        print("\nVacuuming database...")
        
        # Get size before
        size_before = Path(self.db_path).stat().st_size / (1024 * 1024)
        
        cursor = self.conn.cursor()
        cursor.execute("VACUUM")
        
        # Get size after
        size_after = Path(self.db_path).stat().st_size / (1024 * 1024)
        
        print(f"Database size before: {size_before:.2f} MB")
        print(f"Database size after:  {size_after:.2f} MB")
        print(f"Space reclaimed: {size_before - size_after:.2f} MB")
    
    def clear_pending(self, source: Optional[str] = None):
        """Clear pending URLs (useful for re-fetching URL lists)."""
        cursor = self.conn.cursor()
        
        if source:
            cursor.execute(
                "DELETE FROM scrape_progress WHERE source = ? AND status = 'pending'",
                (source,)
            )
        else:
            cursor.execute("DELETE FROM scrape_progress WHERE status = 'pending'")
        
        affected = cursor.rowcount
        self.conn.commit()
        
        print(f"\nCleared {affected:,} pending URLs")
        return affected


def main():
    parser = argparse.ArgumentParser(
        description="Database tools for news scraper progress management"
    )
    
    subparsers = parser.add_subparsers(dest='command', help='Command to run')
    
    # Stats command
    subparsers.add_parser('stats', help='Show scraping statistics')
    
    # Failed command
    failed_parser = subparsers.add_parser('failed', help='List failed URLs')
    failed_parser.add_argument('--source', help='Filter by source')
    failed_parser.add_argument('--limit', type=int, default=100, help='Max results')
    
    # Retry failed command
    retry_parser = subparsers.add_parser('retry-failed', help='Retry failed URLs')
    retry_parser.add_argument('--source', help='Filter by source')
    
    # Reset command
    reset_parser = subparsers.add_parser('reset', help='Reset source progress')
    reset_parser.add_argument('--source', required=True, help='Source to reset')
    
    # Export command
    export_parser = subparsers.add_parser('export', help='Export progress to CSV')
    export_parser.add_argument('--output', default='progress.csv', help='Output file')
    
    # Import command
    import_parser = subparsers.add_parser('import', help='Import URLs from CSV')
    import_parser.add_argument('--file', required=True, help='Input CSV file')
    
    # Duplicates command
    subparsers.add_parser('duplicates', help='Find duplicate URLs')
    
    # Vacuum command
    subparsers.add_parser('vacuum', help='Vacuum database')
    
    # Clear pending command
    clear_parser = subparsers.add_parser('clear-pending', help='Clear pending URLs')
    clear_parser.add_argument('--source', help='Filter by source')
    
    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        sys.exit(1)
    
    # Initialize tools
    tools = DatabaseTools()
    tools.connect()
    
    try:
        if args.command == 'stats':
            tools.show_stats()
        
        elif args.command == 'failed':
            tools.list_failed(args.source, args.limit)
        
        elif args.command == 'retry-failed':
            tools.retry_failed(args.source)
        
        elif args.command == 'reset':
            tools.reset_source(args.source)
        
        elif args.command == 'export':
            tools.export_progress(args.output)
        
        elif args.command == 'import':
            tools.import_urls(args.file)
        
        elif args.command == 'duplicates':
            tools.find_duplicates()
        
        elif args.command == 'vacuum':
            tools.vacuum_database()
        
        elif args.command == 'clear-pending':
            tools.clear_pending(args.source)
    
    finally:
        tools.close()


if __name__ == "__main__":
    main()