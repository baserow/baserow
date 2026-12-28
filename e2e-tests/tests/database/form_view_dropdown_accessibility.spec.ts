import { expect, test } from "../baserowTest";
import { createDatabase } from "../../fixtures/database/database";
import { createField } from "../../fixtures/database/field";
import { createTable } from "../../fixtures/database/table";
import {
  createFormView,
  updateFormFieldOptions,
} from "../../fixtures/database/view";
import { FormPage } from "../../pages/database/formPage";

for (const type of ["single_select", "link_row"]) {
  test(`Public ${type} search keeps its question and hint after correction`, async ({
    workspacePage,
    page,
    goto,
  }) => {
    const { user, workspace } = workspacePage;
    const database = await createDatabase(user, "Registration", workspace);
    const table = await createTable(user, "Attendees", database, [
      ["Name"],
      ["Sam"],
    ]);
    const settings =
      type === "single_select"
        ? { select_options: [{ value: "London", color: "blue" }] }
        : {
            link_row_table_id: (
              await createTable(user, "Cities", database, [
                ["Name"],
                ["London"],
              ])
            ).id,
          };
    const field = await createField(user, "City", type, settings, table);
    const view = await createFormView(user, table);
    const name = "Workshop location";
    const description = "Choose the city where you will attend.";
    await updateFormFieldOptions(user, view, {
      [field.id]: { enabled: true, required: true, name, description },
    });

    const form = new FormPage({ page, goto });
    await form.gotoPublic(view.slug);
    const question = form.fieldWrapper(name);
    const dropdown = question.locator(".dropdown");
    await expect(dropdown).toHaveAccessibleName(name);
    await expect(dropdown).toHaveAccessibleDescription(description);
    await form.submit();
    await expect(question.getByText("This field is required.")).toBeVisible();

    await dropdown.focus();
    const search = page.getByRole("textbox", { name, exact: true });
    await expect(search).toBeFocused();
    await expect(search).toHaveAccessibleDescription(
      `${description} This field is required.`
    );
    await expect(search).toHaveAttribute("aria-invalid", "true");
    await expect(question.locator('[aria-invalid="true"]')).toHaveCount(1);
    await page.getByText("London", { exact: true }).click();
    await expect(dropdown).not.toHaveAttribute("aria-invalid");
    await expect(question.getByText("This field is required.")).toBeHidden();
    await dropdown.focus();
    await expect(search).toBeFocused();
    await expect(search).toHaveAccessibleDescription(description);
    await expect(search).not.toHaveAttribute("aria-invalid");
  });
}

test("Multiple linked rows expose the question, row number and only their own error", async ({
  workspacePage,
  page,
  goto,
}) => {
  const { user, workspace } = workspacePage;
  const database = await createDatabase(user, "Registration", workspace);
  const table = await createTable(user, "Attendees", database, [
    ["Name"],
    ["Sam"],
  ]);
  const cities = await createTable(user, "Cities", database, [
    ["City"],
    ["London"],
    ["Paris"],
  ]);
  const field = await createField(
    user,
    "Cities",
    "link_row",
    { link_row_table_id: cities.id },
    table
  );
  const view = await createFormView(user, table);
  const name = "Workshop locations";
  const description = "Choose a city for each session.";
  await updateFormFieldOptions(user, view, {
    [field.id]: {
      enabled: true,
      required: true,
      name,
      description,
      field_component: "multiple",
    },
  });

  const form = new FormPage({ page, goto });
  await form.gotoPublic(view.slug);
  const question = form.fieldWrapper(name);
  const rows = question.locator(".dropdown");
  await expect(rows).toHaveCount(1);
  await question.getByRole("button", { name: "Add" }).click();
  const added = rows.nth(1);
  await expect(added).toHaveRole("group");
  await expect(added).toHaveAccessibleName(`${name} Row 2`);
  await expect(added).toHaveAccessibleDescription(description);
  await expect(added).not.toHaveAttribute("aria-invalid");

  await page.getByRole("button", { name: "Submit" }).click();
  const error = "This field is required.";
  await expect(question.getByText(error)).toBeVisible();

  for (const [index, city] of ["London", "Paris"].entries()) {
    const row = rows.nth(index);
    const label = `${name} Row ${index + 1}`;
    await expect(row).toHaveAccessibleName(label);
    await row.focus();
    const search = page.getByRole("textbox", { name: label, exact: true });
    await expect(search).toBeFocused();
    await expect(search).toHaveAccessibleDescription(`${description} ${error}`);
    await expect(search).toHaveAttribute("aria-invalid", "true");
    await form.dropdownOption(city).click();
    await expect(row).not.toHaveAttribute("aria-invalid");
    await expect(row).toHaveAccessibleDescription(description);
  }

  await expect(question.getByText(error)).toBeHidden();
  await question.getByRole("button", { name: "Remove" }).first().click();
  await expect(rows).toHaveCount(1);
  await expect(rows).toContainText("Paris");
  await rows.focus();
  const remaining = page.getByRole("textbox", {
    name: `${name} Row 1`,
    exact: true,
  });
  await expect(remaining).toBeFocused();
  await expect(remaining).toHaveAccessibleDescription(description);
  await expect(remaining).not.toHaveAttribute("aria-invalid");
});
