# Table of contents

Baserow is an open-source no-code platform. Users can organize their data in a shared
database, and build applications, dashboards, automations, and AI agents on top of it
without any technical experience. Anyone who can work with a spreadsheet can also use
Baserow, because the database interface looks a lot like one. It can be used in the
cloud or self-hosted on your own infrastructure. Our goal is to provide a perfect and
fast user experience while keeping it easy for developers to write plugins and maintain
the codebase. The developer documentation contains several topics you might need as a
developer.

## Installation

We provide a hosted version of Baserow which you can sign up and start using immediately
at [https://baserow.io](https://baserow.io). Alternatively you can easily self-host
Baserow by following one the guides below:

* [Install with Docker](installation/install-with-docker.md): A step-by-step guide to
  install Baserow using docker.
* [Install with Docker Compose](installation/install-with-docker-compose.md): A
  step-by-step guide to install Baserow using Docker Compose.
* [Install with Helm](installation/install-with-helm.md): A community maintained helm 
  chart for installing Baserow on a K8S cluster easily.
* [Install on AWS](installation/install-on-aws.md): An overview of your options to 
  install Baserow on AWS with two specific guides for ECS.
* [Install using Standalone images](installation/install-using-standalone-images.md): A
  general overview on how to run the Baserow standalone service images with your own
  container orchestration software.
* [Install on Cloudron](installation/install-on-cloudron.md): Instructions to manually
  install Baserow on Cloudron.
* [Install on Heroku](installation/install-on-heroku.md): A step-by-step guide to
  install Baserow using Heroku.
* [Install on Render](installation/install-on-render.md): A step-by-step guide to
  install Baserow using Render a Heroku alternative.
* [Install on Digital Ocean Apps](installation/install-on-digital-ocean.md):
  Instructions on how to install on Digital Ocean Apps platform.
* [Install on Railway](installation/install-on-railway.md): A step-by-step guide to
  install Baserow on Railway.
* [Install on Ubuntu](installation/install-on-ubuntu.md): Instructions on how to install
  Docker and use it to install Baserow on a fresh ubuntu install.
* [Third party hosting providers](installation/third-party-hosting-providers.md): A list
  of hosting/deployment providers that allow to easily self-host Baserow.
* [Install with Traefik](installation/install-with-traefik.md): How to configure Baserow
  when using Traefik.
* [Install with K8S](installation/install-with-k8s.md): An example performant 
  production ready K8S configuration for use as a starting point.
* [Install behind Nginx](installation/install-behind-nginx.md): How to configure Baserow
  when using a Nginx reverse proxy.
* [Install behind Apache](installation/install-behind-apache.md): How to configure Baserow
  when using an Apache reverse proxy.
* [MCP OAuth sign-in](installation/mcp-oauth.md): What a self-hosted Baserow needs so
  MCP clients can sign in with OAuth.
* [Integrations that connect an account](installation/oauth-account-integrations.md):
  How integrations that sign in to another service's account work, and how to register
  Baserow with a provider.
* [Microsoft integration setup](installation/microsoft-integration-setup.md): Register
  the Microsoft Entra app that Microsoft integrations sign in through.
* [Encryption keys](installation/encryption-keys.md): Back up, restore and change the
  key that encrypts stored credentials.
* [DEPRECATED: Install on Ubuntu](installation/old-install-on-ubuntu.md): A deprecated
  and now unsupported guide on how to manually install Baserow and its required services
  on a fresh Ubuntu install. Please use the guides above instead.
* [Supported runtime dependencies and environments](installation/supported.md): Learn about
  the supported and recommended runtime dependencies.
* [Monitoring Baserow](installation/monitoring.md): Learn how to monitor your Baserow
  server using open telemetry.
* [Build OpenTelemetry boards and queries](installation/otel-boards-and-queries.md):
  Configure request, endpoint, and per-user metrics boards and investigate retained
  traces.
* [Manage AI providers](installation/ai-providers.md): Configure providers and models,
  and how instance and workspace settings combine.
* [Setup AI-assistant](installation/ai-assistant.md): A quick guide on how to setup the
  AI-assistant.
* [Google integration setup](installation/google-integrations.md): Create a Google
  Cloud project and OAuth web client, connect an account, and test sending Gmail.

## Baserow Tutorials

* [Understanding Baserow Formulas](tutorials/understanding-baserow-formulas.md): A
  tutorial explaining how to use the formula field in Baserow.
* [Debugging Connection Issues](tutorials/debugging-connection-issues.md): A guide
  to help you troubleshoot and resolve common connection issues in Baserow.

## API Usage

Baserow provides various APIs detailed below:

* [REST API](apis/rest-api.md): An introduction to the REST API and information about
  API resources.
* [WebSocket API](apis/web-socket-api.md): An introduction to the WebSockets API which
  is used to broadcast real time updates.

## Technical Overviews

* [Introduction](technical/introduction.md): An introduction to some important technical
  concepts in Baserow.
* [Database plugin](technical/database-plugin.md) An introduction to the database plugin
  which is installed by default.
* [Formula Technical Guide](technical/formula-technical-guide.md): A more technical
  guide about formulas aimed at developers who want to understand and work with
  internals of Baserow formulas.
* [Writing Celery tasks for threaded workers](technical/celery-threads.md): How to
  handle blocking I/O, task deadlines, cleanup and recovery.
* [Undo Redo Technical Guide](technical/undo-redo-guide.md): How Baserow implements undo
  redo technically.
* [Permissions handling Guide](technical/permissions-guide.md): How Baserow implements
  permission checking technically.
* [AI assistant routing](technical/ai-assistant-routing.md): Tool discovery, action
  memory, reconciliation, and completion-validation limits.
* [Copy and paste](technical/copy-and-paste.md): How cell values move through the
  clipboard, why Baserow keeps the exact value in local storage, and how the long text
  field behaves across every copy/paste path.
* [Automation node and service type naming](technical/automation-node-and-service-type-naming.md):
  How automation node types, the integration service types they wrap, their form
  components and their test fixtures are named on the backend and the frontend.
* [Storing secrets](technical/encrypted-secrets.md): How to store a secret Baserow sends
  to other services encrypted, what the database can do with it, and the tests to keep.

## Development

Everything related to contributing and developing for Baserow.

* [Development environment](./development/development-environment.md): More detailed
  information on baserow's local development environment.
* [Running the Dev Environment Locally](development/running-the-dev-env-locally.md): A
  step-by-step guide to run Baserow locally for development.
* [Running the Dev Environment with Docker](development/running-the-dev-env-with-docker.md): A
  step-by-step guide to run Baserow with Docker for development.
* [Directory structure](./development/directory-structure.md): The structure of all the
  directories in the Baserow repository explained.
* [Tools](./development/tools.md): The tools (flake8, pytest, eslint, etc) and how to
  use them.
* [Code quality](./development/code-quality.md): More information about the code style,
  quality, choices we made, and how we enforce them.
* [Debugging](./development/debugging.md): Debugging tools and how to use them.
* [Create a template](./development/create-a-template.md): Create a template that can be
  previewed and installed by others.
* [Justfile reference](./development/justfile.md): Complete reference for all `just` commands
  available for development.
* [dev.sh](./development/dev_sh.md): **(Deprecated)** Legacy `./dev.sh` helper script.
  Use `just` commands instead.
* [IntelliJ setup](./development/intellij-setup.md): How to configure Intellij to work
  well with Baserow for development purposes.
* [Feature flags](./development/feature-flags.md): How Baserow uses basic feature flags for optionally
  enabling unfinished or unready features.
* [E2E Testing](./development/e2e-testing.md): How to run Baserow's end-to-end tests 
  and when to add your own.
* [Metrics and Logs](./development/metrics-and-logs.md): How to work with metrics and logs
  to aid with monitoring Baserow as a developer.
* [Product Analytics](./development/product-analytics.md): How to send PostHog events and what they may contain
* [Backend Tests](development/running-tests.md): A guide on how to run python tests for the backend.

## Plugins

Everything related to custom plugin development.

* [Plugin basics](./plugins/introduction.md): An introduction into Baserow plugins.
* [Plugin boilerplate](./plugins/boilerplate.md) **Outdated**: Don't reinvent the
  wheel, use the boilerplate for quick plugin development.
* [Create application](./plugins/application-type.md): Want to create an application
  type? Learn how to do that here.
* [Create database table view](./plugins/view-type.md): Display table data like a
  calendar, Kanban board or however you like by creating a view type.
* [Create database table view filter](./plugins/view-filter-type.md): Filter the rows of
  a view with custom conditions.
* [Create database table field](./plugins/field-type.md): You can store data in a custom
  format by creating a field type.
* [Creata a field converter](./plugins/field-converter.md): Converters alter a field and
  convert the related data for specific field changes.

## Other

* [External resources related to Baserow](./other/external-resources.md): A list of
  external third party resources.
