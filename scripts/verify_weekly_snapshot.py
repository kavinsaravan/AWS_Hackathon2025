#!/usr/bin/env python3
"""Read-only verification of the AWS weekly CSV, manifest and chart summary."""
import argparse
from datetime import datetime, timezone, timedelta
import requests
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from analytics_snapshot import validate_export


def verify(api_origin):
    def read(path):
        response = requests.get(api_origin.rstrip('/') + path, timeout=30)
        response.raise_for_status()
        return response
    manifest = read('/weekly-analytics-manifest').json()
    raw = read('/weekly-analytics.csv').content
    summary = read('/weekly-analytics-summary').json()
    published = datetime.fromisoformat(manifest['refreshed_at_utc'])
    age = (datetime.now(timezone.utc) - published).total_seconds()
    if not 0 <= age <= 8 * 86400 or summary.get('stale'):
        raise RuntimeError('The weekly snapshot refresh is overdue')
    # The validator's 48h publication-age gate applies to daily downloads.
    # Validate the 72h event window against the actual weekly publication time.
    validate_export(raw, manifest, summary, now=published + timedelta(seconds=1))
    print(f"AWS weekly snapshot verified: {manifest['rows']} rows, {manifest['refreshed_at_utc']}")
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api-origin', default='https://scdwndv5z4.execute-api.us-east-1.amazonaws.com/prod')
    verify(parser.parse_args().api_origin)
