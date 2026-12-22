import AxeBuilder from '@axe-core/playwright';
import { test, expect, navigateSidebar } from './fixtures';

test('Inicio lento, aviso accesible, reintento y carga única del panel', async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'hardwareConcurrency', { value: 2 });
  });
  let release!: () => void;
  const pause = new Promise<void>((done) => {
    release = done;
  });
  let boots = 0,
    dashboards = 0;
  await page.route('**/api', async (route) => {
    const action = route.request().postDataJSON().action;
    if (action === 'dashboard') dashboards++;
    if (action === 'bootstrap' && ++boots === 1) {
      await pause;
      await route.fulfill({
        json: { ok: false, error: { message: 'Servicio de ensayo ocupado.' } },
      });
    } else await route.continue();
  });
  await page.goto('/');
  await expect(page.locator('.startup-status')).toContainText('Seguimos preparando', {
    timeout: 14000,
  });
  await expect(page.locator('html')).toHaveClass(/light-motion/);
  await expect(page.getByRole('status')).toBeVisible();
  expect(
    (await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa']).analyze()).violations,
  ).toEqual([]);
  release();
  await expect(page.getByRole('alert')).toHaveText('Servicio de ensayo ocupado.');
  await page.getByRole('button', { name: 'Volver a intentar' }).click();
  await expect(page.locator('.topbar')).toBeVisible();
  expect(boots).toBe(2);
  expect(dashboards).toBe(0);
  await navigateSidebar(page, 'Clientes');
  await navigateSidebar(page, 'Inicio');
  await expect.poll(() => dashboards).toBe(1);
});
