// browser_download.js — download Instagram Reels through the authorized browser
// session when the CLI network path is blocked (per-app VPN / TLS filtering).
//
// The reel page embeds a signed DASH manifest (`video_dash_manifest`) plus a
// progressive fallback (`video_versions`). We pick the largest video-only DASH
// representation (no audio track at all), falling back to the progressive MP4,
// fetch it inside the page (browser cookies + network route) and write bytes in
// chunks to disk.
//
// Usage:
//   const m = await import("<abs>/src/browser_download.js")
//   const r = await m.downloadReel({ page: state.page, url, outPath })

import fs from 'node:fs'
import path from 'node:path'

const CHUNK = 6 * 1024 * 1024

function decodeEscapedXml(raw) {
  return raw
    .replace(/\\u003C/g, '<')
    .replace(/\\u003E/g, '>')
    .replace(/\\u0026/g, '&')
    .replace(/\\u002F/gi, '/')
    .replace(/\\\//g, '/')
}

function extractDash(xml) {
  const start = xml.indexOf('<MPD')
  const end = xml.indexOf('</MPD>')
  if (start < 0 || end < 0) return []
  const doc = new DOMParser().parseFromString(xml.slice(start, end + 6), 'application/xml')
  const out = []
  for (const rep of doc.querySelectorAll('Representation')) {
    const parent = rep.parentElement
    const mime = rep.getAttribute('mimeType') || parent?.getAttribute('mimeType') || ''
    const base = rep.querySelector('BaseURL')?.textContent?.trim() || ''
    const w = parseInt(rep.getAttribute('width') || '0', 10)
    const h = parseInt(rep.getAttribute('height') || '0', 10)
    if (!base || !mime.startsWith('video')) continue
    out.push({ url: base, width: w, height: h, mime, bandwidth: parseInt(rep.getAttribute('bandwidth') || '0', 10) })
  }
  return out.sort((a, b) => b.width * b.height - a.width * a.height)
}

function extractJsonString(html, key) {
  const marker = '"' + key + '":'
  const i = html.indexOf(marker)
  if (i < 0) return null
  const start = html.indexOf('"', i + marker.length)
  if (start < 0) return null
  let esc = false
  let end = -1
  for (let k = start + 1; k < html.length; k++) {
    const c = html[k]
    if (esc) { esc = false; continue }
    if (c === '\\') { esc = true; continue }
    if (c === '"') { end = k + 1; break }
  }
  if (end < 0) return null
  try { return JSON.parse(html.slice(start, end)) } catch { return null }
}

async function readPageData(page) {
  return page.evaluate(() => {
    const html = document.documentElement.outerHTML

    function extractJsonString(key) {
      const marker = '"' + key + '":'
      const i = html.indexOf(marker)
      if (i < 0) return null
      const start = html.indexOf('"', i + marker.length)
      if (start < 0) return null
      let esc = false
      let end = -1
      for (let k = start + 1; k < html.length; k++) {
        const c = html[k]
        if (esc) { esc = false; continue }
        if (c === '\\') { esc = true; continue }
        if (c === '"') { end = k + 1; break }
      }
      if (end < 0) return null
      try { return JSON.parse(html.slice(start, end)) } catch { return null }
    }

    const xml = extractJsonString('video_dash_manifest')
    let dash = []
    if (xml) {
      const start = xml.indexOf('<MPD')
      const end = xml.indexOf('</MPD>')
      if (start >= 0 && end > start) {
        const doc = new DOMParser().parseFromString(xml.slice(start, end + 6), 'application/xml')
        for (const rep of doc.querySelectorAll('Representation')) {
          const parent = rep.parentElement
          const mime = rep.getAttribute('mimeType') || parent?.getAttribute('mimeType') || ''
          const base = rep.querySelector('BaseURL')?.textContent?.trim() || ''
          const w = parseInt(rep.getAttribute('width') || '0', 10)
          const h = parseInt(rep.getAttribute('height') || '0', 10)
          if (!base || !mime.startsWith('video')) continue
          dash.push({ url: base, width: w, height: h, mime })
        }
        dash.sort((a, b) => b.width * b.height - a.width * a.height)
      }
    }

    // Progressive fallback: balanced JSON array of {width,height,url}.
    let versions = []
    const vKey = '"video_versions":'
    const vi = html.indexOf(vKey)
    if (vi >= 0) {
      let j = vi + vKey.length
      let depth = 0
      let end = -1
      let inStr = false
      let esc = false
      for (let k = j; k < html.length; k++) {
        const c = html[k]
        if (inStr) {
          if (esc) esc = false
          else if (c === '\\') esc = true
          else if (c === '"') inStr = false
          continue
        }
        if (c === '"') { inStr = true; continue }
        if (c === '[') depth++
        else if (c === ']') { depth--; if (depth === 0) { end = k + 1; break } }
      }
      if (end > 0) {
        try { versions = JSON.parse(html.slice(j, end)) } catch { versions = [] }
      }
    }

    const durationMatch = html.match(/"video_duration":\s*([0-9.]+)/)
    const userMatch = html.match(/"username":\s*"([^"]{1,60})"/)
    return {
      dash,
      versions: (versions || []).filter((v) => v && v.url),
      duration: durationMatch ? parseFloat(durationMatch[1]) : null,
      username: userMatch ? userMatch[1] : null,
    }
  })
}

