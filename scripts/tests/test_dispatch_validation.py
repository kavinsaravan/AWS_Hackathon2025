import copy
import csv
import hashlib
import io
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from analytics_snapshot import build_export, validate_export

NOW = datetime(2026, 10, 20, 9, tzinfo=timezone.utc)


class DispatchValidationTests(unittest.TestCase):
    def setUp(self):
        self.raw, self.summary, self.manifest = build_export([
            {'id': '0001', 'cad_number': '0002', 'entry_datetime': '2026-10-20T01:00:00',
             'intersection_point': {'coordinates': [-122.42, 37.77]},
             'call_type_original_desc': 'NOISE NUISANCE'}], NOW)
        self.summary = json.loads(json.dumps(self.summary))

    def test_valid_complete_snapshot(self):
        rows = validate_export(self.raw, self.manifest, self.summary, now=NOW)
        self.assertEqual(rows[0]['ExternalId'], '0002')

    def test_stale_and_future_snapshots_rejected(self):
        for now in [NOW + timedelta(hours=49), NOW - timedelta(seconds=1)]:
            with self.subTest(now=now), self.assertRaises(ValueError):
                validate_export(self.raw, self.manifest, self.summary, now=now)

    def test_coordinate_header_identity_time_and_count_validation(self):
        for field, value in [('Latitude', 'nan'), ('Longitude', '-120'), ('RecordKey', ''),
                             ('ExternalId', ''), ('RecordCount', '2'), ('SnapshotUTC', 'wrong'),
                             ('EventDate', '2026-10-18'), ('Hour', '9'),
                             ('LocalTimestamp', '2026-10-15 01:00:00')]:
            with self.subTest(field=field):
                reader = csv.DictReader(io.StringIO(self.raw.decode()))
                fields = reader.fieldnames
                row = next(reader); row[field] = value
                output = io.StringIO(); writer = csv.DictWriter(output, fieldnames=fields)
                writer.writeheader(); writer.writerow(row); raw = output.getvalue().encode()
                manifest = dict(self.manifest, csv_sha256=hashlib.sha256(raw).hexdigest())
                with self.assertRaises(ValueError): validate_export(raw, manifest, now=NOW)
        with self.assertRaises(ValueError):
            validate_export(self.raw.replace(b'RecordKey', b'WrongName'), self.manifest, now=NOW)

    def test_checksum_window_duplicates_and_summary_mismatch(self):
        for field, value in [('csv_sha256', 'bad'), ('window_hours', 168), ('rows', 2)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_export(self.raw, dict(self.manifest, **{field: value}), now=NOW)
        summary = copy.deepcopy(self.summary)
        summary['cells'][0]['count'] += 1
        with self.assertRaises(ValueError): validate_export(self.raw, self.manifest, summary, now=NOW)
        raw = self.raw + self.raw.splitlines(keepends=True)[1]
        manifest = dict(self.manifest, rows=2, csv_sha256=hashlib.sha256(raw).hexdigest())
        with self.assertRaises(ValueError): validate_export(raw, manifest, now=NOW)


if __name__ == '__main__': unittest.main()
