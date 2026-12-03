import { chromium } from 'playwright'
import fs from 'fs'
import { execSync } from 'child_process'

const BASE = 'http://localhost:8000'
const script = JSON.parse(fs.readFileSync('/Users/javierolivieri/projects/creators-ai-challenge/docs/video/script.json', 'utf8'))
const dur = (id) => parseFloat(execSync(`ffprobe -v error -show_entries format=duration -of csv=p=0 audio/${id}.wav`).toString())
const only = process.argv[2] ? process.argv[2].split(',') : null
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

fs.rmSync('rec', { recursive: true, force: true })
const browser = await chromium.launch()
const ctx = await browser.newContext({ viewport: { width: 1280, height: 720 }, recordVideo: { dir: 'rec', size: { width: 1280, height: 720 } } })
await ctx.request.post(`${BASE}/api/auth/login`, { data: { username: 'demo', password: 'change-me' } })

// Prep (not recorded content): clear the seed's pending requests so only the demo's request is shown.
{
  const creators = await (await ctx.request.get(`${BASE}/api/creators`)).json()
  const tomas = creators.find((c) => c.slug === 'tomas-ibarra')
  const escs = await (await ctx.request.get(`${BASE}/api/creators/${tomas.id}/escalations`)).json()
  for (const e of escs) {
    await ctx.request.post(`${BASE}/api/escalations/${e.id}/answer`, { data: { decision: 'reject', note: '', input_id: crypto.randomUUID() } })
  }
  await sleep(escs.length ? 15000 : 0)
}
const page = await ctx.newPage()
const T0 = Date.now()
const now = () => (Date.now() - T0) / 1000
await page.request.post(`${BASE}/api/auth/login`, { data: { username: 'demo', password: 'change-me' } })

await page.goto(`${BASE}/#/brand/tomas-ibarra`)
await page.waitForLoadState('networkidle')

const CAP = `position:fixed;left:50%;bottom:28px;transform:translateX(-50%);max-width:1000px;padding:10px 18px;border-radius:10px;background:rgba(0,0,0,.78);color:#fff;font:600 22px/1.35 -apple-system,Helvetica,Arial,sans-serif;text-align:center;z-index:2147483647;pointer-events:none`
async function caption(text) {
  await page.evaluate(([t, css]) => {
    let el = document.getElementById('__cap')
    if (!el) { el = document.createElement('div'); el.id = '__cap'; el.style.cssText = css; document.body.appendChild(el) }
    el.textContent = t; el.style.display = t ? 'block' : 'none'
  }, [text, CAP]).catch(() => {})
}
const srt = []
const fmt = (s) => { const ms = Math.round(s * 1000); const p = (n, w = 2) => String(n).padStart(w, '0'); return `${p(Math.floor(ms / 3600000))}:${p(Math.floor(ms / 60000) % 60)}:${p(Math.floor(ms / 1000) % 60)},${p(ms % 1000, 3)}` }
const sceneTimes = {}

function sentences(t) { return t.match(/[^.!?]+[.!?]+/g)?.map((x) => x.trim()) ?? [t] }
function startCaptions(scene, t0, total) {
  const parts = sentences(scene.narration); const chars = parts.reduce((a, p) => a + p.length, 0)
  let at = 0
  return (async () => {
    for (const p of parts) {
      const d = (p.length / chars) * total
      srt.push({ a: t0 + at, b: t0 + at + d, text: p })
      await caption(p); await sleep(d * 1000); at += d
    }
    await caption('')
  })()
}

let convId = null
let s6waits = 0
async function waitReply(scene) {
  await sleep(1500)
  const m = page.url().match(/#\/brand\/[^/]+\/([0-9a-f-]{36})/)
  if (m) convId = m[1]
  for (let i = 0; i < 90; i++) {
    if (scene.id === 's6') {
      if (false) { if (await page.getByRole('button', { name: 'Approve exactly this' }).isEnabled({ timeout: 500 }).catch(() => false)) break }
      else if (await page.getByText('was sent and the conversation continued').count()) break
    } else if (convId) {
      const r = await page.request.get(`${BASE}/api/conversations/${convId}`)
      const j = await r.json().catch(() => ({}))
      if (!j.active_input) break
    }
    await sleep(1000)
  }
  await sleep(1200)
  if (scene.id === 's6') s6waits++
}
async function click(text) {
  const loc = (() => {
    if (text === 'guard') return page.getByText('guard', { exact: true }).first()
    if (text === 'commit') return page.getByText('commit', { exact: true }).last()
    if (text === 'ByteForge Keyboards') return page.getByText('ByteForge Keyboards').first()
    return page.getByRole('button', { name: text }).or(page.getByRole('link', { name: text })).or(page.getByText(text, { exact: false })).first()
  })()
  await loc.scrollIntoViewIfNeeded({ timeout: 4000 }).catch(() => {})
  await loc.click({ timeout: 8000 })
  await sleep(900)
}
async function typeMsg(a) {
  const note = a.note || ''
  const field = note.includes('own words') ? page.getByLabel('In your own words') : note.includes('Brand name') ? page.getByLabel('Brand name') : note.includes('first message') ? page.getByLabel('Your first message') : page.getByLabel('Your message')
  await field.click(); await field.pressSequentially(a.text, { delay: 22 }); await sleep(500)
}

for (const scene of script) {
  if (only && !only.includes(scene.id)) continue
  const t0 = now(); const total = dur(scene.id) + 0.8
  if (scene.screen.url_hash) { await page.goto(`${BASE}/${scene.screen.url_hash}`); await sleep(1200) }
  const caps = startCaptions(scene, t0, dur(scene.id))
  try {
    for (const a of scene.screen.actions) {
      if (a.do === 'hold') await sleep(2200)
      else if (a.do === 'scroll') { await page.mouse.wheel(0, 350); await sleep(1800) }
      else if (a.do === 'type_message') await typeMsg(a)
      else if (a.do === 'click_text') await click(a.text)
      else if (a.do === 'wait_for_reply') await waitReply(scene)
    }
  } catch (e) { console.error('ERR', scene.id, e.message.split('\n')[0]); await page.screenshot({ path: `err-${scene.id}.png` }) }
  await caps; if (process.env.SHOT) await page.screenshot({ path: `shot-${scene.id}.png` })
  const left = total - (now() - t0)
  if (left > 0) await sleep(left * 1000)
  sceneTimes[scene.id] = t0
  console.log(scene.id, 'start', t0.toFixed(1), 'len', (now() - t0).toFixed(1))
}
fs.writeFileSync('times.json', JSON.stringify(sceneTimes))
fs.writeFileSync('subs.srt', srt.map((s, i) => `${i + 1}\n${fmt(s.a)} --> ${fmt(s.b)}\n${s.text}\n`).join('\n'))
await ctx.close(); await browser.close()
console.log('done', fs.readdirSync('rec'))
