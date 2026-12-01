from typing import Any
from mcp.server.mcpserver import MCPServer
from pydantic import Field, BaseModel

import hashlib
import json
import os
import uuid
import httpx
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations


LINEAR_URL = 'https://api.linear.app/graphql'
mcp = MCPServer('ValidateIssueDraft', log_level='ERROR')


class LinearTeam(BaseModel):
    id: str
    key: str
    name: str

class TeamList(BaseModel):
    teams: list[LinearTeam]

def linear_query(query: str, variables: dict | None = None) -> dict:
    '''send one graphql query to linear and return the 'data' part. raises ToolError on any failure.'''
    key = os.environ.get('LINEAR_API_KEY')
    if not key:
        raise ToolError('LINEAR_API_KEY not set')

    try:
        r = httpx.post(LINEAR_URL, json={'query': query, 'variables': variables or {}}, headers={'Authorization': key}, timeout=10)
    except httpx.TimeoutException:
        raise ToolError(f'timeout contacting linear')
    except httpx.HTTPError as e:
        raise ToolError(f'error contacting linear: {e}')
    if r.status_code == 401:
        raise ToolError(f'unauthorized contacting linear: {r.status_code} {r.text[:200]}')
    # linear sends graphql errors (bad input) as 400 with a json 'errors' list, so 400 is parsed below
    if r.status_code not in (200, 400):
        raise ToolError(f'error contacting linear: {r.status_code} {r.text[:200]}')

    try:
        body = r.json()
    except ValueError:
        raise ToolError(f'error contacting linear: linear replied with non-json text. status {r.status_code}')
    if not isinstance(body, dict):
        raise ToolError('error contacting linear: linear replied with unexpected json')
    errors = body.get('errors')
    if errors:
        first = errors[0]
        message = first.get('message', 'unknown error') if isinstance(first, dict) else str(first)
        raise ToolError(f'error contacting linear: {message}')
    if r.status_code != 200 or body.get('data') is None:
        raise ToolError(f'error contacting linear: {r.status_code} reply has no data')
    return body['data']

@mcp.tool(
    name='list_linear_teams',
    description='list all teams in the linear workspace this api has access to. read only.'
)

def list_linear_teams() -> TeamList:
    data = linear_query('{teams{nodes{id key name}}}')
    teams = []
    for node in data['teams']['nodes']:
        teams.append(LinearTeam(id=node['id'], key=node['key'], name=node['name']))
    return TeamList(teams=teams)

ALLOWED_PRIORITIES = {'p0', 'p1', 'p2', 'p3'}
ALLOWED_LABELS = {'bug', 'billing', 'feature', 'enhancement', 'documentation'}
LABELS_REPRODUCIBLE = {'bug', 'billing'}

class DraftReport(BaseModel):
    valid_fields: dict[str, Any]
    missing_fields: list[str]
    invalid_fields: dict[str, str]
    warnings: list[str]
    ready_to_create: bool

