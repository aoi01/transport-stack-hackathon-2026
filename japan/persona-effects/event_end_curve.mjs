// 終演時刻アラート（熊本県 POC）のモデルで、会場ごと・曜日ごとに終演時刻を動かしたときの「帰れない人」と臨時バスの台数を並べる。
// 使い方: node event_end_curve.mjs ../event-return/web
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
const dir = process.argv[2];
const core = await import(pathToFileURL(path.resolve(dir, "core.js")).href);
const load = (f) => JSON.parse(fs.readFileSync(path.join(dir, "data", f), "utf8"));
const D = { mesh: load("mesh.json"), net: load("net.json"), venues: load("venues.json"), meta: load("meta.json") };
const hm = core.hm;
const venues = D.venues.map(v => v.id);
console.log("venues", D.venues.map(v => v.id + ":" + v.name + ":clear" + v.clear).join(" | "));
for (const vid of venues) {
  for (const bit of [2]) {
    const out = [];
    for (const e of [1080, 1110, 1140, 1170, 1200, 1230, 1260, 1290]) {
      const R = core.evaluate(D, { venue: vid, day: bit, end: e, attendees: 5000, share: 0.3 });
      out.push(`${hm(e)} ${Math.round(R.ng*100)}%/${Math.round(R.ngPeople)}人/臨時${R.extra}`);
    }
    const R0 = core.evaluate(D, { venue: vid, day: bit, end: 1260, attendees: 5000, share: 0.3 });
    console.log(vid, "sat", "safe5", hm(R0.safe5), "safe10", hm(R0.safe10), "lastDep", hm(R0.lastDep));
    console.log("  ", out.join(" | "));
  }
}
// えがお weekday + sunday too
for (const bit of [1, 4]) {
  const out = [];
  for (const e of [1140, 1170, 1200, 1230, 1260]) {
    const R = core.evaluate(D, { venue: "egao", day: bit, end: e, attendees: 5000, share: 0.3 });
    out.push(`${hm(e)} ${Math.round(R.ng*100)}%/${Math.round(R.ngPeople)}人/臨時${R.extra}`);
  }
  console.log("egao bit", bit, out.join(" | "));
}
