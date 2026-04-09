#!/usr/bin/env python3
"""
Progress Monitor for Middle East News Scraper

Real-time progress tracking with tqdm progress bars and live statistics.

Usage:
    # Integrated into scraper.py via:
    from monitor import ProgressMonitor
    monitor = ProgressMonitor(sources)
    monitor.start()
    # ... during scraping:
    monitor.update(source, 'done')  # or 'failed'
    monitor.finish()

Author: ErebusTN
Date: 2026-04-09
"""

import sys
import time
import threading
from collections import defaultdict
from datetime import datetime
from typing import Dict, List, Optional

try:
    from tqdm import tqdm
    TQDM_AVAILABLE = True
except ImportError:
    TQDM_AVAILABLE = False
    print("Warning: tqdm not installed. Install with: pip install tqdm")


class ProgressMonitor:
    """Real-time progress monitoring for the scraper."""
    
    def __init__(self, sources: List[str], total_urls: Optional[Dict[str, int]] = None):
        """
        Initialize progress monitor.
        
        Args:
            sources: List of source identifiers
            total_urls: Optional dict of {source: total_count} for progress bars
        """
        self.sources = sources
        self.total_urls = total_urls or {}
        
        # Statistics
        self.stats = defaultdict(lambda: {
            'done': 0,
            'failed': 0,
            'pending': 0,
            'wayback': 0,
            'bytes_downloaded': 0
        })
        
        # Timing
        self.start_time = None
        self.last_update_time = None
        
        # Progress bars
        self.bars = {}
        self.main_bar = None
        
        # Lock for thread safety
        self.lock = threading.Lock()
        
        # Running flag
        self.running = False
    
    def start(self, total_urls: Optional[Dict[str, int]] = None):
        """
        Start monitoring.
        
        Args:
            total_urls: Dict of {source: total_count}
        """
        if total_urls:
            self.total_urls = total_urls
        
        self.start_time = time.time()
        self.last_update_time = self.start_time
        self.running = True
        
        if TQDM_AVAILABLE:
            # Create main progress bar
            total = sum(self.total_urls.values()) if self.total_urls else None
            self.main_bar = tqdm(
                total=total,
                desc="Overall",
                unit="url",
                position=0,
                ncols=100,
                bar_format='{l_bar}{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}]'
            )
            
            # Create per-source bars
            for i, source in enumerate(self.sources, 1):
                total = self.total_urls.get(source)
                self.bars[source] = tqdm(
                    total=total,
                    desc=source[:15],
                    unit="url",
                    position=i,
                    ncols=100,
                    bar_format='{l_bar}{bar}| {n_fmt}/{total_fmt}'
                )
        else:
            print(f"\nStarted scraping at {datetime.now().strftime('%H:%M:%S')}")
            print("=" * 70)
    
    def update(self, source: str, status: str, bytes_count: int = 0, wayback: bool = False):
        """
        Update progress for a source.
        
        Args:
            source: Source identifier
            status: 'done' or 'failed'
            bytes_count: Bytes downloaded (optional)
            wayback: Whether Wayback Machine was used
        """
        with self.lock:
            if status in ('done', 'failed'):
                self.stats[source][status] += 1
            
            if wayback:
                self.stats[source]['wayback'] += 1
            
            self.stats[source]['bytes_downloaded'] += bytes_count
            
            # Update progress bars
            if TQDM_AVAILABLE:
                if source in self.bars:
                    self.bars[source].update(1)
                
                if self.main_bar:
                    self.main_bar.update(1)
            
            self.last_update_time = time.time()
    
    def get_stats(self) -> Dict[str, Dict[str, int]]:
        """Get current statistics."""
        with self.lock:
            return dict(self.stats)
    
    def get_elapsed_time(self) -> float:
        """Get elapsed time in seconds."""
        if not self.start_time:
            return 0
        return time.time() - self.start_time
    
    def get_rate(self) -> float:
        """Get processing rate (URLs per second)."""
        elapsed = self.get_elapsed_time()
        if elapsed == 0:
            return 0
        
        total = sum(s['done'] + s['failed'] for s in self.stats.values())
        return total / elapsed
    
    def get_eta(self, remaining: int) -> Optional[str]:
        """
        Get estimated time remaining.
        
        Args:
            remaining: Number of URLs remaining
            
        Returns:
            Human-readable ETA string or None
        """
        rate = self.get_rate()
        if rate == 0:
            return None
        
        seconds = remaining / rate
        
        if seconds < 60:
            return f"{int(seconds)}s"
        elif seconds < 3600:
            return f"{int(seconds / 60)}m {int(seconds % 60)}s"
        else:
            hours = int(seconds / 3600)
            minutes = int((seconds % 3600) / 60)
            return f"{hours}h {minutes}m"
    
    def print_summary(self):
        """Print summary statistics."""
        elapsed = self.get_elapsed_time()
        rate = self.get_rate()
        
        print("\n" + "=" * 70)
        print("SCRAPING SUMMARY")
        print("=" * 70)
        
        print(f"\nElapsed time: {self._format_time(elapsed)}")
        print(f"Processing rate: {rate:.2f} URLs/sec")
        
        print(f"\n{'Source':<20} {'Done':>8} {'Failed':>8} {'Wayback':>8} {'Bytes':>12}")
        print("-" * 70)
        
        total_done = 0
        total_failed = 0
        total_wayback = 0
        total_bytes = 0
        
        for source in self.sources:
            stats = self.stats[source]
            total_done += stats['done']
            total_failed += stats['failed']
            total_wayback += stats['wayback']
            total_bytes += stats['bytes_downloaded']
            
            bytes_str = self._format_bytes(stats['bytes_downloaded'])
            
            print(f"{source:<20} {stats['done']:>8,} {stats['failed']:>8,} "
                  f"{stats['wayback']:>8,} {bytes_str:>12}")
        
        print("-" * 70)
        total_bytes_str = self._format_bytes(total_bytes)
        print(f"{'TOTAL':<20} {total_done:>8,} {total_failed:>8,} "
              f"{total_wayback:>8,} {total_bytes_str:>12}")
        
        success_rate = (total_done / (total_done + total_failed) * 100 
                       if (total_done + total_failed) > 0 else 0)
        print(f"\nSuccess rate: {success_rate:.1f}%")
    
    def finish(self):
        """Finish monitoring and close progress bars."""
        self.running = False
        
        if TQDM_AVAILABLE:
            # Close all bars
            for bar in self.bars.values():
                bar.close()
            
            if self.main_bar:
                self.main_bar.close()
        
        self.print_summary()
    
    def _format_time(self, seconds: float) -> str:
        """Format seconds into human-readable time."""
        if seconds < 60:
            return f"{int(seconds)} seconds"
        elif seconds < 3600:
            minutes = int(seconds / 60)
            secs = int(seconds % 60)
            return f"{minutes}m {secs}s"
        else:
            hours = int(seconds / 3600)
            minutes = int((seconds % 3600) / 60)
            return f"{hours}h {minutes}m"
    
    def _format_bytes(self, bytes_count: int) -> str:
        """Format bytes into human-readable size."""
        for unit in ['B', 'KB', 'MB', 'GB']:
            if bytes_count < 1024:
                return f"{bytes_count:.1f}{unit}"
            bytes_count /= 1024
        return f"{bytes_count:.1f}TB"


