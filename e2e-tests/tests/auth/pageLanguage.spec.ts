import { expect, test } from "../baserowTest";

test.use({ locale: "fr-FR" });

test("The document language follows login and public page language choices", async ({
  page,
  goto,
}) => {
  const html = page.locator("html");
  const expectPageLanguage = async (
    path: string,
    language: string,
    heading: string
  ) => {
    // Read the initial document before Firefox evicts it during hydration.
    const [source] = await Promise.all([
      page
        .waitForResponse(
          (response) =>
            response.request().resourceType() === "document" &&
            new URL(response.url()).pathname === path
        )
        .then((response) => response.text()),
      goto(path, { waitUntil: "hydration" }),
    ]);
    const rootTag = source.match(/<html\b[^>]*>/)?.[0];
    expect(rootTag?.match(/\slang="[^"]*"/g)).toEqual([` lang="${language}"`]);
    expect(source).toContain(`<title>${heading} | Baserow</title>`);
    await expect(html).toHaveAttribute("lang", language);
    await expect(page.getByRole("heading")).toHaveText(heading);
    await expect(page).toHaveTitle(`${heading} | Baserow`);
    await expect(page.locator('meta[name="viewport"]')).toHaveCount(1);
  };

  await expectPageLanguage("/login", "fr", "Bienvenue");
  await page.locator(".lang-picker__link").click();
  await page.getByText("English", { exact: true }).click();
  await expect(html).toHaveAttribute("lang", "en");
  await expect(page).toHaveTitle("Welcome back | Baserow");
  await expectPageLanguage("/login", "en", "Welcome back");

  // A public view uses the browser language even with an English locale cookie.
  await expectPageLanguage(
    "/public/auth/example",
    "fr",
    "Cette page est protégée par un mot de passe"
  );
});

test("The title and language stay in sync across login and signup", async ({
  page,
  goto,
}) => {
  await goto("/login", { waitUntil: "hydration" });
  await page.locator('a[href="/signup"]').click();
  await expect(page).toHaveTitle("Créer un compte | Baserow");

  await page.locator(".lang-picker__link").click();
  await page.getByText("English", { exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.getByRole("heading")).toHaveText("Create account");
  await expect(page).toHaveTitle("Create account | Baserow");

  await page.getByRole("link", { name: "Login" }).click();
  await expect(page).toHaveTitle("Welcome back | Baserow");
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
});
