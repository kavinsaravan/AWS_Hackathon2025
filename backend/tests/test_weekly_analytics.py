import base64
import gzip
import io
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from analytics_snapshot import AnalyticsStore, WeeklyAnalyticsStore, build_export, fetch_history
import lambda_weekly_analytics as handler

NOW = datetime(2026, 12, 13, 20, tzinfo=timezone.utc)
ROW = {'id': 'one', 'entry_datetime': '2026-12-12T15:00:00',
       'call_type_original_desc': 'ASSAULT', 'intersection_point': {'coordinates': [-122.42, 37.77]}}


class Storage:
    def __init__(self):
        self.items = {}; self.objects = {}; self.fail = None
    def put_item(self, Item): self.items[Item['data_id']] = dict(Item)
    def get_item(self, Key, **kwargs):
        item = self.items.get(Key['data_id'])
        return {'Item': item} if item else {}
    def put_object(self, Key, Body, **kwargs):
        if Key.endswith(self.fail or '__never__'): raise RuntimeError('Storage failed')
        self.objects[Key] = Body
    def get_object(self, Key, **kwargs): return {'Body': io.BytesIO(self.objects[Key])}


class WeeklyTests(unittest.TestCase):
    def test_monday_lookback_is_72_elapsed_hours_across_dst_changes(self):
        for published, start, end in [
            ('2026-11-02T17:00:00+00:00', '2026-10-30T10:00:00', '2026-11-02T09:00:00'),
            ('2027-03-15T16:00:00+00:00', '2027-03-12T08:00:00', '2027-03-15T09:00:00'),
        ]:
            with self.subTest(published=published):
                response = Mock(); response.json.return_value = []
                get = Mock(return_value=response)
                fetch_history(datetime.fromisoformat(published), get)
                where = get.call_args.kwargs['params']['$where']
                self.assertIn(f"entry_datetime >= '{start}'", where)
                self.assertIn(f"entry_datetime <= '{end}'", where)

    def setUp(self):
        self.storage = Storage()
        self.weekly = WeeklyAnalyticsStore(self.storage, self.storage, 'bucket')
        self.daily = AnalyticsStore(self.storage, self.storage, 'bucket')
        self.export = build_export([ROW], NOW)

    def test_daily_and_weekly_publication_are_independent(self):
        self.weekly.publish(*self.export)
        old = dict(self.storage.items[self.weekly.snapshot_id])
        self.daily.publish(*build_export([ROW], NOW + timedelta(days=1)))
        self.assertEqual(self.storage.items[self.weekly.snapshot_id], old)
        self.assertTrue(old['csv_key'].startswith('analytics-weekly/'))
        self.assertNotEqual(self.weekly.snapshot_id, self.daily.snapshot_id)

    def test_weekly_snapshot_survives_72_hours_and_missed_runs(self):
        self.weekly.publish(*self.export)
        raw, _ = self.weekly.read('csv', NOW + timedelta(days=10))
        self.assertEqual(gzip.decompress(raw), self.export[0])
        self.daily.publish(*self.export)
        with self.assertRaises(RuntimeError): self.daily.read('csv', NOW + timedelta(days=4))

    def test_failed_publication_keeps_last_weekly_pointer(self):
        self.weekly.publish(*self.export)
        old = dict(self.storage.items[self.weekly.snapshot_id])
        self.storage.fail = 'manifest'
        with self.assertRaises(RuntimeError):
            self.weekly.publish(*build_export([ROW], NOW + timedelta(days=7)))
        self.assertEqual(self.storage.items[self.weekly.snapshot_id], old)

    def test_reads_reject_corruption_cross_namespace_and_future_data(self):
        self.weekly.publish(*self.export)
        item = self.storage.items[self.weekly.snapshot_id]
        with self.assertRaises(RuntimeError): self.weekly.read('summary', NOW - timedelta(seconds=1))
        self.storage.objects[item['summary_key']] = b'corrupt'
        with self.assertRaises(RuntimeError): self.weekly.read('summary', NOW)
        item['summary_key'] = 'analytics-history/other/summary'
        with self.assertRaises(RuntimeError): self.weekly.read('summary', NOW)

    def test_summary_api_marks_retained_snapshot_stale(self):
        self.weekly.publish(*self.export)
        for days, stale in [(6, False), (10, True)]:
            with patch.object(handler, 'WeeklyAnalyticsStore', return_value=self.weekly), patch.object(handler, 'datetime') as clock:
                clock.now.return_value = NOW + timedelta(days=days)
                clock.fromisoformat.side_effect = datetime.fromisoformat
                # Store.read uses actual time, so patch its clock through an explicit wrapper.
                with patch.object(self.weekly, 'read', return_value=(gzip.compress(json.dumps(self.export[1]).encode()), NOW.isoformat())):
                    result = handler.lambda_handler({'routeKey': 'GET /weekly-analytics-summary', 'requestContext': {'http': {'method': 'GET'}}}, None)
            self.assertEqual(result['statusCode'], 200)
            summary = json.loads(gzip.decompress(base64.b64decode(result['body'])))
            self.assertEqual(summary['stale'], stale)
            self.assertEqual(result['headers']['X-Snapshot-Stale'], str(stale).lower())

    def test_refresh_failures_propagate_and_empty_sources_never_replace_data(self):
        with patch.object(handler, 'fetch_history', side_effect=RuntimeError('Source failed')):
            with self.assertRaises(RuntimeError): handler.lambda_handler({'action': 'refresh-weekly-analytics'}, None)
        with patch.object(handler, 'fetch_history', return_value=[]), patch.object(handler, 'WeeklyAnalyticsStore') as store:
            with self.assertRaises(ValueError): handler.lambda_handler({'action': 'refresh-weekly-analytics'}, None)
            store.return_value.publish.assert_not_called()

    def test_api_failure_is_503_and_wrong_routes_are_404(self):
        event = {'routeKey': 'GET /weekly-analytics.csv', 'requestContext': {'http': {'method': 'GET'}}}
        with patch.object(handler, 'WeeklyAnalyticsStore') as store:
            store.return_value.read.side_effect = RuntimeError('Unavailable')
            result = handler.lambda_handler(event, None)
        self.assertEqual(result['statusCode'], 503)
        self.assertEqual(result['headers']['Cache-Control'], 'no-store')
        event['routeKey'] = 'GET /analytics.csv'
        self.assertEqual(handler.lambda_handler(event, None)['statusCode'], 404)

    def test_refresh_publishes_only_a_validated_72_hour_export(self):
        with patch.object(handler, 'datetime') as clock, patch.object(handler, 'WeeklyAnalyticsStore', return_value=self.weekly), patch.object(handler, 'fetch_history', return_value=[ROW]):
            clock.now.return_value = NOW
            result = handler.lambda_handler({'action': 'refresh-weekly-analytics'}, None)
        self.assertEqual(result['rows'], 1)
        old = dict(self.storage.items[self.weekly.snapshot_id])
        for bad_rows in [[{**ROW, 'entry_datetime': '2026-10-01T15:00:00'}], [ROW, ROW]]:
            with patch.object(handler, 'datetime') as clock, patch.object(handler, 'WeeklyAnalyticsStore', return_value=self.weekly), patch.object(handler, 'fetch_history', return_value=bad_rows):
                clock.now.return_value = NOW
                with self.assertRaises(ValueError):
                    handler.lambda_handler({'action': 'refresh-weekly-analytics'}, None)
            self.assertEqual(self.storage.items[self.weekly.snapshot_id], old)
