"""Weekly, private S3 dispatch snapshots served through the existing HTTP API."""
import base64
import gzip
import json
from datetime import datetime, timezone
from analytics_snapshot import WeeklyAnalyticsStore, fetch_history, build_export, validate_export


def lambda_handler(event, context):
    if event.get('action') == 'refresh-weekly-analytics':
        now = datetime.now(timezone.utc)
        export = build_export(fetch_history(now), now)
        validate_export(export[0], export[2], export[1], now=now)
        manifest = WeeklyAnalyticsStore().publish(*export)
        print(json.dumps({'event': 'weekly_analytics_refreshed', 'rows': manifest['rows'],
                          'updatedAt': manifest['refreshed_at_utc']}))
        # Propagate source/storage failures to Lambda's asynchronous retry path.
        return manifest
    method = event.get('requestContext', {}).get('http', {}).get('method')
    kind = {'GET /weekly-analytics.csv': 'csv', 'GET /weekly-analytics-summary': 'summary',
            'GET /weekly-analytics-manifest': 'manifest'}.get(event.get('routeKey'))
    if method != 'GET' or kind is None:
        return {'statusCode': 404, 'body': 'Not found'}
    try:
        raw, updated = WeeklyAnalyticsStore().read(kind)
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(updated)).total_seconds()
        stale = age > 8 * 86400
        headers = {'Content-Type': 'text/csv; charset=utf-8' if kind == 'csv' else 'application/json',
                   'Cache-Control': 'public, max-age=300', 'Access-Control-Allow-Origin': '*',
                   'X-Data-Updated': updated, 'X-Snapshot-Stale': str(stale).lower()}
        if kind == 'summary':
            summary = json.loads(gzip.decompress(raw))
            summary.update(stale=stale, refreshSchedule='Mondays at 09:00 America/Los_Angeles')
            raw = gzip.compress(json.dumps(summary, separators=(',', ':')).encode(), mtime=0)
        if kind != 'manifest':
            headers['Content-Encoding'] = 'gzip'
        return {'statusCode': 200, 'headers': headers, 'isBase64Encoded': True,
                'body': base64.b64encode(raw).decode()}
    except Exception as error:
        print(json.dumps({'event': 'weekly_analytics_read_failed', 'kind': kind,
                          'errorType': type(error).__name__}))
        return {'statusCode': 503, 'headers': {'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*', 'Cache-Control': 'no-store'},
                'body': json.dumps({'error': 'Weekly analytics are temporarily unavailable'})}
