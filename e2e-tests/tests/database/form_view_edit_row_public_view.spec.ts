import { Browser, Page } from "@playwright/test";
import { expect, test } from "../baserowTest";
import { baserowConfig } from "../../playwright.config";
import { getClient } from "../../client";
import { createDatabase } from "../../fixtures/database/database";
import { createTable, Table } from "../../fixtures/database/table";
import { createField, Field } from "../../fixtures/database/field";
import { listRows } from "../../fixtures/database/rows";
import {
  createFormView,
  ensureViewFieldOptions,
  getDefaultGridView,
  updateFormFieldOptions,
} from "../../fixtures/database/view";
import { User } from "../../fixtures/user";
import { Workspace } from "../../fixtures/workspace";

// An edit row field in a publicly shared grid: a visitor without an account
// gets an "Edit row" button instead of the permanent link, and can change the
// row through the form it opens.

type Scenario = {
  table: Table;
  gridSlug: string;
  editField: Field;
};

async function buildScenario(
  user: User,
  workspace: Workspace,
  { allowPublicViewEdit }: { allowPublicViewEdit: boolean }
): Promise<Scenario> {
  const database = await createDatabase(user, "Edit row DB", workspace);
  const table = await createTable(user, "Sign-ups", database, [
    ["Name", "Notes"],
    ["Ada", "First note"],
    ["Grace", "Second note"],
  ]);
  const fields: any = await getClient(user).get(
    `database/fields/table/${table.id}/`
  );
  const form = await createFormView(user, table);
  await updateFormFieldOptions(
    user,
    form,
    Object.fromEntries(
      fields.data.map((field: any, index: number) => [
        field.id,
        { enabled: true, required: false, order: index },
      ])
    )
  );
  const editField = await createField(
    user,
    "Edit",
    "form_view_edit_row",
    { form_view_id: form.id, allow_public_view_edit: allowPublicViewEdit },
    table
  );
  const grid = await getDefaultGridView(user, table);
  // A grid nobody opened has no field options yet, and a public view only
  // lists the fields that have them.
  await ensureViewFieldOptions(user, grid);
  const shared: any = await getClient(user).patch(
    `database/views/${grid.id}/`,
    { public: true }
  );
  return { table, gridSlug: shared.data.slug, editField };
}

// Buttons and inputs are rendered on the server, and only react once the page
// has hydrated.
async function waitForHydration(page: Page) {
  await page.waitForFunction(
    () => (window as any).useNuxtApp?.().isHydrating === false
  );
}

async function openPublicGridAsVisitor(
  browser: Browser,
  gridSlug: string
): Promise<Page> {
  // A context of its own, so the visitor carries nothing of the logged in user.
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto(
    `${baserowConfig.PUBLIC_WEB_FRONTEND_URL}/public/grid/${gridSlug}`
  );
  await expect(page.getByText("Ada")).toBeVisible();
  await waitForHydration(page);
  return page;
}

test.describe("Edit row field in a public view", () => {
  test.describe.configure({ timeout: 90_000 });

  let user: User;
  let workspace: Workspace;

  test.beforeEach(async ({ workspacePage }) => {
    user = workspacePage.user;
    workspace = workspacePage.workspace;
  });

  test("a visitor edits a row with the button of a public grid", async ({
    browser,
  }) => {
    const s = await buildScenario(user, workspace, {
      allowPublicViewEdit: true,
    });
    const visitor = await openPublicGridAsVisitor(browser, s.gridSlug);

    const editButtons = visitor.getByRole("button", { name: "Edit row" });
    await expect(editButtons).toHaveCount(2);
    // The page holds no link a visitor could keep.
    expect(await visitor.content()).not.toContain("edit_token");

    const newTab = visitor.context().waitForEvent("page");
    await editButtons.first().click();
    const formPage = await newTab;
    await formPage.waitForURL(/edit_token=/);
    await waitForHydration(formPage);
    const field = (name: string) =>
      formPage
        .locator(".form-view__field-wrapper")
        .filter({
          has: formPage.locator(".form-view__field-name", { hasText: name }),
        })
        .locator("input");
    await expect(field("Name")).toHaveValue("Ada");
    await expect(field("Notes")).toHaveValue("First note");

    await field("Notes").fill("Fixed by a visitor");
    await formPage.locator(".form-view__body button.button").click();
    await expect(formPage.locator(".form-view__submitted")).toBeVisible();

    const rows = await listRows(user, s.table);
    expect(rows.find((row) => row.Name === "Ada")?.Notes).toBe(
      "Fixed by a visitor"
    );
    await visitor.goto(
      `${baserowConfig.PUBLIC_WEB_FRONTEND_URL}/public/grid/${s.gridSlug}`
    );
    await expect(visitor.getByText("Fixed by a visitor")).toBeVisible();
    await visitor.context().close();
  });

  test("a public grid leaves out an edit row field that does not allow it", async ({
    browser,
  }) => {
    const s = await buildScenario(user, workspace, {
      allowPublicViewEdit: false,
    });
    const visitor = await openPublicGridAsVisitor(browser, s.gridSlug);

    await expect(
      visitor.locator(".grid-view__description-name", { hasText: "Notes" })
    ).toBeVisible();
    await expect(
      visitor.locator(".grid-view__description-name", { hasText: "Edit" })
    ).toHaveCount(0);
    await expect(visitor.getByRole("button", { name: "Edit row" })).toHaveCount(
      0
    );
    await visitor.context().close();
  });
});
