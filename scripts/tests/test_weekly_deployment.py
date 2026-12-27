import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy_weekly_analytics import check_changes
from cloudformation_tools import load_template


class WeeklyDeploymentTests(unittest.TestCase):
    def test_no_deletions_replacements_or_foreign_resources(self):
        expected = {'AnalyticsLambda'}
        check_changes([{'ResourceChange': {'LogicalResourceId': 'AnalyticsLambda', 'Action': 'Add'}}], expected)
        for change in [
            {'LogicalResourceId': 'AnalyticsLambda', 'Action': 'Remove'},
            {'LogicalResourceId': 'AnalyticsLambda', 'Action': 'Modify', 'Replacement': 'Conditional'},
            {'LogicalResourceId': 'ApiDataFetcherLambda', 'Action': 'Modify', 'Replacement': 'False'},
        ]:
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                check_changes([{'ResourceChange': change}], expected)

    def test_scheduler_keeps_pacific_time_and_storage_is_scoped_to_weekly_namespace(self):
        template = load_template((Path(__file__).resolve().parents[2] / 'backend/weekly-analytics-template.yaml').read_text())
        resources = template['Resources']
        schedule = resources['WeeklyRefreshSchedule']['Properties']
        self.assertEqual(schedule['ScheduleExpression'], 'cron(0 9 ? * MON *)')
        self.assertEqual(schedule['ScheduleExpressionTimezone'], 'America/Los_Angeles')
        self.assertEqual(schedule['State'], 'ENABLED')
        self.assertEqual(schedule['Target']['Input'], '{"action":"refresh-weekly-analytics"}')
        statements = resources['AnalyticsRole']['Properties']['Policies'][0]['PolicyDocument']['Statement']
        self.assertTrue(statements[0]['Resource']['Fn::Sub'].endswith('/analytics-weekly/*'))
        self.assertEqual(statements[1]['Condition']['ForAllValues:StringEquals']['dynamodb:LeadingKeys'], ['analytics-weekly:sf:v1'])
