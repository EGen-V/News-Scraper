#!/usr/bin/env python3
"""
JSONL Output Validator for Argus News Scraper

Validates output files for data quality, encoding, and completeness.
Generates detailed validation reports.

Usage:
    python3 validate_output.py output/
    python3 validate_output.py output/ --fix
    python3 validate_output.py output/ --source aljazeera_en

Author: ErebusTN
Date: 2026-04-10
"""

import json
import sys
import argparse
from pathlib import Path
from collections import defaultdict
from datetime import datetime
from typing import Dict, List, Any, Tuple

import config


class OutputValidator:
    """Validate JSONL output files from the scraper."""
    
    REQUIRED_FIELDS = [
        "source", "url", "title", "author", "publication_date",
        "article_content", "tags", "category", "breadcrumbs",
        "subhead", "summary", "wayback_snapshot", "scraped_at"
    ]
    
    def __init__(self, output_dir: str, fix_mode: bool = False):
        self.output_dir = Path(output_dir)
        self.fix_mode = fix_mode
        self.results = {}
        self.total_issues = 0
        
    def validate_all(self) -> Dict[str, Any]:
        """Validate all JSONL files in output directory."""
        print(f"Validating output directory: {self.output_dir}")
        print("=" * 70)
        
        jsonl_files = list(self.output_dir.glob("*.jsonl"))
        
        if not jsonl_files:
            print("No JSONL files found in output directory")
            return {}
        
        for filepath in jsonl_files:
            print(f"\nValidating {filepath.name}...")
            self.results[filepath.name] = self.validate_file(filepath)
        
        self.print_summary()
        return self.results
    
    def validate_file(self, filepath: Path) -> Dict[str, Any]:
        """Validate a single JSONL file."""
        result = {
            "filepath": str(filepath),
            "total_lines": 0,
            "valid_lines": 0,
            "issues": [],
            "stats": {
                "missing_fields": defaultdict(int),
                "short_content": 0,
                "invalid_dates": 0,
                "invalid_json": 0,
                "encoding_errors": 0,
                "duplicates": 0
            }
        }
        
        seen_urls = set()
        lines_to_keep = []
        
        try:
            with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
                for line_num, line in enumerate(f, 1):
                    result["total_lines"] += 1
                    
                    # Check encoding
                    if '\ufffd' in line:  # Replacement character
                        result["stats"]["encoding_errors"] += 1
                        result["issues"].append({
                            "line": line_num,
                            "error": "Encoding error detected"
                        })
                    
                    # Parse JSON
                    try:
                        data = json.loads(line.strip())
                    except json.JSONDecodeError as e:
                        result["stats"]["invalid_json"] += 1
                        result["issues"].append({
                            "line": line_num,
                            "error": f"Invalid JSON: {str(e)[:100]}"
                        })
                        continue
                    
                    # Check for duplicates
                    url = data.get("url", "")
                    if url in seen_urls:
                        result["stats"]["duplicates"] += 1
                        result["issues"].append({
                            "line": line_num,
                            "error": f"Duplicate URL: {url[:100]}"
                        })
                        continue
                    seen_urls.add(url)
                    
                    # Check required fields
                    missing = []
                    for field in self.REQUIRED_FIELDS:
                        if field not in data or data[field] is None:
                            missing.append(field)
                            result["stats"]["missing_fields"][field] += 1
                    
                    if missing:
                        result["issues"].append({
                            "line": line_num,
                            "error": f"Missing fields: {', '.join(missing)}"
                        })
                    
                    # Check content length
                    content = data.get("article_content", "")
                    if content and len(content) < 100:
                        result["stats"]["short_content"] += 1
                        result["issues"].append({
                            "line": line_num,
                            "error": f"Content too short: {len(content)} chars"
                        })
                    
                    # Validate date range
                    date_str = data.get("publication_date", "")
                    if date_str and not self._validate_date(date_str):
                        result["stats"]["invalid_dates"] += 1
                        result["issues"].append({
                            "line": line_num,
                            "error": f"Date out of range: {date_str}"
                        })
                    
                    # Count as valid if no critical issues
                    if not missing or (len(missing) <= 2 and "article_content" not in missing):
                        result["valid_lines"] += 1
                        if self.fix_mode:
                            lines_to_keep.append(line)
                    
        except Exception as e:
            result["issues"].append({
                "line": 0,
                "error": f"File read error: {str(e)}"
            })
        
        # Write fixed file if in fix mode
        if self.fix_mode and lines_to_keep and len(lines_to_keep) < result["total_lines"]:
            backup_path = filepath.with_suffix('.jsonl.bak')
            filepath.rename(backup_path)
            
            with open(filepath, 'w', encoding='utf-8') as f:
                for line in lines_to_keep:
                    f.write(line)
            
            result["fixed"] = True
            result["removed_lines"] = result["total_lines"] - len(lines_to_keep)
        
        self.total_issues += len(result["issues"])
        return result
    
    def _validate_date(self, date_str: str) -> bool:
        """Check if date is within the configured range."""
        try:
            from dateutil import parser as date_parser
            dt = date_parser.parse(date_str)
            year_from = int(config.DATE_FROM[:4])
            year_to = int(config.DATE_TO[:4])
            return year_from <= dt.year <= year_to
        except Exception:
            return False
    
    def print_summary(self):
        """Print validation summary."""
        print("\n" + "=" * 70)
        print("VALIDATION SUMMARY")
        print("=" * 70)
        
        total_articles = 0
        total_valid = 0
        
        for filename, result in self.results.items():
            total = result["total_lines"]
            valid = result["valid_lines"]
            total_articles += total
            total_valid += valid
            
            pct = (valid / total * 100) if total > 0 else 0
            print(f"\n{filename}:")
            print(f"  Total articles: {total}")
            print(f"  Valid articles: {valid} ({pct:.1f}%)")
            print(f"  Issues found: {len(result['issues'])}")
            
            if result["stats"]["missing_fields"]:
                print("  Missing fields:")
                for field, count in result["stats"]["missing_fields"].items():
                    print(f"    - {field}: {count}")
            
            if result["stats"]["short_content"] > 0:
                print(f"  Short content (<100 chars): {result['stats']['short_content']}")
            
            if result["stats"]["invalid_dates"] > 0:
                print(f"  Invalid dates: {result['stats']['invalid_dates']}")
            
            if result["stats"]["duplicates"] > 0:
                print(f"  Duplicate URLs: {result['stats']['duplicates']}")
            
            if result["stats"]["encoding_errors"] > 0:
                print(f"  Encoding errors: {result['stats']['encoding_errors']}")
        
        print("\n" + "-" * 70)
        print(f"TOTAL: {total_articles} articles, {total_valid} valid ({total_valid/total_articles*100:.1f}%)")
        print(f"TOTAL ISSUES: {self.total_issues}")
        
        if self.fix_mode:
            print("\nFixed files saved with .bak backups")
    
    def save_report(self, output_path: str = "validation_report.json"):
        """Save detailed report to JSON file."""
        report = {
            "validation_date": datetime.utcnow().isoformat() + "Z",
            "output_directory": str(self.output_dir),
            "total_issues": self.total_issues,
            "files": {}
        }
        
        for filename, result in self.results.items():
            report["files"][filename] = {
                "total_articles": result["total_lines"],
                "valid_articles": result["valid_lines"],
                "issue_count": len(result["issues"]),
                "stats": dict(result["stats"]),
                "issues": result["issues"][:100]  # Limit to first 100 issues
            }
        
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
        
        print(f"\nDetailed report saved to: {output_path}")


def main():
    parser = argparse.ArgumentParser(
        description="Validate JSONL output files from news scraper"
    )
    parser.add_argument(
        "output_dir",
        help="Directory containing JSONL files"
    )
    parser.add_argument(
        "--fix",
        action="store_true",
        help="Remove invalid lines and create fixed files"
    )
    parser.add_argument(
        "--source",
        help="Validate only files matching this source name"
    )
    parser.add_argument(
        "--report",
        default="validation_report.json",
        help="Output report file path"
    )
    
    args = parser.parse_args()
    
    output_dir = Path(args.output_dir)
    
    if not output_dir.exists():
        print(f"Error: Output directory not found: {output_dir}")
        sys.exit(1)
    
    validator = OutputValidator(str(output_dir), fix_mode=args.fix)
    
    # Filter by source if specified
    if args.source:
        pattern = f"{args.source}*.jsonl"
        jsonl_files = list(output_dir.glob(pattern))
        if not jsonl_files:
            print(f"No files found matching: {pattern}")
            sys.exit(1)
        print(f"Filtering by source: {args.source}")
    
    results = validator.validate_all()
    validator.save_report(args.report)
    
    # Exit with error code if issues found
    if validator.total_issues > 0:
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()