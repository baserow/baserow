# How we would like reports written

## Layout and length

- One or two pages, with these sections in this order: Summary, Severity, Attacker position, Affected code, Reproduction, Impact, Suggested fix.
- Summary: two or three sentences on what an attacker can do and through which endpoint or feature.

## What every report should state

- The commit the finding applies to.
- The attacker's starting position: anonymous, a registered user in another workspace, a member with a given role, an application user, or the holder of a given token.
- The HTTP method and route, websocket message or background job where the attack starts.
- Whether the bug is in the open source code, `premium/` or `enterprise/`, and which license, setting or feature flag it needs.
- `path/to/file.py:line` for the faulty code, and the check that is missing.
- A reproduction we can run as is. Prefer a pytest or Vitest test that uses the existing fixtures. Otherwise give exact HTTP requests with the expected and the actual response.
- Whether the reproduction was run, with its output, or whether the finding comes from reading the code only.
- For a permission bug: which user and workspace own each object in the reproduction.

## Style

- One root cause per report. List every affected endpoint in that report instead of sending one report each.
- Start the title with the area in brackets, for example `[database] ...`, `[builder] ...`, `[automation] ...`, `[agent] ...`, `[core] ...`, `[premium] ...` or `[enterprise] ...`.
- Plain, factual language. Don't explain common vulnerability classes.
- Say clearly when an impact is assumed and not shown.