@mcp.tool(
    name='validate_issue_draft',
    description='check proposed fields. reports valid, missing and invalid fields. creates nothing.'
)
def validate_issue_draft(
    title: str | None = Field(default=None, description='short summary of the issue'),
    priority: str | None = Field(default=None, description='priority of the issue. one of p0, p1, p2, p3'),
    description: str | None = Field(default=None, description='detailed description of the issue'),
    labels: list[str] | None = Field(default=None, description='list of labels for the issue. each label must be one of bug, billing, feature, enhancement, documentation'),
    reproduction_steps: str | None = Field(default=None, description='steps to reproduce the issue'),
    affected_account: str | None = Field(default=None, description='ID or email of the affected account')
) -> DraftReport:
    valid={}
    missing=[]
    invalid={}
    warnings=[]

    #title
    if title is None or title.strip() == '':
        missing.append('title')
    else:
        valid['title']=title.strip()
        if len(valid['title']) > 80:
            warnings.append('title is over 80 characters')

    #priority
    if priority is None or priority.strip() == '':
        missing.append('priority')
    else:
        cleaned=priority.strip().lower()
        if cleaned not in ALLOWED_PRIORITIES:
            invalid['priority']=f"'{priority}' must be one of {','.join(sorted(ALLOWED_PRIORITIES))}"
        else:
            valid['priority']=cleaned
            if cleaned != priority:
                warnings.append(f"priority '{priority}' was cleaned to '{cleaned}'")
    
    #description
    if description is None or description.strip()=='':
        missing.append('description')
    else:
        valid['description']=description.strip()
        if len(valid['description']) < 20:
            warnings.append('description is less than 20 characters')
    
    #labels
    if labels is None or len(labels)==0:
        missing.append('labels')
    else:
        cleaned_labels=[]
        bad=[]
        for label in labels:
            cleaned=label.strip().lower()
            if cleaned in cleaned_labels:
                warnings.append(f"duplicate label '{label}' was removed")
            elif cleaned in ALLOWED_LABELS:
                cleaned_labels.append(cleaned)
                if cleaned != label:
                    warnings.append(f"label '{label}' was cleaned to '{cleaned}'")
            else:
                bad.append(label)
        if bad:
            invalid['labels']=f"invalid labels: {bad}. must be one of {', '.join(sorted(ALLOWED_LABELS))}"
        else:
            valid['labels']=cleaned_labels

    #reproduction_steps
    needs_steps = False
    for label in valid.get('labels', []):
        if label in LABELS_REPRODUCIBLE: needs_steps = True
    if reproduction_steps is None or reproduction_steps.strip()=='':
        if needs_steps == True:
            missing.append('reproduction_steps')
    else:
       valid['reproduction_steps']=reproduction_steps.strip()
        


    #affected_account
    if affected_account is None or affected_account.strip()=='':
        missing.append('affected_account')
    else:
        valid['affected_account']=affected_account.strip()

    return DraftReport(
        valid_fields=valid,
        missing_fields=missing,
        invalid_fields=invalid,
        warnings=warnings,
        ready_to_create=len(missing)==0 and len(invalid)==0
    )


# linear priority: 0 = none, 1 = urgent, 2 = high, 3 = medium, 4 = low
LINEAR_PRIORITY = {'p0': 1, 'p1': 2, 'p2': 3, 'p3': 4}

TEAM_AND_LABELS_QUERY = '''
query($key: String!) {
  teams(filter: {key: {eqIgnoreCase: $key}}) { nodes { id key name } }
  issueLabels(first: 250, filter: {or: [{team: {key: {eqIgnoreCase: $key}}}, {team: {null: true}}]}) { nodes { id name } }
}
'''

FIND_ISSUE_QUERY = '''
query($id: ID!) {
  issues(filter: {id: {eq: $id}}, includeArchived: true) { nodes { id identifier url } }
}
'''

ISSUE_CREATE_MUTATION = '''
mutation($input: IssueCreateInput!) {
  issueCreate(input: $input) { success issue { id identifier url } }
}
'''

class LinearLabel(BaseModel):
    id: str
    name: str

class LabelList(BaseModel):
    team: LinearTeam
    labels: list[LinearLabel]

def get_team_and_labels(team_key: str) -> LabelList:
    '''find the team by key and the labels it can use (its own plus workspace labels). raises ToolError if the team is unknown.'''
    data = linear_query(TEAM_AND_LABELS_QUERY, {'key': team_key.strip()})
    if not data['teams']['nodes']:
        raise ToolError(f"no linear team with key '{team_key}'")
    node = data['teams']['nodes'][0]
    team = LinearTeam(id=node['id'], key=node['key'], name=node['name'])
    labels = []
    for node in data['issueLabels']['nodes']:
        labels.append(LinearLabel(id=node['id'], name=node['name']))
    return LabelList(team=team, labels=labels)

@mcp.tool(
    name='list_linear_labels',
    description="list the labels a linear team can use: the team's own labels plus workspace labels. read only.",
    annotations=ToolAnnotations(read_only_hint=True),
)
def list_linear_labels(
    team_key: str = Field(description='key of the linear team, e.g. ENG. see list_linear_teams'),
) -> LabelList:
    return get_team_and_labels(team_key)

class IssuePreview(BaseModel):
    team: str
    title: str
    priority: str
    labels: list[str]
    description: str

class PreviewResult(BaseModel):
    report: DraftReport
    preview: IssuePreview | None
    approval_token: str | None

# previews waiting for approval, by approval token. kept in memory, so they are lost when the server restarts
PENDING_ISSUES: dict[str, dict] = {}

