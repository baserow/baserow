import type { Page } from "@playwright/test";
import { createField } from "../../fixtures/database/field";
import { createProjectsTable, enableKuma } from "../../fixtures/kumaEditor";
import { baserowConfig } from "../../playwright.config";
import { createAgent } from "../../fixtures/agent/agent";
import { AgentPage } from "../../pages/agent/agentPage";
import { expect, test } from "../baserowTest";

test.setTimeout(90_000);

async function openCreation(page: Page, name: string) {
  await page.locator('[data-highlight="create-new"] a').click();
  await page
    .locator(".create-application-context:visible")
    .locator(".context__menu-item-title")
    .filter({ hasText: name })
    .click();
}

test("Kuma offers editable examples from the workspace for each application type", async ({
  workspacePage,
  page,
}) => {
  const table = await createProjectsTable(workspacePage.workspace);
  await createField(
    workspacePage.user,
    "Stage",
    "single_select",
    { select_options: [{ value: "In review", color: "blue" }] },
    table
  );
  await workspacePage.goto();
  const modal = page.locator(".modal__box:visible");
  for (const type of [
    "Database",
    "Application",
    "Dashboard",
    "Automation",
    "Agent",
  ]) {
    await openCreation(page, type);
    await modal
      .getByRole("button", { name: "With Kuma AI", exact: true })
      .click();
    const card = modal.locator(".kuma-inline-prompt__card");
    await expect(card.getByRole("textbox")).toBeFocused();
    const examples = card.locator(".kuma-inline-prompt__suggestion");
    await expect(examples).toHaveCount(3);
    const example = examples.first();
    if (type !== "Database") {
      await expect(example).toContainText("Projects where Stage is In review");
      await expect(examples.nth(1)).toContainText("Projects");
    }
    const text = await example.innerText();
    await example.click();
    await expect(card.getByRole("textbox")).toHaveValue(text.trim());
    if (type === "Database") {
      await modal.getByText("Import from Airtable", { exact: true }).click();
      await expect(modal.getByPlaceholder("Paste the link here")).toBeVisible();
    }
    await modal.getByText("Start from scratch").click();
    await expect(modal.locator("input").first()).toBeVisible();
    await modal.locator(".modal__close").click();
  }
});

test("table and view requests follow their parent into chat", async ({
  workspacePage,
  page,
  goto,
}) => {
  const table = await createProjectsTable(workspacePage.workspace);
  await goto(
    `${baserowConfig.PUBLIC_WEB_FRONTEND_URL}/database/${table.database.id}/table/${table.id}`,
    { waitUntil: "hydration" }
  );
  const method = page.getByRole("button", { name: "With Kuma AI" });
  const card = page.locator(".modal__box:visible .kuma-inline-prompt__card");
  await page
    .locator(`[data-highlight="create-table-${table.database.id}"]`)
    .click();
  await method.click();
  await expect(
    card.getByPlaceholder("What should this table track?")
  ).toBeFocused();
  await page.getByText("Start with a new table", { exact: true }).click();
  await expect(page.getByRole("button", { name: "Add table" })).toBeVisible();
  await page.getByText("Import a CSV file", { exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Import a CSV file" })
  ).toHaveAttribute("aria-pressed", "true");
  await method.click();
  await card.getByRole("textbox").fill("Track expenses");
  await card.getByText("Chat about this").click();
  const chat = page.locator(".layout__col-3 .assistant__input-textarea");
  await expect(chat).toHaveValue(
    `Create a table in “Projects” (ID ${table.database.id}). Track expenses`
  );
  await page.locator('[data-highlight="views"]').click();
  await method.click();
  await card.getByRole("textbox").fill("Show active projects");
  const messages = "**/assistant/chat/*/messages/";
  await page.route(messages, (route) => route.fulfill({ json: {} }));
  const sent = page.waitForRequest(
    (request) =>
      request.method() === "POST" &&
      request.url().includes("/assistant/chat/") &&
      request.url().endsWith("/messages/")
  );
  await card.getByText("Create in chat").click();
  expect((await sent).postDataJSON().content).toBe(
    `Create a view for “Projects” (ID ${table.id}). Show active projects`
  );
});

test("agent setup can revise and undo instructions without creating the agent", async ({
  workspacePage,
  page,
}) => {
  await enableKuma(workspacePage.workspace);
  await workspacePage.goto();
  await openCreation(page, "Agent");
  const modal = page.locator(".modal__box:visible");
  const input = modal.locator("textarea").first();
  await input.fill("Help customers");
  await modal.getByRole("button", { name: "Write agent instructions" }).click();
  const card = modal.locator(".kuma-inline-prompt__card");
  await page.route("**/assistant/actions/", (route) =>
    route.fulfill({
      json: {
        changed: false,
        summary: "Updated the instructions.",
        result: {
          draft: { instructions: "Answer customer questions concisely." },
        },
      },
    })
  );
  await card.getByRole("textbox").fill("Be concise");
  await card.getByRole("textbox").press("Enter");
  await expect(input).toHaveValue("Answer customer questions concisely.");
  await card.getByText("Undo").click();
  await expect(input).toHaveValue("Help customers");
  await modal.getByText("Continue", { exact: true }).click();
  await expect(
    modal.getByRole("button", { name: "Write agent instructions" })
  ).toBeVisible();
});

test("an existing agent's instruction editor uses the configuration form", async ({
  workspacePage,
  page,
  goto,
}) => {
  await enableKuma(workspacePage.workspace);
  const agent = await createAgent("Customer support", workspacePage.workspace);
  const agentPage = new AgentPage({ page, goto }, agent);
  await agentPage.goto();
  const section = await agentPage.openSection("Instructions");
  await section
    .getByRole("button", { name: "Write agent instructions" })
    .click();
  const card = section.locator(".kuma-inline-prompt__card");
  await card.getByRole("textbox").fill("Help customers with their orders");
  await card.getByText("Chat about this").click();
  await expect(
    page.locator(".layout__col-3 .assistant__input-textarea")
  ).toHaveValue("Help customers with their orders");
});

test("creation from All workspaces opens the right workspace before handing off", async ({
  goto,
  workspacePage,
  page,
}) => {
  await enableKuma(workspacePage.workspace);
  await goto(baserowConfig.PUBLIC_WEB_FRONTEND_URL + "/all-workspaces", {
    waitUntil: "hydration",
  });
  await page
    .locator(".workspace-box__actions")
    .getByText("Create", { exact: true })
    .first()
    .click();
  await page
    .locator(".create-application-context:visible")
    .getByText("Dashboard", { exact: true })
    .click();
  await page.getByRole("button", { name: "With Kuma AI", exact: true }).click();
  const card = page.locator(".kuma-inline-prompt__card");
  await expect(card.locator(".kuma-inline-prompt__suggestion")).toHaveCount(3);
  await card.getByRole("textbox").fill("Compare project budgets");
  await card.getByText("Chat about this").click();
  await expect(
    page.locator(".layout__col-3 .assistant__input-textarea")
  ).toHaveValue("Create a dashboard. Compare project budgets");
});
