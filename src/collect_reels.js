// collect_reels.js — Instagram Reels link collector for Playwriter.
//
// Runs inside the Playwriter sandbox against the user's already-authorized
// browser session. Scrolls the Reels tab, extracts unique reel links and
// checkpoints them to sources.json after every scroll (resumable).
//
// Usage from the CLI:
//   playwriter -s <id> -e 'const m = await import("./src/collect_reels.js");
//     await m.collect({ page: state.page, profileUrl: "...", outPath: "output/sources.json" })'

import fs from 'node:fs'
import path from 'node:path'

const REEL_RE = /\/reel\/([A-Za-z0-9_-]+)/

function readSources(outPath) {
  try {
    const raw = JSON.parse(fs.readFileSync(outPath, 'utf8'))
    if (Array.isArray(raw.reels)) return raw
  } catch {}
  return { profile: null, reels: [], scrolls_done: 0, updated_at: null }
}

function writeSources(outPath, data) {
  fs.mkdirSync(path.dirname(outPath), { recursive: true })
  const tmp = outPath + '.tmp'
  data.updated_at = new Date().toISOString()
  fs.writeFileSync(tmp, JSON.stringify(data, null, 2))
  fs.renameSync(tmp, outPath)
}

async function extractLinks(page) {
  return page.evaluate(() => {
    const out = []
    for (const a of document.querySelectorAll('a[href*="/reel/"]')) {
      const href = a.getAttribute('href') || ''
      if (!href.includes('/reel/')) continue
      out.push(href.split('?')[0])
    }
    return out
  })
}

async function dismissDialogs(page) {
  // Instagram occasionally shows "войдите" / cookie / notification prompts.
  const labels = ['Не сейчас', 'Not now', 'Отклонить', 'Decline', 'Закрыть', 'Close']
  for (const label of labels) {
    try {
      const btn = page.getByRole('button', { name: label, exact: false }).first()
      if (await btn.count()) {
        const visible = await btn.isVisible().catch(() => false)
        if (visible) {
          await btn.click({ timeout: 2000 })
          await page.waitForTimeout(400)
        }
      }
    } catch {}
  }
}

export async function collect({ page, profileUrl, outPath, opts = {} }) {
  const scrollStep = opts.scroll_step ?? 1600
  const pause = opts.scroll_pause_ms ?? 900
  const stallRounds = opts.stall_rounds ?? 8
  const maxScrolls = opts.max_scrolls ?? 400
  const limit = opts.limit ?? 0

  const base = profileUrl.replace(/\/+$/, '')
  const reelsUrl = base.endsWith('/reels') ? base : base + '/reels/'

  const data = readSources(outPath)
  data.profile = data.profile || base
  const seen = new Set(data.reels.map((r) => r.id))
  const before = seen.size

  await page.goto(reelsUrl, { waitUntil: 'domcontentloaded' })
  await page.waitForLoadState('domcontentloaded').catch(() => {})
  await page.waitForTimeout(2500)
  await dismissDialogs(page)
  // Always start from the top: browsers restore scroll position on reload,
  // which would hide the fact that the feed has more pages above.
  await page.evaluate(() => window.scrollTo(0, 0))
  await page.waitForTimeout(1200)

  let scrolls = 0
  let stall = 0
  let added = 0
  let lastCount = 0

  while (scrolls < maxScrolls) {
    const links = await extractLinks(page)
    let newThisRound = 0
    for (const href of links) {
      const m = href.match(REEL_RE)
      if (!m) continue
      const id = m[1]
      if (seen.has(id)) continue
      seen.add(id)
      data.reels.push({
        id,
        url: `https://www.instagram.com/reel/${id}/`,
        collected_at: new Date().toISOString(),
      })
      newThisRound += 1
      added += 1
    }

    if (newThisRound > 0) {
      stall = 0
      writeSources(outPath, data)
      console.log(`[collect] +${newThisRound} (total ${seen.size})`)
      if (limit && seen.size >= limit) break
    } else {
      stall += 1
    }

    if (stall >= stallRounds) {
      console.log(`[collect] no new links for ${stallRounds} rounds — stopping`)
      break
    }

    // Scroll to the bottom of the document, nudge up/down to trigger lazy loading.
    await page.evaluate((step) => {
      window.scrollBy(0, step)
    }, scrollStep)
    scrolls += 1
    data.scrolls_done = (data.scrolls_done || 0) + 1
    await page.waitForTimeout(pause)

    if (stall > 0) {
      // Small up-and-down nudge helps Instagram mount the next grid page.
      await page.evaluate(() => window.scrollBy(0, -400))
      await page.waitForTimeout(250)
      await page.evaluate(() => window.scrollBy(0, 600))
      await page.waitForTimeout(300)
    }

    if (seen.size === lastCount) {
      // still nothing new, keep going until stall limit
    }
    lastCount = seen.size

    // Persist progress even when nothing new arrived (scroll cursor).
    if (scrolls % 5 === 0) writeSources(outPath, data)
  }

  writeSources(outPath, data)
  return {
    profile: data.profile,
    total: seen.size,
    added,
    added_before: before,
    scrolls,
  }
}
