// 決勝の動画の画面を録る: node record.mjs plan.json
// plan.json: { base, out_dir, width, height, beats: [{ action, dur }] }。ネットへの通信は止める（オフラインのデモ）。
// 書くもの: out_dir/screen.webm と out_dir/offsets.json（各 beat の始まり、録画の始まりからの秒）
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const { chromium } = createRequire(import.meta.url)('playwright');   // 全体に入っている playwright も使えるように

const plan = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const { base, out_dir: out, width: W, height: H } = plan;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: W, height: H }, recordVideo: { dir: out, size: { width: W, height: H } } });
const page = await ctx.newPage();
const t0 = Date.now();
await page.route((u) => !u.href.startsWith(base), (r) => r.abort());
let where = '';

async function goto(url) {
  if (where === url) return;
  await page.goto(url, { waitUntil: 'load' });
  where = url;
}
async function demo() {
  const url = `${base}/docs/p4/`;
  if (where !== url) { await goto(url); await page.waitForFunction(() => window.p4demo && document.querySelector('#list li')); await sleep(300); }
}
// 地図の中の要素で scrollIntoView すると地図がずれるので、横の欄の要素だけ見えるところまで動かす
async function highlight(sel, on = true) {
  await page.evaluate(([s, on]) => {
    document.querySelectorAll('.rec-hl').forEach((e) => { e.classList.remove('rec-hl'); e.style.outline = ''; e.style.outlineOffset = ''; });
    const e = s ? document.querySelector(s) : null;
    if (e && on) { e.classList.add('rec-hl'); e.style.outline = '4px solid #D9822B'; e.style.outlineOffset = '4px'; if (e.closest('aside')) e.scrollIntoView({ behavior: 'smooth', block: 'center' }); }
  }, [sel, on]);
}
async function aside(y) { await page.evaluate((y) => document.querySelector('aside').scrollTo({ top: y, behavior: 'smooth' }), y); }

const ACTIONS = {
  async slide(id, hl) { await goto(`${base}/scripts/p4_video/slides.html?s=${id}`); if (hl) await highlight(`#${hl}`); },
  async hl(id) { await highlight(`#${id}`); },   // スライドの中の 1 か所を囲む（ページは読み直さない）
  async overview() { await demo(); await aside(0); await highlight('.what'); },   // 「何を作ったか」の説明と、制約を全部満たす印
  async kpis() { await demo(); await highlight('#kpis'); },
  async zoom_rithala() {
    await demo(); await highlight('', false); await aside(0);
    await page.evaluate(() => { window.p4demo.map.flyTo([28.72, 77.10], 13, { duration: 2 }); });
  },
  async open_route() { await demo(); await page.evaluate(() => window.p4demo.openRoute('Rithala #1', 13)); await sleep(1500); await highlight('.leaflet-popup-content table'); },
  async battery() { await highlight('.pop svg.battery'); },
  async warning() { await highlight('.pop .flag'); },
  async heat_reason() {
    await highlight('', false);
    await page.evaluate(() => { window.p4demo.map.closePopup(); window.p4demo.map.flyTo([28.64, 77.12], 11, { duration: 1.5 }); });
    await sleep(1600);
    await page.check('input[name=heat][value=reason]');
    await highlight('#heat-legend');
  },
  async plans() {
    await page.check('input[name=heat][value=off]');
    await highlight('#plans table');
  },
  async width_note() { await highlight('#width .check'); },
  async hold() {},
};

const offsets = [];
for (const b of plan.beats) {
  const start = (Date.now() - t0) / 1000;
  offsets.push(start);
  const [name, arg, arg2] = b.action.split(':');
  if (!ACTIONS[name]) throw new Error(`unknown action ${name}`);
  await ACTIONS[name](arg, arg2);
  const left = start * 1000 + b.dur * 1000 - (Date.now() - t0);
  if (left > 0) await sleep(left);
}
const end = (Date.now() - t0) / 1000;
await sleep(300);
const video = page.video();
await ctx.close();
await browser.close();
fs.renameSync(await video.path(), path.join(out, 'screen.webm'));
fs.writeFileSync(path.join(out, 'offsets.json'), JSON.stringify({ offsets, end }));
console.log('recorded', end.toFixed(1), 's');
