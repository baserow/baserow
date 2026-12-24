import { BrowserContext, Locator, Page } from "@playwright/test";
import { expect, test } from "../baserowTest";
import { createUser, deleteUser, User } from "../../fixtures/user";
import { addWorkspaceMember } from "../../fixtures/workspaceMember";
import { DocsPagePage } from "../../pages/docs/docsPagePage";

// Keep docs/testing/docs-test-plan.md in sync with these cases.

const panel = (page: Page) =>
  page.getByRole("complementary", { name: "Comments" });
const thread = (page: Page, quote: string): Locator =>
  panel(page).locator(".docs-comment-thread").filter({ hasText: quote });
/**
 * Waits for a comment box inside `scope` to take focus. It focuses itself a
 * frame after it opens, and keys pressed before that go to the page.
 */
const composerFocused = (scope: Page | Locator) =>
  expect(
    scope.locator(".docs-comment-composer .ProseMirror:focus")
  ).toHaveCount(1);

/** Comments on the given text of the page, as a person would. */
async function commentOn(
  docsPagePage: DocsPagePage,
  text: string,
  message: string
) {
  const { page } = docsPagePage;
  await docsPagePage.selectText(text);
  await page.getByRole("button", { name: "Comment", exact: true }).click();
  await composerFocused(panel(page));
  await page.keyboard.type(message);
  await page.keyboard.press("Enter");
  await expect(thread(page, text)).toContainText(message);
}

async function writeAndSave(docsPagePage: DocsPagePage, text: string) {
  await docsPagePage.typeAtEnd(text);
  await docsPagePage.waitUntilSaved();
}

test.describe("Docs comments", () => {
  test("7.1 commenting on selected text highlights it and quotes it", async ({
    docsPagePage,
  }) => {
    await writeAndSave(docsPagePage, "The launch moves to Friday.");

    await commentOn(docsPagePage, "Friday", "Is this confirmed?");

    const { page, content } = docsPagePage;
    await expect(content.locator(".docs-comment")).toHaveText("Friday");
    await expect(
      thread(page, "Friday").locator(".docs-comment-thread__quote")
    ).toHaveText("Friday");
    // It's saved: the highlight and comment are still there after a reload.
    await page.reload();
    await expect(docsPagePage.content.locator(".docs-comment")).toHaveText(
      "Friday"
    );
    await page.getByRole("button", { name: "Comments" }).click();
    await expect(thread(page, "Friday")).toContainText("Is this confirmed?");
  });

  test("7.3 resolving a thread hides its highlight, reopening brings it back", async ({
    docsPagePage,
  }) => {
    const { page, content } = docsPagePage;
    await writeAndSave(docsPagePage, "Budget is 10k.");
    await commentOn(docsPagePage, "10k", "Too low?");

    await thread(page, "10k").getByRole("button", { name: "Resolve" }).click();
    await expect(content.locator(".docs-comment")).toHaveCount(0);
    await expect(thread(page, "10k")).toHaveCount(0);

    await panel(page).getByRole("tab", { name: "Resolved" }).click();
    await thread(page, "10k").getByRole("button", { name: "Reopen" }).click();
    await panel(page).getByRole("tab", { name: "Open" }).click();
    await expect(thread(page, "10k")).toBeVisible();
    await expect(content.locator(".docs-comment")).toHaveText("10k");
  });

  test("7.5 the author edits, deletes and restores their comment", async ({
    docsPagePage,
  }) => {
    const { page, content } = docsPagePage;
    await writeAndSave(docsPagePage, "Office opens at 9.");
    await commentOn(docsPagePage, "9", "Typo");

    const card = thread(page, "9");
    await card.locator(".docs-comment-item__head").hover();
    await card.getByRole("button", { name: "Edit comment" }).click();
    await composerFocused(card);
    await page.keyboard.press("ControlOrMeta+A");
    await page.keyboard.type("Should be 8:30");
    await page.keyboard.press("Enter");
    await expect(card).toContainText("Should be 8:30");
    await expect(card).toContainText("(edited)");

    await card.locator(".docs-comment-item__head").hover();
    await card.getByRole("button", { name: "Delete comment" }).click();
    // The only comment takes its thread and highlight with it.
    await expect(card).toHaveCount(0);
    await expect(content.locator(".docs-comment")).toHaveCount(0);

    await page.getByRole("button", { name: "Restore deleted comment" }).click();
    await expect(card).toContainText("Should be 8:30");
    await expect(content.locator(".docs-comment")).toHaveText("9");
  });

  test.describe("with another member", () => {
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
      await writeAndSave(docsPagePage, "Hiring two engineers in March.");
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

    test("7.2 a comment shows live for others and their reply comes back", async ({
      docsPagePage,
    }) => {
      const { page } = docsPagePage;
      const other = memberPage.page;
      await other.getByRole("button", { name: "Comments" }).click();

      await commentOn(docsPagePage, "March", "Or April?");

      await expect(memberPage.content.locator(".docs-comment")).toHaveText(
        "March"
      );
      const otherThread = thread(other, "March");
      await expect(otherThread).toContainText("Or April?");
      await otherThread.click();
      await expect(otherThread.locator(".docs-comment-composer")).toBeVisible();
      await otherThread.locator(".docs-comment-composer .ProseMirror").click();
      await other.keyboard.type("March is fine");
      await other.keyboard.press("Enter");
      await expect(otherThread).toContainText("March is fine");

      await expect(thread(page, "March")).toContainText("March is fine");
    });

    test("7.4 a mentioned member's notification opens the thread", async ({
      docsPagePage,
    }) => {
      const { page } = docsPagePage;
      await docsPagePage.selectText("two engineers");
      await page.getByRole("button", { name: "Comment", exact: true }).click();
      await composerFocused(panel(page));
      await page.keyboard.type(`Thoughts @${member.name.split(" ")[0]}`);
      // Random names can share their first word, like "Mr.", so the member is
      // picked by their whole name.
      await page
        .locator(".rich-text-editor__mention-list-item")
        .filter({ hasText: member.name })
        .click();
      await panel(page)
        .getByRole("button", { name: "Comment", exact: true })
        .click();
      await expect(
        thread(page, "two engineers").locator(".docs-comment-item")
      ).toContainText(`@${member.name}`);

      const other = memberPage.page;
      await other.locator(".sidebar").getByText("Notifications").click();
      const notification = other
        .locator(".notification-panel__notification-link")
        .filter({ hasText: "mentioned you in a comment" });
      await expect(notification).toBeVisible();
      await notification.click();

      await expect(other).toHaveURL(/[?&]comment=\d+/);
      await expect(thread(other, "two engineers")).toHaveClass(
        /docs-comment-thread--active/
      );
    });
  });
});
