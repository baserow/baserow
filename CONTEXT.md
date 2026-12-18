# Self-hosted Baserow

Operators can customize an instance, and application authors can customize individual published sites.

## Language

**Custom client script** is JavaScript that an Enterprise instance operator configures by URL to extend Baserow in the browser.

**Custom head HTML** is markup that an Application Builder author supplies for the head of one application's document.

## Relationships

An instance can load multiple **custom client scripts** in the configured order. Each published application can have its own **custom head HTML**.

## Example dialogue

> **Developer** — Where should an operator put a script that registers a hook before Baserow starts?
>
> **Operator** — Configure a custom client script for the instance. For a verification tag on one published site, its author can use custom head HTML.

## Flagged ambiguities

“Plugin” in older self-hosting instructions refers to an installable package. Use “custom client script” for the supported operator extension in the all-in-one images.
