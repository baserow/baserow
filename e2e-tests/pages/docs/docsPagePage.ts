import { Browser, BrowserContext, Locator, expect } from "@playwright/test";
import { BaserowPage, PageConfig } from "../baserowPage";
import { Docs, DocsPage } from "../../fixtures/docs/docs";
import { User } from "../../fixtures/user";
import { realtimePageSubscribed } from "../../fixtures/network";

/**
 * A page of a Docs app, open in the editor.
 */
export class DocsPagePage extends BaserowPage {
  readonly docs: Docs;
  docsPage: DocsPage;
  readonly title: Locator;
  readonly content: Locator;
  readonly status: Locator;

  constructor(pageConfig: PageConfig, docs: Docs, docsPage: DocsPage) {
    super(pageConfig);
    this.docs = docs;
    this.docsPage = docsPage;
    this.title = this.page.getByLabel("Page title");
    this.content = this.page.getByLabel("Page content");
    this.status = this.page.locator(".docs-page__status");
  }

  getFullUrl() {
    return `${this.baseUrl}/docs/${this.docs.id}/page/${this.docsPage.id}`;
  }

  /**
   * Opens a page and waits until it receives the others' live edits, so a test
   * never acts before the page listens.
   */
  async open(docsPage: DocsPage = this.docsPage) {
    this.docsPage = docsPage;
    const subscribed = realtimePageSubscribed(this.page, "docs");
    await this.goto();
    await expect(this.content).toBeVisible();
    await subscribed;
  }

  /**
   * Opens the page as another user, in a browser of their own. Close the
   * returned context at the end of the test.
   */
  static async openAs(
    browser: Browser,
    user: User,
    docs: Docs,
    docsPage: DocsPage
  ): Promise<{ context: BrowserContext; docsPagePage: DocsPagePage }> {
    const context = await browser.newContext();
    const page = await context.newPage();
    const goto = (url: string) => page.goto(url);
    const docsPagePage = new DocsPagePage({ page, goto }, docs, docsPage);
    try {
      await docsPagePage.authenticate(user);
      await docsPagePage.open();
    } catch (error) {
      await context.close();
      throw error;
    }
    return { context, docsPagePage };
  }

  sidebarPage(title: string): Locator {
    return this.page.locator(".tree__sub").filter({
      has: this.page.locator(".tree__sub-link", { hasText: title }),
    });
  }

  /** Opens a page's ⋯ menu in the sidebar, which shows on hover. */
  async openPageMenu(title: string) {
    const item = this.sidebarPage(title);
    await item.hover();
    await item.locator(".tree__options").click();
  }

  /**
   * Types at the end of the page, a key at a time like a person, so input
   * rules such as Markdown shortcuts run.
   */
  async typeAtEnd(text: string) {
    await this.content.click();
    await this.page.keyboard.press("ControlOrMeta+End");
    await this.page.keyboard.type(text);
  }

  /** Waits until everything typed is saved. */
  async waitUntilSaved() {
    await expect(this.status).toHaveText("Saved");
  }

  /** Inserts a block through the slash menu, filtered by typing its name. */
  async insertBlock(name: string) {
    await this.page.keyboard.type(`/${name}`);
    const menu = this.page.getByRole("listbox", { name: "Blocks" });
    await menu.getByRole("option", { name, exact: true }).click();
    await expect(menu).toBeHidden();
  }

  /** Deletes a paragraph through the menu of its grip, which shows on hover. */
  async deleteBlock(text: string) {
    await this.content.locator("p", { hasText: text }).hover();
    await this.page.getByLabel("Drag to move, click for options").click();
    await this.page
      .locator(".docs-block-handle__menu")
      .getByRole("menuitem", { name: "Delete" })
      .click();
  }

  /** Selects text in the page, as dragging over it would. */
  async selectText(text: string) {
    await this.content.evaluate((root, wanted) => {
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const start = node.textContent!.indexOf(wanted);
        if (start !== -1) {
          const range = document.createRange();
          range.setStart(node, start);
          range.setEnd(node, start + wanted.length);
          const selection = window.getSelection()!;
          selection.removeAllRanges();
          selection.addRange(range);
          return;
        }
      }
      throw new Error(`"${wanted}" isn't on the page.`);
    }, text);
  }
}
