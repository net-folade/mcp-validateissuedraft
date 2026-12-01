import asyncio
import os
import unittest
from unittest import mock

import httpx
from mcp.server.mcpserver.exceptions import ToolError

import server
from server import mcp

ENV = {'LINEAR_API_KEY': 'test-key'}


def call_tool() -> dict:
    result = asyncio.run(mcp.call_tool('list_linear_teams', {}))
    return result.structured_content


@mock.patch.dict(os.environ, ENV)
@mock.patch('server.httpx.post')
class ListLinearTeamsTest(unittest.TestCase):
    def test_returns_teams(self, post: mock.Mock) -> None:
        post.return_value = httpx.Response(200, json={'data': {'teams': {'nodes': [
            {'id': 't1', 'key': 'ENG', 'name': 'Engineering'},
            {'id': 't2', 'key': 'SUP', 'name': 'Support'},
        ]}}})

        self.assertEqual(call_tool(), {'teams': [
            {'id': 't1', 'key': 'ENG', 'name': 'Engineering'},
            {'id': 't2', 'key': 'SUP', 'name': 'Support'},
        ]})
        args, kwargs = post.call_args
        self.assertEqual(args[0], server.LINEAR_URL)
        self.assertEqual(kwargs['headers'], {'Authorization': 'test-key'})
        self.assertIn('teams', kwargs['json']['query'])

    def test_no_teams(self, post: mock.Mock) -> None:
        post.return_value = httpx.Response(200, json={'data': {'teams': {'nodes': []}}})
        self.assertEqual(call_tool(), {'teams': []})

    def test_missing_api_key(self, post: mock.Mock) -> None:
        with mock.patch.dict(os.environ, clear=True):
            with self.assertRaisesRegex(ToolError, 'LINEAR_API_KEY not set'):
                server.list_linear_teams()
        post.assert_not_called()

    def test_timeout(self, post: mock.Mock) -> None:
        post.side_effect = httpx.ReadTimeout('timed out')
        with self.assertRaisesRegex(ToolError, 'timeout contacting linear'):
            server.list_linear_teams()

    def test_connection_error(self, post: mock.Mock) -> None:
        post.side_effect = httpx.ConnectError('no route')
        with self.assertRaisesRegex(ToolError, 'error contacting linear: no route'):
            server.list_linear_teams()

    def test_unauthorized(self, post: mock.Mock) -> None:
        post.return_value = httpx.Response(401, text='bad key')
        with self.assertRaisesRegex(ToolError, 'unauthorized contacting linear: 401 bad key'):
            server.list_linear_teams()

    def test_server_error(self, post: mock.Mock) -> None:
        post.return_value = httpx.Response(500, text='oops')
        with self.assertRaisesRegex(ToolError, 'error contacting linear: 500 oops'):
            server.list_linear_teams()

    def test_non_json_reply(self, post: mock.Mock) -> None:
        post.return_value = httpx.Response(200, text='<html>not json</html>')
        with self.assertRaisesRegex(ToolError, 'non-json'):
            server.list_linear_teams()

    def test_graphql_error(self, post: mock.Mock) -> None:
        post.return_value = httpx.Response(200, json={'errors': [{'message': 'field not found'}]})
        with self.assertRaisesRegex(ToolError, 'error contacting linear: field not found'):
            server.list_linear_teams()

    def test_empty_errors_list_has_no_data(self, post: mock.Mock) -> None:
        post.return_value = httpx.Response(200, json={'errors': []})
        with self.assertRaisesRegex(ToolError, 'reply has no data'):
            server.list_linear_teams()

    def test_missing_data(self, post: mock.Mock) -> None:
        post.return_value = httpx.Response(200, json={})
        with self.assertRaisesRegex(ToolError, 'reply has no data'):
            server.list_linear_teams()

    def test_json_that_is_not_an_object(self, post: mock.Mock) -> None:
        post.return_value = httpx.Response(200, json=[1])
        with self.assertRaisesRegex(ToolError, 'unexpected json'):
            server.list_linear_teams()

    def test_400_graphql_error_is_readable(self, post: mock.Mock) -> None:
        post.return_value = httpx.Response(400, json={'errors': [{'message': 'Argument Validation Error'}]})
        with self.assertRaisesRegex(ToolError, 'error contacting linear: Argument Validation Error$'):
            server.list_linear_teams()