class LiveStatsDisplay:
    """Alternative display for systems without tqdm."""
    
    def __init__(self, sources: List[str]):
        self.sources = sources
        self.stats = defaultdict(lambda: {'done': 0, 'failed': 0})
        self.start_time = None
        self.last_print_time = None
        self.print_interval = 5  # seconds
    
    def start(self):
        """Start display."""
        self.start_time = time.time()
        self.last_print_time = self.start_time
        print("\n" + "=" * 70)
        print("Starting scraper...")
    
    def update(self, source: str, status: str):
        """Update stats."""
        self.stats[source][status] += 1
        
        # Print every N seconds
        if time.time() - self.last_print_time >= self.print_interval:
            self.print_progress()
            self.last_print_time = time.time()
    
    def print_progress(self):
        """Print current progress."""
        elapsed = time.time() - self.start_time
        
        total_done = sum(s['done'] for s in self.stats.values())
        total_failed = sum(s['failed'] for s in self.stats.values())
        total = total_done + total_failed
        
        rate = total / elapsed if elapsed > 0 else 0
        
        print(f"\r[{datetime.now().strftime('%H:%M:%S')}] "
              f"Processed: {total:,} | "
              f"Done: {total_done:,} | "
              f"Failed: {total_failed:,} | "
              f"Rate: {rate:.1f}/s", end='')
    
    def finish(self):
        """Finish display."""
        print()  # New line after progress
        
        elapsed = time.time() - self.start_time
        
        print("\n" + "=" * 70)
        print("SCRAPING COMPLETE")
        print("=" * 70)
        
        print(f"\nElapsed time: {int(elapsed)} seconds")
        
        for source in self.sources:
            stats = self.stats[source]
            print(f"{source}: done={stats['done']:,} failed={stats['failed']:,}")


def main():
    """Demo/test for progress monitor."""
    import random
    
    print("Progress Monitor Demo")
    print("=" * 70)
    
    sources = ['aljazeera_en', 'alarabiya_en', 'arabnews', 'bbc_arabic']
    total_urls = {s: random.randint(50, 200) for s in sources}
    
    monitor = ProgressMonitor(sources, total_urls)
    monitor.start()
    
    # Simulate processing
    for source in sources:
        count = total_urls[source]
        for i in range(count):
            time.sleep(0.01)  # Simulate processing
            
            status = 'done' if random.random() > 0.1 else 'failed'
            wayback = random.random() > 0.9
            bytes_count = random.randint(5000, 50000)
            
            monitor.update(source, status, bytes_count, wayback)
    
    monitor.finish()


if __name__ == "__main__":
    main()