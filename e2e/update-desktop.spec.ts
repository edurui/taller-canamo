import AxeBuilder from '@axe-core/playwright';
import type { Page } from '@playwright/test';
import { test, expect, navigateSidebar } from './fixtures';

// Simulate the native boundary only. RPC still uses each test's isolated real backend.
type Scenario = 'available' | 'offline' | 'production' | 'native-tests' | 'browser';
async function start(page: Page, scenario: Scenario) {
  await page.clock.install();
  await page.addInitScript((scenario) => {
    const current = {
      checks: 0,
      installs: [] as string[],
      next: scenario === 'offline' ? 'offline' : '9.1.0',
      progress: undefined as
        undefined | ((event: { payload: { received: number; total: number | null } }) => void),
      fail: undefined as undefined | ((message: string) => void),
    };
    Object.assign(window, { updateTest: current });
    if (scenario === 'browser') return;
    Object.assign(window, {
      __CANAMO_UPDATES__: scenario !== 'native-tests',
      __TAURI__: {
        core: {
          async invoke(command: string, args?: Record<string, unknown>) {
            if (command === 'rpc') {
              const reply = await (
                await fetch('/api', {
                  method: 'POST',
                  headers: {
                    'Content-Type': 'application/json',
                    'X-Canamo-Token': (window as any).__CANAMO_DEV_TOKEN__,
                  },
                  body: JSON.stringify(args),
                })
              ).json();
              if (args?.action === 'bootstrap' && scenario === 'production')
                reply.result.settings.fiscal.mode = 'production';
              return reply;
            }
            if (command === 'check_for_update') {
              current.checks++;
              if (current.next === 'offline') throw new Error('Offline');
              return current.next ? { version: current.next } : null;
            }
            if (command === 'install_update') {
              current.installs.push(String(args?.version));
              return new Promise((_resolve, reject) => {
                current.fail = reject;
                current.progress?.({ payload: { received: 1048576, total: null } });
              });
            }
            if (command !== 'set_document_dirty') throw new Error('Unexpected command');
          },
        },
        event: {
          async listen(name: string, callback: typeof current.progress) {
            if (name === 'update-progress') current.progress = callback;
            return () => {
              if (name === 'update-progress') current.progress = undefined;
            };
          },
        },
      },
    });
  }, scenario);
  await page.goto('/');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Tu taller, a punto.');
  await page.clock.fastForward(2400);
}

async function about(page: Page) {
  await navigateSidebar(page, 'Configuración');
  await page.getByRole('button', { name: 'Acerca del programa' }).click();
  await expect(page.getByText(/^Versión [0-9]/)).toBeVisible();
}

async function audit(page: Page) {
  const result = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'])
    .analyze();
  expect(result.violations).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
}

test('Windows ofrece, aplaza y permite revisar manualmente la versión', async ({ page }) => {
  await start(page, 'available');
  const banner = page.getByRole('region', { name: 'Actualización disponible' });
  await expect(banner).toContainText('9.1.0');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await audit(page);
  await banner.getByRole('button', { name: 'Más tarde' }).click();
  await page.clock.fastForward(6 * 3600000);
  await expect.poll(() => page.evaluate(() => (window as any).updateTest.checks)).toBe(2);
  await expect(banner).toHaveCount(0);
  await about(page);
  await expect(page.getByRole('status')).toContainText('9.1.0');
  await page.getByRole('button', { name: 'Actualizar ahora' }).click();
  await expect(page.getByRole('dialog')).toContainText('se cerrará');
  await page.getByRole('button', { name: 'Volver' }).click();
  expect(await page.evaluate(() => (window as any).updateTest.installs)).toEqual([]);
  await page.evaluate(() => ((window as any).updateTest.next = ''));
  await page.getByRole('button', { name: 'Buscar actualizaciones' }).click();
  await expect(page.getByText('Tienes la versión más reciente.')).toBeVisible();
});

test('la instalación bloquea navegación, comunica progreso y libera tras un error', async ({
  page,
  rpc,
}) => {
  await rpc('settings.save', {
    section: 'appearance',
    values: { theme: 'dark', font_size: 'large' },
  });
  await page.setViewportSize({ width: 390, height: 760 });
  await start(page, 'available');
  await expect(page.getByRole('region', { name: 'Actualización disponible' })).toBeVisible();
  await audit(page);
  await page.getByRole('button', { name: 'Actualizar ahora' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('copia local');
  await dialog.getByRole('button', { name: 'Descargar e instalar' }).click();
  await expect(dialog).toContainText('1 MB');
  await expect(dialog.getByRole('progressbar')).not.toHaveAttribute('value');
  for (const key of ['Escape', 'F2', 'F3', 'Control+k']) await page.keyboard.press(key);
  await expect(dialog).toHaveCount(1);
  await expect(page.locator('#root')).toHaveJSProperty('inert', true);
  await expect(dialog.getByRole('button')).toHaveCount(0);
  await page.evaluate(() =>
    (window as any).updateTest.progress({ payload: { received: 6, total: 10 } }),
  );
  await expect(dialog.getByRole('progressbar')).toHaveAttribute('value', '60');
  await audit(page);
  await page.evaluate(() => (window as any).updateTest.fail('No se pudo verificar la firma.'));
  await expect(dialog).toContainText('No se pudo verificar la firma.');
  await dialog.getByRole('button', { name: 'Volver' }).click();
  await expect(page.locator('#root')).toHaveJSProperty('inert', false);
  expect(await page.evaluate(() => (window as any).updateTest.installs)).toEqual(['9.1.0']);
  expect(await page.evaluate(() => Boolean((window as any).updateTest.progress))).toBe(false);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Tu taller, a punto.');
});

test('sin red no interrumpe y una comprobación periódica respeta el borrador', async ({ page }) => {
  await start(page, 'offline');
  await expect.poll(() => page.evaluate(() => (window as any).updateTest.checks)).toBe(1);
  await expect(page.getByRole('alert')).toHaveCount(0);
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await about(page);
  await expect(page.getByText(/No se pudo comprobar la versión/)).toBeVisible();
  await page.keyboard.press('F2');
  const concept = page.getByLabel('Concepto 1', { exact: true });
  await concept.fill('Cambio sin guardar');
  await page.evaluate(() => ((window as any).updateTest.next = '9.2.0'));
  await page.clock.fastForward(6 * 3600000);
  await expect.poll(() => page.evaluate(() => (window as any).updateTest.checks)).toBe(2);
  await expect(concept).toHaveValue('Cambio sin guardar');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Actualizar ahora' })).toHaveCount(0);
  expect(await page.evaluate(() => (window as any).updateTest.installs)).toEqual([]);
});

for (const mode of ['production', 'native-tests', 'browser'] as const) {
  test('actualizador inactivo en ' + mode, async ({ page }) => {
    await start(page, mode);
    await about(page);
    await page.clock.fastForward(7 * 3600000);
    await expect(page.getByRole('button', { name: 'Buscar actualizaciones' })).toHaveCount(0);
    expect(await page.evaluate(() => (window as any).updateTest.checks)).toBe(0);
  });
}