READY_DRAFT = {
    'team_key': 'eng',
    'title': 'Checkout fails on submit',
    'priority': 'P1',
    'description': 'Clicking pay shows a spinner forever.',
    'labels': ['bug', 'billing'],
    'reproduction_steps': '1. add item 2. click pay',
    'affected_account': 'acct_1234',
}

TEAM_AND_LABELS = httpx.Response(200, json={'data': {
    'teams': {'nodes': [{'id': 'team-1', 'key': 'ENG', 'name': 'Engineering'}]},
    'issueLabels': {'nodes': [
        {'id': 'label-bug', 'name': 'Bug'},
        {'id': 'label-billing', 'name': 'billing'},
        {'id': 'label-feature', 'name': 'Feature'},
    ]},
}})

NOT_FOUND = httpx.Response(200, json={'data': {'issues': {'nodes': []}}})

ISSUE = {'id': 'issue-1', 'identifier': 'ENG-42', 'url': 'https://linear.app/x/issue/ENG-42'}
FOUND = httpx.Response(200, json={'data': {'issues': {'nodes': [ISSUE]}}})
CREATED = httpx.Response(200, json={'data': {'issueCreate': {'success': True, 'issue': ISSUE}}})


def call(name: str, arguments: dict) -> dict:
    result = asyncio.run(mcp.call_tool(name, arguments))
    return result.structured_content


@mock.patch.dict(os.environ, ENV)
@mock.patch('server.httpx.post')
class ListLinearLabelsTest(unittest.TestCase):
    def test_returns_team_and_labels(self, post: mock.Mock) -> None:
        post.return_value = TEAM_AND_LABELS
        result = call('list_linear_labels', {'team_key': 'eng'})
        self.assertEqual(result['team'], {'id': 'team-1', 'key': 'ENG', 'name': 'Engineering'})
        self.assertEqual([label['name'] for label in result['labels']], ['Bug', 'billing', 'Feature'])
        self.assertEqual(post.call_args.kwargs['json']['variables'], {'key': 'eng'})

    def test_unknown_team(self, post: mock.Mock) -> None:
        post.return_value = httpx.Response(200, json={'data': {'teams': {'nodes': []}, 'issueLabels': {'nodes': []}}})
        with self.assertRaisesRegex(ToolError, "no linear team with key 'nope'"):
            server.list_linear_labels(team_key='nope')


@mock.patch.dict(os.environ, ENV)
@mock.patch('server.httpx.post')
class PreviewLinearIssueTest(unittest.TestCase):
    def setUp(self) -> None:
        server.PENDING_ISSUES.clear()

    def test_preview(self, post: mock.Mock) -> None:
        post.return_value = TEAM_AND_LABELS

        result = call('preview_linear_issue', READY_DRAFT)

        self.assertTrue(result['report']['ready_to_create'])
        self.assertEqual(result['preview'], {
            'team': 'ENG',
            'title': 'Checkout fails on submit',
            'priority': 'p1',
            'labels': ['bug', 'billing'],
            'description': (
                'Clicking pay shows a spinner forever.'
                '\n\n## reproduction steps\n\n1. add item 2. click pay'
                '\n\n## affected account\n\nacct_1234'
            ),
        })
        token = result['approval_token']
        self.assertEqual(server.PENDING_ISSUES[token], {
            'teamId': 'team-1',
            'title': 'Checkout fails on submit',
            'description': result['preview']['description'],
            'priority': 2,
            'labelIds': ['label-bug', 'label-billing'],
        })
        self.assertEqual(post.call_count, 1)  # read only: no mutation

    def test_same_draft_same_token(self, post: mock.Mock) -> None:
        post.return_value = TEAM_AND_LABELS
        first = call('preview_linear_issue', READY_DRAFT)['approval_token']
        second = call('preview_linear_issue', READY_DRAFT)['approval_token']
        changed = call('preview_linear_issue', {**READY_DRAFT, 'title': 'Checkout fails on pay'})['approval_token']
        self.assertEqual(first, second)
        self.assertNotEqual(first, changed)

    def test_priority_mapping(self, post: mock.Mock) -> None:
        post.return_value = TEAM_AND_LABELS
        for priority, expected in [('p0', 1), ('p1', 2), ('p2', 3), ('p3', 4)]:
            token = call('preview_linear_issue', {**READY_DRAFT, 'priority': priority})['approval_token']
            self.assertEqual(server.PENDING_ISSUES[token]['priority'], expected, priority)

    def test_no_reproduction_steps_section_when_absent(self, post: mock.Mock) -> None:
        post.return_value = TEAM_AND_LABELS
        draft = {**READY_DRAFT, 'labels': ['feature']}
        del draft['reproduction_steps']

        description = call('preview_linear_issue', draft)['preview']['description']
        self.assertNotIn('reproduction steps', description)
        self.assertIn('## affected account', description)

    def test_invalid_draft_calls_nothing(self, post: mock.Mock) -> None:
        result = call('preview_linear_issue', {**READY_DRAFT, 'priority': 'urgent'})

        self.assertFalse(result['report']['ready_to_create'])
        self.assertIn('priority', result['report']['invalid_fields'])
        self.assertIsNone(result['preview'])
        self.assertIsNone(result['approval_token'])
        post.assert_not_called()

    def test_label_missing_in_linear_makes_draft_not_ready(self, post: mock.Mock) -> None:
        post.return_value = TEAM_AND_LABELS
        result = call('preview_linear_issue', {**READY_DRAFT, 'labels': ['bug', 'documentation']})

        self.assertFalse(result['report']['ready_to_create'])
        self.assertIn("['documentation']", result['report']['invalid_fields']['labels'])
        self.assertIsNone(result['approval_token'])
        self.assertEqual(server.PENDING_ISSUES, {})


