# validate-issue-draft

An MCP server that turns a proposed support ticket into a Linear issue, review-first. The host model extracts fields from the customer's message, the server validates them and checks them against your Linear workspace, the user approves a preview, and only then is the issue created.

## Tools

| tool | side effects | what it does |
|---|---|---|
| `validate_issue_draft` | none, no API call | checks the fields and reports what is valid, missing or invalid |
| `list_linear_teams` | read only | lists the teams in the workspace |
| `list_linear_labels` | read only | lists the labels a team can use (its own plus workspace labels) |
| `preview_linear_issue` | read only | validates the draft, checks team and labels in Linear, returns the exact issue and an `approval_token` |
| `create_approved_issue` | **creates an issue** | creates the previewed issue from its `approval_token`; safe to retry |

The intended flow:

```
validate_issue_draft  ->  preview_linear_issue  ->  user approves  ->  create_approved_issue
```

## Setup

Requires [uv](https://github.com/astral-sh/uv) and Python 3.13+.

```bash
uv sync
```

The Linear tools need a [Linear API key](https://linear.app/settings/account/security) in your environment. Keep it out of tool arguments and out of the repo.

```bash
export LINEAR_API_KEY=lin_api_...
```

## Usage

Open the server in the MCP Inspector (requires Node.js):

```bash
uv run mcp dev server.py
```

Run the tests. Neither one calls Linear: `check_samples.py` runs `samples.json` through `validate_issue_draft`, and `test_linear.py` fakes Linear's replies.

```bash
uv run python check_samples.py
uv run python test_linear.py
```

## Draft fields

All optional, so missing fields are reported instead of rejected. `preview_linear_issue` also requires `team_key` (e.g. `ENG`).

| field | type | rules |
|---|---|---|
| `title` | string | not blank; warning if over 80 characters |
| `priority` | string | one of `p0`, `p1`, `p2`, `p3` (case-insensitive) |
| `description` | string | not blank; warning if under 20 characters |
| `labels` | list of strings | at least one; each one of `bug`, `billing`, `feature`, `enhancement`, `documentation`; duplicates removed. The preview also requires each label to exist in Linear for the team |
| `reproduction_steps` | string | required only when labels include `bug` or `billing` |
| `affected_account` | string | not blank |

`validate_issue_draft` returns:

```json
{
  "valid_fields": {},
  "missing_fields": [],
  "invalid_fields": {},
  "warnings": [],
  "ready_to_create": false
}
```

`ready_to_create` is `true` only when nothing is missing or invalid. Warnings don't block it.

Priorities map to Linear as `p0` urgent, `p1` high, `p2` medium, `p3` low.

## How the guarded write works

- `create_approved_issue` takes only the `approval_token`, so it can only create exactly what was previewed.
- The token is derived from the issue's content and is used as the new Linear issue's id. Before creating, the server looks that id up; if the issue already exists (for example, the first attempt timed out after Linear received it), it returns that issue with `"created": false` instead of creating a duplicate.
- Pending previews are kept in memory. If the server restarts, preview again: the same draft gets the same token, so the duplicate check still works.

## Limitations

- The token proves a preview happened, not that a person approved it. Approval relies on the host asking the user before calling `create_approved_issue` (the tool is marked non-read-only so hosts can prompt for it).
- The same draft content always maps to the same issue, so filing an identical report twice returns the first issue.
- Only the first 250 labels are fetched.
