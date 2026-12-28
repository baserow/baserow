# GitHub Workflows

## Database Team PR Automation

**File:** `database-projects-pr-workflow.yml`

This workflow automatically updates the Database Team's GitHub Project board based on PR events.

### How it works

The workflow triggers on PR events (opened, review requested, review submitted, merged, etc.) and automatically:

1. **Triages open PRs** - For every open PR, whoever opened it:
   - assigns the author when nobody is assigned;
   - adds one area label when the PR has none (skipped for `dependencies` PRs). The label comes from the changed folders (`contrib/database`, `modules/builder`, `baserow_enterprise/assistant`, ...), weighted by changed lines. If no single area holds more than half of the changed lines, the PR gets `core 🔩`. Changelog entries, locale files, lockfiles and snapshots are ignored. PRs from forks are not triaged, because GitHub does not pass secrets to their runs.
2. **Checks relevance** - Continues only for PRs with a label starting with `database 🗄`, or opened by someone in `TEAM_MEMBERS`. A team PR without a domain label that is closed without merging is removed from the board
3. **Adds PR to project** - Ensures the PR is added to the Database Team project board
4. **Updates Status field** - Sets the PR status based on its state:
   - `In Progress` - PR is a draft
   - `In Review` - PR is ready for review
   - `Done` - PR has been merged
5. **Updates Review Status field** - Sets the review status based on review state:
   - `Awaiting` - Set when:
     - PR switches from draft to ready for review
     - There are pending review requests
     - A reviewer who requested changes has been re-requested for review
     - No reviewers have been requested yet and no approvals exist
   - `Feedback` - Changes have been requested by a reviewer
   - `Merge` - No pending review requests and at least one approval exists
6. **Updates linked issues** - Also updates the Status field (not Review Status) of any issues linked to the PR. This assumes a 1:1 relation between PRs and issues.

### State transitions

```
Draft PR opened/converted to draft
  → Status: In Progress
  → Review Status: (cleared)

PR ready for review / review requested
  → Status: In Review
  → Review Status: Awaiting

Changes requested
  → Status: In Review
  → Review Status: Feedback

Changes requested reviewer re-requested for review
  → Status: In Review
  → Review Status: Awaiting

PR approved
  → Status: In Review
  → Review Status: Merge

PR merged
  → Status: Done
  → Review Status: (cleared)
```

### Configuration

The workflow uses these environment variables (defined at the top of the file):

| Variable | Description |
|----------|-------------|
| `PROJECT_NUMBER` | The GitHub Project number (currently `3`) |
| `DOMAIN_LABELS` | Labels that put a PR on the project board (`database 🗄️`) |
| `TEAM_MEMBERS` | GitHub logins whose PRs go on the project board without a domain label |
| `AREA_LABELS` | Area labels the workflow can add, keyed by area |
| `STATUS_FIELD_NAME` | Name of the Status field in the project |
| `REVIEW_STATUS_FIELD_NAME` | Name of the Review Status field in the project |

### Requirements

- A GitHub token with project write, plus issues and pull requests write (for assignees, labels and milestones), stored as `DATABASE_PROJECT_WORKFLOW_TOKEN` secret
- The project must have `Status` and `Review Status` single-select fields with the expected options

### Manual trigger

You can manually trigger the workflow for a specific PR using the "Run workflow" button in the Actions tab, providing the PR number.

---

## Database Team Issue Automation

**File:** `database-projects-issues-workflow.yml`

This workflow automatically adds new issues to the Database Team's GitHub Project board.

### How it works

The workflow triggers when an issue is opened or labeled, and:

1. **Checks domain labels** - Only processes issues with labels starting with `domain::database` or `domain::core`
2. **Checks if already in project** - Skips if the issue is already on the project board
3. **Adds issue to project** - Adds the issue to the Database Team project board
4. **Sets Status to Todo** - Sets the initial status to `Todo`

### Configuration

| Variable | Description |
|----------|-------------|
| `PROJECT_NUMBER` | The GitHub Project number (currently `3`) |
| `DOMAIN_LABELS` | Labels that trigger the workflow (`domain::database`, `domain::core`) |
| `STATUS_FIELD_NAME` | Name of the Status field in the project |
| `STATUS_TODO` | The initial status value for new issues (`Todo`) |

### Requirements

- A GitHub token with project write permissions stored as `DATABASE_PROJECT_WORKFLOW_TOKEN` secret
- The project must have a `Status` single-select field with a `Todo` option

### Manual trigger

You can manually trigger the workflow for a specific issue using the "Run workflow" button in the Actions tab, providing the issue number.

## Mirror develop

Use **Mirror develop** to keep a second repository on the same `develop`
commit as `baserow/baserow`. Both repositories must opt in for the full setup.

Every push to the source's `develop` triggers a sync. Manual runs and retries
also read the latest tip. Syncing replaces any divergent history on the
target's `develop`. A force-with-lease push fails if the target changes between
the read and the push. Other branches and tags are left alone.

### Configuration

1. On the target, set the Actions variable `MIRROR_DEVELOP` to `true` to skip
   push CI on `develop`. Pull request CI and manual runs remain enabled.
2. Restrict updates and force pushes to the target's `develop` branch. Allow
   deploy keys to bypass those rules. This applies to every writable deploy
   key, so keep only the dedicated mirror key writable. Block deletion in a
   separate ruleset with no bypass.
3. On the source, restrict the `develop-mirror` environment to the `develop`
   branch. Set the environment secrets `MIRROR_REPOSITORY` (target `owner/repo`)
   and `MIRROR_DEPLOY_KEY` (the deploy key's private half). Workflows with
   access to this environment can read and write the target repository.
4. Set `MIRROR_DEVELOP` to `true` on the source to enable syncing. Run
   **Mirror develop** on `develop` and compare the branch tips. To recover
   from a failed sync, check the target branch and rerun the workflow.