@mock.patch.dict(os.environ, ENV)
@mock.patch('server.httpx.post')
class CreateApprovedIssueTest(unittest.TestCase):
    def setUp(self) -> None:
        server.PENDING_ISSUES.clear()

    def preview(self, post: mock.Mock) -> str:
        post.return_value = TEAM_AND_LABELS
        token = call('preview_linear_issue', READY_DRAFT)['approval_token']
        post.reset_mock(return_value=True)
        return token

    def test_creates_previewed_issue(self, post: mock.Mock) -> None:
        token = self.preview(post)
        issue_input = dict(server.PENDING_ISSUES[token])
        post.side_effect = [NOT_FOUND, CREATED]

        result = call('create_approved_issue', {'approval_token': token})

        self.assertEqual(result, {'created': True, 'issue': ISSUE})
        self.assertEqual(post.call_args_list[0].kwargs['json']['variables'], {'id': token})
        self.assertEqual(post.call_args_list[1].kwargs['json']['variables']['input'], {**issue_input, 'id': token})
        self.assertEqual(server.PENDING_ISSUES, {})

    def test_unknown_token_creates_nothing(self, post: mock.Mock) -> None:
        with self.assertRaisesRegex(ToolError, 'unknown approval token'):
            server.create_approved_issue(approval_token='made-up')
        post.assert_not_called()

    def test_existing_issue_is_returned_not_duplicated(self, post: mock.Mock) -> None:
        token = self.preview(post)
        post.side_effect = [FOUND]

        result = call('create_approved_issue', {'approval_token': token})

        self.assertEqual(result, {'created': False, 'issue': ISSUE})
        self.assertEqual(post.call_count, 1)  # no mutation sent

    def test_timeout_then_retry_does_not_duplicate(self, post: mock.Mock) -> None:
        token = self.preview(post)
        post.side_effect = [NOT_FOUND, httpx.ReadTimeout('timed out')]
        with self.assertRaisesRegex(ToolError, 'safe: it will not create a duplicate'):
            server.create_approved_issue(approval_token=token)
        self.assertIn(token, server.PENDING_ISSUES)

        # linear did create it before the timeout; the retry finds it
        post.side_effect = [FOUND]
        result = call('create_approved_issue', {'approval_token': token})
        self.assertEqual(result, {'created': False, 'issue': ISSUE})

    def test_linear_reports_failure(self, post: mock.Mock) -> None:
        token = self.preview(post)
        post.side_effect = [NOT_FOUND, httpx.Response(200, json={'data': {'issueCreate': {'success': False, 'issue': None}}})]
        with self.assertRaisesRegex(ToolError, 'linear did not create the issue'):
            server.create_approved_issue(approval_token=token)


if __name__ == '__main__':
    unittest.main()
