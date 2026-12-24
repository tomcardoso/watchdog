// When something fails, the screen says what happened and what to do, not what the log says.

import { expect, test } from '@playwright/test'
import { withSample } from './sample'

test('failures are explained, with a link to the guide', async () => {
  await withSample(async ({ app, page, vault, go, errors }) => {
    await go({ view: 'documents' })
    const head = page.locator('.pipe-head')
    await expect(head).toContainText('Not yet added')
    // A document that failed opens the strip by itself, a moment after it is drawn.
    await expect(head).toHaveAttribute('aria-expanded', 'true')
    const group = page.locator('.pipe-group', { hasText: 'Could not be processed' })
    await expect(group).toContainText('Its text may be too faint or garbled to read')
    await expect(page.locator('.pipe')).not.toContainText('post-flight')
    await expect(group.getByRole('button', { name: 'What to do' })).toBeVisible()
    if (process.env.WD_SHOTS) await page.screenshot({ path: `${process.env.WD_SHOTS}/failed-doc.png` })
    await app.evaluate(({ shell }) => { ;(globalThis as any).opened = []; shell.openExternal = async (u: string) => void (globalThis as any).opened.push(u) })
    await group.getByRole('button', { name: 'What to do' }).click()
    await expect.poll(() => app.evaluate(() => (globalThis as any).opened)).toEqual([expect.stringContaining('troubleshooting.html#a-document-failed')])

    // The list of runs is asked for once, when the screen opens; the made-up run goes in after.
    await go({ view: 'activity' })
    await expect(page.getByText('Nothing has run yet')).toBeVisible()
    // A run the provider refused, as the backend reports one: the reason, the fix, the log folded.
    await page.evaluate((vault) => {
      const job = { id: 'refused', op: 'add', label: 'Adding documents', kind: 'ingest', vault, params: {}, state: 'failed', exit_code: 1, started: new Date().toISOString(), finished: new Date().toISOString(), progress: {}, log: [{ stream: 'out', text: 'Stopped: the provider refused the credentials or account.' }], result: { auth_error: 'Anthropic rejected the API key: 401' } }
      const store = (window as any).__watchdogApp
      store.setState({ jobs: { ...store.getState().jobs, refused: job } })
    }, vault)
    await go({ view: 'activity', job: 'refused' })
    await expect(page.locator('.act-note')).toContainText('The provider did not accept your key or sign-in')
    expect(errors).toEqual([])
  })
})
