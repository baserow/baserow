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
