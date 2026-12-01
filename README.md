## Baserow: the open-source no-code platform for your data, AI agents, and apps

Baserow is an open-source no-code platform where your team and AI agents work on the
same data. Organize your data in a shared database, then build AI agents,
automations, applications, and dashboards on top of it, all without writing code. Use
Baserow Cloud or self-host it on your own infrastructure to keep full control of your
data. Baserow is trusted by over 200,000 users and is GDPR, HIPAA, and SOC 2 Type II
compliant.

Baserow has five builders that work together:

* **Databases**: a spreadsheet-like database that combines ease of use with powerful
  data organization.
* **AI agents**: give agents tasks to carry out on your data, alongside your team.
* **Automations**: replace repetitive manual work with automated workflows.
* **Applications**: build apps and portals, and publish them on your own domain.
* **Dashboards**: visualize your data with charts and summaries.

Why teams choose Baserow:

* Easily self-hosted with no storage restrictions or sign-up on https://baserow.io to
  get started immediately.
* Kuma, the built-in AI assistant, builds complete solutions from a single prompt.
* Powerful MCP server that connects easily via OAuth. Everything Kuma can do, and most
  other actions, are available as MCP tools, with plugins for Claude, ChatGPT, and more.
* GDPR, HIPAA, and SOC 2 Type II compliant.
* An open-source alternative to Airtable.
* Open-core with all non-premium and non-enterprise features under
  the [MIT License](https://choosealicense.com/licenses/mit/) allowing commercial and
  private use.
* Headless and API first.
* Uses popular frameworks and tools like [Django](https://www.djangoproject.com/),
  [Vue.js](https://vuejs.org/) and [PostgreSQL](https://www.postgresql.org/).

[![Deploy to Heroku](https://www.herokucdn.com/deploy/button.svg)](https://www.heroku.com/deploy/?template=https://github.com/baserow/baserow/tree/master)

```bash
docker run -v baserow_data:/baserow/data -p 80:80 -p 443:443 baserow/baserow:3.0.0
```

![Baserow database builder](docs/assets/screenshot.png "Baserow database builder screenshot")

![Baserow Kuma AI assistant](docs/assets/screenshot_kuma.png "Baserow Kuma AI assistant screenshot")

![Baserow agent builder](docs/assets/screenshot_agent_builder.png "Baserow agent builder screenshot")

![Baserow automation builder](docs/assets/screenshot_automation_builder.png "Baserow automation builder screenshot")

![Baserow application builder](docs/assets/screenshot_application_builder.png "Baserow application builder screenshot")

![Baserow dashboard builder](docs/assets/screenshot_dashboard_builder.png "Baserow dashboard builder screenshot")

## Get Involved

Join our forum at https://community.baserow.io/. See
[CONTRIBUTING.md](./CONTRIBUTING.md) for how to get involved.

## Installation

* [**Docker**](docs/installation/install-with-docker.md)
* [**Helm**](docs/installation/install-with-helm.md)
* [**Docker Compose** ](docs/installation/install-with-docker-compose.md)
* [**Heroku**: Easily install and scale up Baserow on Heroku.](docs/installation/install-on-heroku.md)
* [**Render**: Easily install and scale up Baserow on Render.](docs/installation/install-on-render.md)
* [**Digital Ocean**: Easily install and scale up Baserow on Digital Ocean.](docs/installation/install-on-digital-ocean.md)
* [**AWS**: Install in a scalable way on AWS](docs/installation/install-on-aws.md)
* [**Cloudron**: Install and update Baserow on your own Cloudron server.](docs/installation/install-on-cloudron.md)
* [**Railway**: Install Baserow via Railway.](docs/installation/install-on-railway.md)
* [**Elestio**: Fully managed by Elestio.](https://elest.io/open-source/baserow)

## Official documentation

The official documentation can be found on the website at https://baserow.io/docs/index
or [here](./docs/index.md) inside the repository. The API docs can be found here at
https://api.baserow.io/api/redoc/ or if you are looking for the OpenAPI schema here
https://api.baserow.io/api/schema.json.

## Development environment

If you want to contribute to Baserow you can setup a development environment like so:

```bash
git clone https://github.com/baserow/baserow.git
cd baserow

just dc-dev build --parallel
just dc-dev up -d
```

The Baserow development environment is now running.
Visit [http://localhost:3000](http://localhost:3000) in your browser to see a working
version in development mode with hot code reloading and other dev features enabled.

More detailed instructions and more information about the development environment can be
found at [https://baserow.io/docs/development/development-environment](./docs/development/development-environment.md).

## Why Baserow?

Baserow is open source and can be self-hosted. That gives you **full data ownership**,
**no vendor lock-in**, and **room to scale**, which closed tools like Airtable can't
offer. Start with your data in a simple spreadsheet-like interface, and build your
AI agents, automations, apps, and dashboards from there.

## Meta

Created by Baserow B.V. - bram@baserow.io.

Distributes under the MIT license. See `LICENSE` for more information.

Version: 3.0.0

The official repository can be found at https://github.com/baserow/baserow.

The changelog can be found [here](./changelog.md).

Become a GitHub Sponsor [here](https://github.com/sponsors/bram2w).
