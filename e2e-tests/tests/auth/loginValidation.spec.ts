import { expect, test } from "../baserowTest";
import { LoginPage } from "../../pages/loginPage";

test("Login describes each field error until that field is corrected", async ({
  page,
  goto,
}) => {
  const login = new LoginPage({ page, goto });
  await login.goto();
  const email = login.emailInput;
  const password = login.passwordInput;
  await expect(email).toHaveAccessibleName("E-mail address");
  await expect(password).toHaveAccessibleName("Password");

  await login.loginButton.click();
  await expect(email).toHaveAttribute("aria-invalid", "true");
  await expect(email).toHaveAccessibleDescription(
    "Please enter a valid e-mail address."
  );
  await expect(password).toHaveAttribute("aria-invalid", "true");
  await expect(password).toHaveAccessibleDescription("A password is required.");

  await page.getByText("E-mail address", { exact: true }).click();
  await expect(email).toBeFocused();
  await email.fill("reader@example.com");
  await page.keyboard.press("Tab");
  await expect(password).toBeFocused();
  await expect(email).not.toHaveAttribute("aria-invalid");
  await expect(email).toHaveAccessibleDescription("");
  await expect(password).toHaveAccessibleDescription("A password is required.");
  await password.fill("example password");
  await expect(password).not.toHaveAttribute("aria-invalid");
  await expect(password).toHaveAccessibleDescription("");
});
