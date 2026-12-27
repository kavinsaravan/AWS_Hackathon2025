import copy
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from analytics_snapshot import build_export
import verify_weekly_snapshot as verifier

NOW = datetime(2026, 12, 26, 20, tzinfo=timezone.utc)


class WeeklyVerificationTests(unittest.TestCase):
    def setUp(self):
        self.raw, self.summary, self.manifest = build_export([
            {'id': 'one', 'cad_number': '0002', 'entry_datetime': '2026-12-24T15:00:00',
             'call_type_original_desc': 'ROBBERY',
             'intersection_point': {'coordinates': [-122.42, 37.77]}}
        ], NOW - timedelta(days=1))
        self.summary['stale'] = False

    def verify(self, summary=None, raw=None, now=NOW):
        replies = [Mock(json=lambda: self.manifest),
                   Mock(content=self.raw if raw is None else raw),
                   Mock(json=lambda: self.summary if summary is None else summary)]
        with patch.object(verifier.requests, 'get', side_effect=replies) as get, patch.object(verifier, 'datetime') as clock, patch('builtins.print'):
            clock.now.return_value = now
            clock.fromisoformat.side_effect = datetime.fromisoformat
            result = verifier.verify('https://fixture.invalid/prod/')
        return result, [call.args[0] for call in get.call_args_list]

    def test_verifier_uses_all_three_weekly_api_endpoints_and_backend_validator(self):
        result, urls = self.verify()
        self.assertEqual(result['rows'], 1)
        self.assertEqual(urls, ['https://fixture.invalid/prod/weekly-analytics-manifest',
            'https://fixture.invalid/prod/weekly-analytics.csv',
            'https://fixture.invalid/prod/weekly-analytics-summary'])

    def test_checksum_or_cross_version_chart_mismatch_is_rejected(self):
        with self.assertRaises(ValueError): self.verify(raw=b'corrupted')
        wrong = copy.deepcopy(self.summary); wrong['geocodedRecords'] = 999
        with self.assertRaises(ValueError): self.verify(summary=wrong)

    def test_overdue_and_server_stale_publications_are_rejected(self):
        with self.assertRaises(RuntimeError): self.verify(now=NOW + timedelta(days=9))
        with self.assertRaises(RuntimeError): self.verify(summary={**self.summary, 'stale': True})
