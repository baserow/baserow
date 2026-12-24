import type { WorkspacePage } from "../../pages/workspacePage";
import { expect, test } from "../baserowTest";
import { getClient } from "../../client";
import { createDatabase } from "../../fixtures/database/database";
import { createField } from "../../fixtures/database/field";
import { listRows, updateRows } from "../../fixtures/database/rows";
import { createTable } from "../../fixtures/database/table";
import { GridPage } from "../../pages/database/gridPage";

test("the file viewer owns its error toast above the expanded row", async ({
  page,
  workspacePage,
}) => {
  const { user, workspace } = workspacePage;
  const database = await createDatabase(user, "Projects", workspace);
  const table = await createTable(user, "Tasks", database, [
    ["Task"],
    ["Review notes"],
  ]);
  await createField(user, "Files", "file", {}, table);
  const form = new FormData();
  form.append("file", new Blob(["Meeting notes"]), "Notes.txt");
  const { data } = await getClient(user).post("user-files/upload-file/", form, {
    headers: { "Content-Type": "multipart/form-data" },
  });
  const [row] = await listRows(user, table);
  await updateRows(user, table, [{ id: row.id, Files: [{ name: data.name }] }]);

  const grid = new GridPage(page, user);
  await grid.goTo(database, table);
  await grid.openRowModalFromContext(0);
  const modal = grid.rowEditModal();
  await modal.locator(".field-file__icon").click();
  const viewer = page.locator(".file-field-modal");
  await viewer.locator(".file-field-modal__rename").click();
  const name = viewer.locator('[contenteditable="true"]');
  await name.fill("");
  await name.press("Enter");

  const toast = viewer.locator(".toast");
  await expect(toast).toContainText("Invalid file name");
  await expect(viewer.getByRole("alert")).toContainText("Invalid file name");
  await expect(modal.getByRole("alert")).toBeEmpty();
  await toast.getByRole("button", { name: "Close" }).click();
  await expect(toast).toHaveCount(0);
  await expect(viewer).toBeVisible();
  await expect(modal).toBeVisible();
});

test("a field menu announces its error in the row dialog", async ({
  page,
  workspacePage,
}) => {
  const { user, workspace } = workspacePage;
  const database = await createDatabase(user, "Projects", workspace);
  const table = await createTable(user, "Tasks", database, [
    ["Task", "Notes"],
    ["Review notes", "Today"],
  ]);
  const grid = new GridPage(page, user);
  await grid.goTo(database, table);
  await grid.openRowModalFromContext(0);
  const modal = grid.rowEditModal();
  await modal.getByText("Add field", { exact: true }).click();
  await page.locator(".field-context .dropdown__selected").first().click();
  await page.getByText("Count", { exact: true }).click();
  const error =
    "You need at least one link to table field to create this field.";
  await expect(page.locator(".field-context .alert--error")).toHaveText(error);
  await expect(modal.locator(".live-region [role=status]")).toHaveText(error);
  await expect(page.locator(".live-region").first()).toBeEmpty();
});

async function openTasksWithLinkedProject({
  page,
  user,
  workspace,
}: WorkspacePage) {
  const database = await createDatabase(user, "Projects", workspace);
  const projects = await createTable(user, "Projects", database, [
    ["Project", "Notes", "City"],
    ["Launch", "Review", "Paris"],
  ]);
  const tasks = await createTable(user, "Tasks", database, [
    ["Task"],
    ["Review notes"],
  ]);
  await createField(
    user,
    "Project",
    "link_row",
    { link_row_table_id: projects.id },
    tasks
  );
  const [project] = await listRows(user, projects);
  const [task] = await listRows(user, tasks);
  await updateRows(user, tasks, [{ id: task.id, Project: [project.id] }]);
  const grid = new GridPage(page, user);
  await grid.goTo(database, tasks);
  return { grid, projects };
}

