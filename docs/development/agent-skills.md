# Agent skills

Skills for coding agents working in this repo live in
[baserow/baserow-dev-skills](https://github.com/baserow/baserow-dev-skills).
They are grouped into five plugins:

| Plugin | Covers |
| --- | --- |
| `baserow-backend` | Backend layers, registries, permissions, config env vars, in-app notifications, profiling |
| `baserow-builder` | Application Builder and Automations: element types, data scopes, services, runtime formulas |
| `baserow-testing` | Backend, frontend and end-to-end tests |
| `baserow-workflow` | Changelog entries |
| `baserow-review` | Reviewing pull requests |

Builder skills point at `baserow-registry` for how registries work, and
`review-pr` links to `manage-backend-layers` and `silk-profiler`. Install
`baserow-backend` alongside `baserow-builder` or `baserow-review`, and add
those skills too when you install `review-pr` on its own.

## Claude Code

This repo's `.claude/settings.json` registers the marketplace, so after you
trust the folder you only install the groups you want, once per machine:

```
/plugin install baserow-backend@baserow-dev-skills
/plugin install baserow-builder@baserow-dev-skills
/plugin install baserow-testing@baserow-dev-skills
/plugin install baserow-workflow@baserow-dev-skills
/plugin install baserow-review@baserow-dev-skills
```

If the install says the marketplace is missing, run
`/plugin marketplace add baserow/baserow-dev-skills` first. Run
`/reload-plugins` afterwards. The plugins update from the skills repo's
main branch.

A plugin is the smallest unit Claude Code installs. To add a single skill
instead, install it with `npx skills` into Claude's own skills folder:

```
npx skills add baserow/baserow-dev-skills -g -a claude-code --skill review-pr
```

Skills added this way do not auto-update; run `npx skills update -g`.

## Codex, Cursor and other agents

Install the skills you want for your user, so they work in every checkout and
worktree:

```
npx skills add baserow/baserow-dev-skills -g -a codex -a cursor
```

It lists the skills to pick from; `--skill <name>` picks one directly and
`--skill '*'` takes all of them. `npx skills update -g` pulls new versions. Leave out `-a claude-code` if you
already use the plugins, or Claude Code gets a second copy that does not
auto-update.

## Cloud and headless sessions

Plugins installed on your machine do not reach Claude Code on the web,
scheduled runs or CI, so those sessions run without the skills.

## Changing a skill

Open a pull request on the skills repo. When a change here renames a path,
command or class that a skill names, update the skill too.