@mcp.tool(
    name='preview_linear_issue',
    description=(
        'validate the draft and check its team and labels against linear. creates nothing. '
        'returns the exact issue that would be created and an approval_token. '
        'show the preview to the user; only after they approve it, call create_approved_issue with the token.'
    ),
    annotations=ToolAnnotations(read_only_hint=True),
)
def preview_linear_issue(
    team_key: str = Field(description='key of the linear team, e.g. ENG. see list_linear_teams'),
    title: str | None = Field(default=None, description='short summary of the issue'),
    priority: str | None = Field(default=None, description='priority of the issue. one of p0, p1, p2, p3'),
    description: str | None = Field(default=None, description='detailed description of the issue'),
    labels: list[str] | None = Field(default=None, description='list of labels for the issue. each label must be one of bug, billing, feature, enhancement, documentation'),
    reproduction_steps: str | None = Field(default=None, description='steps to reproduce the issue'),
    affected_account: str | None = Field(default=None, description='ID or email of the affected account')
) -> PreviewResult:
    report = validate_issue_draft(
        title=title,
        priority=priority,
        description=description,
        labels=labels,
        reproduction_steps=reproduction_steps,
        affected_account=affected_account,
    )
    if not report.ready_to_create:
        return PreviewResult(report=report, preview=None, approval_token=None)
    fields = report.valid_fields

    found = get_team_and_labels(team_key)
    label_ids_by_name = {}
    for label in found.labels:
        label_ids_by_name[label.name.lower()] = label.id
    not_in_linear = [label for label in fields['labels'] if label not in label_ids_by_name]
    if not_in_linear:
        # linear is the source of truth: a label we allow but the workspace lacks makes the draft not ready
        report.invalid_fields['labels'] = f"labels not found in linear for team '{found.team.key}': {not_in_linear}"
        report.ready_to_create = False
        return PreviewResult(report=report, preview=None, approval_token=None)

    body = fields['description']
    if 'reproduction_steps' in fields:
        body += f"\n\n## reproduction steps\n\n{fields['reproduction_steps']}"
    body += f"\n\n## affected account\n\n{fields['affected_account']}"

    issue_input = {
        'teamId': found.team.id,
        'title': fields['title'],
        'description': body,
        'priority': LINEAR_PRIORITY[fields['priority']],
        'labelIds': [label_ids_by_name[label] for label in fields['labels']],
    }
    # the token is built from the issue's content and is used as the new issue's id,
    # so the same draft always gets the same token and linear can only hold one issue for it
    digest = hashlib.sha256(json.dumps(issue_input, sort_keys=True).encode()).digest()
    token = str(uuid.UUID(bytes=digest[:16], version=4))
    PENDING_ISSUES[token] = issue_input

    return PreviewResult(
        report=report,
        preview=IssuePreview(
            team=found.team.key,
            title=fields['title'],
            priority=fields['priority'],
            labels=fields['labels'],
            description=body,
        ),
        approval_token=token,
    )

class CreatedIssue(BaseModel):
    id: str
    identifier: str
    url: str

class CreateIssueResult(BaseModel):
    created: bool  # false when the issue for this token already existed, e.g. on a retry
    issue: CreatedIssue

@mcp.tool(
    name='create_approved_issue',
    description=(
        'create the issue shown by preview_linear_issue, after the user approved it. '
        'takes only the approval_token, so the issue is exactly what was previewed. '
        'safe to retry: if the issue already exists it is returned and no duplicate is created.'
    ),
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True),
)
def create_approved_issue(
    approval_token: str = Field(description='the approval_token returned by preview_linear_issue'),
) -> CreateIssueResult:
    token = approval_token.strip()
    issue_input = PENDING_ISSUES.get(token)
    if issue_input is None:
        raise ToolError('unknown approval token. call preview_linear_issue again and get the user to approve the preview. nothing was created')

    # a retry after a timeout must return the first issue, not create a second one
    data = linear_query(FIND_ISSUE_QUERY, {'id': token})
    if data['issues']['nodes']:
        del PENDING_ISSUES[token]
        return CreateIssueResult(created=False, issue=CreatedIssue(**data['issues']['nodes'][0]))

    try:
        data = linear_query(ISSUE_CREATE_MUTATION, {'input': {**issue_input, 'id': token}})
    except ToolError as e:
        raise ToolError(f'{e}. the issue may or may not have been created. calling create_approved_issue again with the same token is safe: it will not create a duplicate')
    if not data['issueCreate']['success']:
        raise ToolError('linear did not create the issue')

    del PENDING_ISSUES[token]
    return CreateIssueResult(created=True, issue=CreatedIssue(**data['issueCreate']['issue']))

if __name__ == '__main__':
    mcp.run(transport='stdio')
