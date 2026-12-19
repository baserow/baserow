import { BrowserContext } from "@playwright/test";
import { expect, test } from "../baserowTest";
import { createUser, deleteUser, User } from "../../fixtures/user";
import { addWorkspaceMember } from "../../fixtures/workspaceMember";
import { DocsPagePage } from "../../pages/docs/docsPagePage";

// Keep docs/testing/docs-test-plan.md in sync with these cases.

test.describe("Docs collaboration and mentions", () => {
  let member: User;
  let memberContext: BrowserContext;
  let memberPage: DocsPagePage;

  test.beforeEach(async ({ browser, docsPagePage, workspacePage }) => {
    member = await createUser();
    await addWorkspaceMember(
      workspacePage.user,
      workspacePage.workspace,
      member,
      "MEMBER"
    );
    ({ context: memberContext, docsPagePage: memberPage } =
      await DocsPagePage.openAs(
        browser,
        member,
        docsPagePage.docs,
        docsPagePage.docsPage
      ));
  });

  test.afterEach(async () => {
    await memberContext?.close();
    if (member && !process.env.CI) await deleteUser(member);
  });

  test("5.1 text one member types shows up for the other", async ({
    docsPagePage,
  }) => {
    await memberPage.typeAtEnd("Lunch is at noon.");

    await expect(docsPagePage.content).toHaveText("Lunch is at noon.");
  });

  test("5.2 the other member's avatar shows on the page", async ({
    docsPagePage,
  }) => {
    // Presence is sent once someone moves their cursor in the page.
    await memberPage.typeAtEnd("Hi");

    await expect(
      docsPagePage.page.locator(".docs-page-presence .presence-bar__avatar")
    ).toHaveCount(1);
  });

  test("5.3 a mentioned member gets a notification that opens the page", async ({
    docsPagePage,
  }) => {
    const { page } = docsPagePage;
    await docsPagePage.typeAtEnd("Ask @");
    await page
      .locator(".rich-text-editor__mention-list-item")
      .filter({ hasText: member.name })
      .click();
    await expect(
      docsPagePage.content.locator('[data-type="mention"]')
    ).toHaveText(`@${member.name}`);
    await docsPagePage.waitUntilSaved();

    const other = memberPage.page;
    await other.locator(".sidebar").getByText("Notifications").click();
    const notification = other
      .locator(".notification-panel__notification-link")
      .filter({ hasText: "mentioned you" });
    await expect(notification).toBeVisible();
    await notification.click();
    await expect(other).toHaveURL(
      new RegExp(
        `/docs/${docsPagePage.docs.id}/page/${docsPagePage.docsPage.id}`
      )
    );
  });
});