function pickStream(data) {
  const bestDash = data.dash[0] || null
  const bestProgressive = [...data.versions]
    .sort((a, b) => (b.width || 0) * (b.height || 0) - (a.width || 0) * (a.height || 0))[0] || null

  if (bestDash && bestProgressive) {
    const dashArea = (bestDash.width || 0) * (bestDash.height || 0)
    const progArea = (bestProgressive.width || 0) * (bestProgressive.height || 0)
    if (dashArea >= progArea) return { stream: bestDash, kind: 'dash' }
    return { stream: bestProgressive, kind: 'progressive' }
  }
  if (bestDash) return { stream: bestDash, kind: 'dash' }
  if (bestProgressive) return { stream: bestProgressive, kind: 'progressive' }
  return { stream: null, kind: null }
}

export async function inspectRaw({ page }) {
  return page.evaluate(() => {
    const h = document.documentElement.outerHTML
    const i = h.indexOf('video_dash_manifest')
    if (i < 0) return { err: 'no marker' }
    return { raw: h.slice(i, i + 260), len: h.length }
  })
}

export async function inspectReel({ page, url }) {
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 60000 })
  await page.waitForTimeout(1500)
  const data = await readPageData(page)
  return {
    dash: data.dash.slice(0, 8),
    versions: data.versions.map((v) => ({ w: v.width, h: v.height })),
    duration: data.duration,
  }
}

export async function downloadReel({ page, url, outPath, timeoutMs = 240000 }) {
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 60000 })
  await page.waitForTimeout(1800)

  let data = await readPageData(page)
  let { stream, kind } = pickStream(data)
  if (!stream) {
    await page.waitForTimeout(2500)
    data = await readPageData(page)
    ;({ stream, kind } = pickStream(data))
  }
  if (!stream) {
    return { ok: false, error: 'no video stream found (login wall or blocked page)' }
  }

  const started = Date.now()
  const size = await page.evaluate(async ({ src, timeoutMs }) => {
    const ctrl = new AbortController()
    const timer = setTimeout(() => ctrl.abort(), timeoutMs)
    try {
      const res = await fetch(src, { signal: ctrl.signal })
      if (!res.ok) throw new Error('HTTP ' + res.status)
      const buf = await res.arrayBuffer()
      window.__dlBuf = buf
      window.__dlSize = buf.byteLength
      return buf.byteLength
    } finally {
      clearTimeout(timer)
    }
  }, { src: stream.url, timeoutMs })

  if (!size) return { ok: false, error: 'empty video body' }

  fs.mkdirSync(path.dirname(outPath), { recursive: true })
  const fd = fs.openSync(outPath, 'w')
  try {
    for (let off = 0; off < size; off += CHUNK) {
      const len = Math.min(CHUNK, size - off)
      const b64 = await page.evaluate(({ off, len }) => {
        const u8 = new Uint8Array(window.__dlBuf, off, len)
        let s = ''
        const step = 0x8000
        for (let i = 0; i < u8.length; i += step) {
          s += String.fromCharCode.apply(null, u8.subarray(i, i + step))
        }
        return btoa(s)
      }, { off, len })
      fs.writeSync(fd, Buffer.from(b64, 'base64'))
    }
  } finally {
    fs.closeSync(fd)
    await page.evaluate(() => { window.__dlBuf = null }).catch(() => {})
  }

  return {
    ok: true,
    bytes: size,
    width: stream.width,
    height: stream.height,
    kind,
    has_audio: kind === 'progressive',
    duration: data.duration,
    username: data.username,
    elapsed_ms: Date.now() - started,
  }
}