test("a linked row announces a confirmed save without moving focus", async ({
  page,
  workspacePage,
}) => {
  const { grid, projects } = await openTasksWithLinkedProject(workspacePage);
  await grid.fieldCellAt(0, 0).click();
  await page.getByText("Launch", { exact: true }).click();
  const notes = grid.rowEditModalTextField("Notes");
  await notes.fill("Approved");
  await notes.press("Tab");
  const modal = grid.rowEditModal();
  await expect(modal.locator(".live-region [role=status]")).toHaveText(
    "Changes saved."
  );
  await expect(grid.rowEditModalTextField("City")).toBeFocused();
  await expect(page.locator(".live-region").first()).toBeEmpty();
  expect((await listRows(workspacePage.user, projects))[0].Notes).toBe(
    "Approved"
  );
});

for (const close of ["Close button", "Escape"]) {
  test(`closing a linked row with ${close} announces the confirmed save in its parent`, async ({
    page,
    workspacePage,
  }) => {
    const { grid, projects } = await openTasksWithLinkedProject(workspacePage);
    await grid.openRowModalFromContext(0);
    await grid.rowEditModal().getByText("Launch", { exact: true }).click();
    await expect(grid.rowEditModal()).toHaveCount(2);
    const notes = grid.rowEditModalTextField("Notes");
    await notes.fill("Approved");
    if (close === "Escape") {
      await notes.press("Escape");
    } else {
      await grid.rowEditModal().last().locator(".modal__close").click();
    }
    await expect(grid.rowEditModal()).toHaveCount(1);
    await expect(
      grid.rowEditModal().locator(".live-region [role=status]")
    ).toHaveText("Changes saved.");
    await expect(page.locator(".live-region").first()).toBeEmpty();
    expect((await listRows(workspacePage.user, projects))[0].Notes).toBe(
      "Approved"
    );
  });
}

test("Escape saves only valid number changes in a row and still cancels a grid edit", async ({
  page,
  workspacePage,
}) => {
  const { user, workspace } = workspacePage;
  const database = await createDatabase(user, "Projects", workspace);
  const table = await createTable(user, "Tasks", database, [
    ["Task"],
    ["Review notes"],
  ]);
  await createField(
    user,
    "Budget",
    "number",
    {
      number_decimal_places: 2,
      number_separator: "PERIOD_COMMA",
    },
    table
  );
  const [row] = await listRows(user, table);
  await updateRows(user, table, [{ id: row.id, Budget: "1234.50" }]);
  const grid = new GridPage(page, user);
  await grid.goTo(database, table);
  let saves = 0;
  page.on("request", (request) => {
    if (
      request.method() === "PATCH" &&
      request.url().includes("/database/rows/table/")
    ) {
      saves++;
    }
  });
  const status = page.locator(".live-region [role=status]").first();
  await grid.startEditingField(0, 0);
  await grid.type("9");
  await page.keyboard.press("Escape");
  await expect(grid.fieldCellAt(0, 0)).toHaveText("1.234,50");

  const budget = grid.rowEditModalTextField("Budget");
  const openBudget = async () => {
    const loaded = page.waitForResponse(
      (r) =>
        r.request().method() === "GET" &&
        r.url().includes(`/database/rows/table/${table.id}/${row.id}/`)
    );
    await grid.openRowModalFromContext(0);
    await (await loaded).finished();
    await budget.focus();
    await expect(budget).toBeFocused();
  };
  for (const value of ["abc", "1.234,50", "1234,5"]) {
    await openBudget();
    await budget.fill(value);
    await budget.press("Escape");
    await expect(grid.rowEditModal()).toHaveCount(0);
    await expect(grid.fieldCellAt(0, 0)).toHaveText("1.234,50");
    await expect(status).toBeEmpty();
  }
  expect(saves).toBe(0);
  await openBudget();
  await budget.fill("25,50");
  await expect(budget).toHaveValue("25,50");
  await budget.press("Escape");
  await expect(grid.rowEditModal()).toHaveCount(0);
  await expect(status).toHaveText("Changes saved.");
  expect((await listRows(user, table))[0].Budget).toBe("25.50");
  await openBudget();
  await expect(budget).toHaveValue("25,50");
  await budget.clear();
  await budget.press("Escape");
  await expect(grid.rowEditModal()).toHaveCount(0);
  await expect(status).toHaveText("Changes saved.");
  expect((await listRows(user, table))[0].Budget).toBeNull();
  expect(saves).toBe(2);
});
