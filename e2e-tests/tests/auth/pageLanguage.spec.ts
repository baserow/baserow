import { expect, test } from "../baserowTest";

test.use({ locale: "fr-FR" });

test("The document language follows login and public page language choices", async ({
  page,
  goto,
}) => {
  const html = page.locator("html");
  const expectPageLanguage = async (path: string, language: string) => {
    // Read the initial document before Firefox evicts it during hydration.
    const [source] = await Promise.all([
      page
        .waitForResponse(
          (response) => response.request().resourceType() === "document"
        )
        .then((response) => response.text()),
      goto(path, { waitUntil: "hydration" }),
    ]);
    const rootTag = source.match(/<html\b[^>]*>/)?.[0];
    expect(rootTag?.match(/\blang="[^"]*"/g)).toEqual([`lang="${language}"`]);
    await expect(html).toHaveAttribute("lang", language);
    await expect(page.locator('meta[name="viewport"]')).toHaveCount(1);
  };

  await expectPageLanguage("/login", "fr");
  await page.locator(".lang-picker__link").click();
  await page.getByText("English", { exact: true }).click();
  await expect(html).toHaveAttribute("lang", "en");
  await expect(page).toHaveTitle("Welcome back | Baserow");
  await expectPageLanguage("/login", "en");

  // A public view uses the browser language even with an English locale cookie.
  await expectPageLanguage("/public/auth/example", "fr");
  const heading = await page.getByRole("heading").innerText();
  await expect(page).toHaveTitle(`${heading} | Baserow`);
});
