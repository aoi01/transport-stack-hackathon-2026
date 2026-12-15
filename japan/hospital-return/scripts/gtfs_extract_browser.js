// Extracts, for each hospital, the weekday trips that leave from a stop within 300 m of it.
// Run in a browser tab opened on https://api.gtfs-data.jp/v2/feeds (same-origin fetch of the feed zips),
// e.g. from the DevTools console. The cloud container used for this POC cannot reach gtfs-data.jp directly.
// Input:  window.__H = [[lat, lon], ...] in the order of data/raw/mhlw_mie.json "hospitals".
// Output: window.__T (saved as data/raw/transit_mie_raw.json), then scripts/build_data.py makes web/data/*.json.
// GTFS-JP feeds: GTFSデータリポジトリ (https://gtfs-data.jp/), CC BY 4.0, each feed's publisher.

window.unzip = async (buf) => {
  const dv = new DataView(buf), u8 = new Uint8Array(buf);
  let i = u8.length - 22;
  while (i >= 0 && dv.getUint32(i, true) !== 0x06054b50) i--;
  const n = dv.getUint16(i + 10, true);
  let off = dv.getUint32(i + 16, true);
  const out = {};
  for (let k = 0; k < n; k++) {
    const method = dv.getUint16(off + 10, true), csize = dv.getUint32(off + 20, true);
    const nl = dv.getUint16(off + 28, true), el = dv.getUint16(off + 30, true), cl = dv.getUint16(off + 32, true);
    const lho = dv.getUint32(off + 42, true);
    const name = new TextDecoder().decode(u8.subarray(off + 46, off + 46 + nl));
    const ln = dv.getUint16(lho + 26, true), le = dv.getUint16(lho + 28, true), st = lho + 30 + ln + le;
    out[name.split("/").pop()] = { method, data: u8.subarray(st, st + csize) };
    off += 46 + nl + el + cl;
  }
  return out;
};
window.inflate = async (e) => {
  if (e.method === 0) return e.data;
  const s = new Blob([e.data]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
  return new Uint8Array(await new Response(s).arrayBuffer());
};

window.extractTrips = async ({ date = "20261216", dow = "wednesday", radius = 300, pref = "24" } = {}) => {
  const H = window.__H;
  const feeds = (await (await fetch("/v2/feeds")).json()).body.filter((f) => String(f.feed_pref_id) === pref);
  const rad = Math.PI / 180;
  const dist = (a, b, c, d) => { const x = (d - b) * rad * Math.cos(((a + c) / 2) * rad), y = (c - a) * rad; return Math.sqrt(x * x + y * y) * 6371000; };
  const dec = new TextDecoder("utf-8");
  const split = (l) => {
    if (l.indexOf('"') < 0) return l.split(",").map((s) => s.trim());
    const out = []; let cur = "", q = false;
    for (let i = 0; i < l.length; i++) {
      const ch = l[i];
      if (q) { if (ch === '"') { if (l[i + 1] === '"') { cur += '"'; i++; } else q = false; } else cur += ch; }
      else if (ch === '"') q = true; else if (ch === ",") { out.push(cur.trim()); cur = ""; } else cur += ch;
    }
    out.push(cur.trim());
    return out;
  };
  const parse = (u8) => { let t = dec.decode(u8); if (t.charCodeAt(0) === 0xfeff) t = t.slice(1); const lines = t.split(/\r?\n/); const hdr = split(lines[0]); return { lines, col: (n) => hdr.indexOf(n) }; };
  const rows = function* (f) { for (let i = 1; i < f.lines.length; i++) if (f.lines[i]) yield split(f.lines[i]); };
  const tm = (s) => { if (!s) return null; const p = s.split(":"); if (p.length < 2) return null; const v = +p[0] * 60 + +p[1]; return isNaN(v) ? null : v; };
  const stops = [], sidx = new Map(), profiles = [], pidx = new Map(), labels = [], lidx = new Map(), hosp = {};
  const gidx = (fi, id, si) => { const k = fi + "|" + id; let v = sidx.get(k); if (v === undefined) { v = stops.length; sidx.set(k, v); stops.push([si.name, +si.lat.toFixed(5), +si.lon.toFixed(5), fi]); } return v; };
  for (let fi = 0; fi < feeds.length; fi++) {
    const f = feeds[fi];
    const z = await window.unzip(await (await fetch(`/v2/organizations/${f.organization_id}/feeds/${f.feed_id}/files/feed.zip?rid=current`)).arrayBuffer());
    const get = async (n) => (z[n] ? parse(await window.inflate(z[n])) : null);
    // stops within `radius` of each hospital
    const st = await get("stops.txt"), sinfo = new Map();
    const c1 = { id: st.col("stop_id"), nm: st.col("stop_name"), la: st.col("stop_lat"), lo: st.col("stop_lon"), lt: st.col("location_type") };
    let any = 0;
    for (const r of rows(st)) {
      const lt = c1.lt >= 0 ? r[c1.lt] || "" : "";
      if (lt !== "" && lt !== "0") continue;
      const la = +r[c1.la], lo = +r[c1.lo], near = [];
      for (let h = 0; h < H.length; h++) { const d = dist(la, lo, H[h][0], H[h][1]); if (d <= radius) near.push([h, Math.round(d)]); }
      if (near.length) any++;
      sinfo.set(r[c1.id], { name: r[c1.nm], lat: la, lon: lo, near });
    }
    if (!any) continue;
    for (const [id, si] of sinfo) for (const [h, d] of si.near) { const o = hosp[h] || (hosp[h] = { near: {}, trips: [] }); o.near[gidx(fi, id, si)] = d; }
    // services running on `date`
    const act = new Set();
    const cal = await get("calendar.txt");
    if (cal) { const c = { s: cal.col("service_id"), w: cal.col(dow), a: cal.col("start_date"), b: cal.col("end_date") }; for (const r of rows(cal)) if (r[c.w] === "1" && r[c.a] <= date && r[c.b] >= date) act.add(r[c.s]); }
    const cd = await get("calendar_dates.txt");
    if (cd) { const c = { s: cd.col("service_id"), d: cd.col("date"), t: cd.col("exception_type") }; for (const r of rows(cd)) if (r[c.d] === date) { if (r[c.t] === "1") act.add(r[c.s]); else if (r[c.t] === "2") act.delete(r[c.s]); } }
    const rt = await get("routes.txt"), rmap = new Map();
    if (rt) { const c = { id: rt.col("route_id"), sn: rt.col("route_short_name"), ln: rt.col("route_long_name"), ty: rt.col("route_type") }; for (const r of rows(rt)) rmap.set(r[c.id], [r[c.sn] || "", r[c.ln] || "", r[c.ty] || ""]); }
    const tr = await get("trips.txt"), tmap = new Map();
    const c2 = { id: tr.col("trip_id"), s: tr.col("service_id"), r: tr.col("route_id"), hs: tr.col("trip_headsign") };
    for (const r of rows(tr)) if (act.has(r[c2.s])) tmap.set(r[c2.id], { r: r[c2.r], hs: c2.hs >= 0 ? r[c2.hs] || "" : "", st: [] });
    const sT = await get("stop_times.txt");
    const c3 = { t: sT.col("trip_id"), a: sT.col("arrival_time"), d: sT.col("departure_time"), s: sT.col("stop_id"), q: sT.col("stop_sequence"), pu: sT.col("pickup_type"), dr: sT.col("drop_off_type") };
    for (const r of rows(sT)) { const t = tmap.get(r[c3.t]); if (t) t.st.push([+r[c3.q], r[c3.s], tm(r[c3.a]), tm(r[c3.d]), c3.pu >= 0 ? r[c3.pu] || "0" : "0", c3.dr >= 0 ? r[c3.dr] || "0" : "0"]); }
    for (const t of tmap.values()) {
      const s = t.st, n = s.length;
      if (n < 2) continue;
      s.sort((a, b) => a[0] - b[0]);
      for (const x of s) { if (x[2] == null) x[2] = x[3]; if (x[3] == null) x[3] = x[2]; }
      let last = -1; // interpolate missing times
      for (let i = 0; i < n; i++) if (s[i][3] != null) { if (last >= 0 && i - last > 1) for (let k = last + 1; k < i; k++) { const v = Math.round(s[last][3] + ((s[i][2] - s[last][3]) * (k - last)) / (i - last)); s[k][2] = v; s[k][3] = v; } last = i; }
      const hs = new Set();
      for (const x of s) { const si = sinfo.get(x[1]); if (si) for (const p of si.near) hs.add(p[0]); }
      for (const h of hs) {
        const isN = (x) => { const si = sinfo.get(x[1]); return !!si && si.near.some((p) => p[0] === h); };
        // board at the first nearby stop (pickup allowed) that is followed by a stop away from the hospital
        let b = -1;
        for (let i = 0; i < n && b < 0; i++) if (isN(s[i]) && s[i][4] !== "1" && s[i][3] != null) for (let j = i + 1; j < n; j++) if (!isN(s[j])) { b = i; break; }
        if (b < 0) continue;
        const dep = s[b][3], ds = [];
        for (let j = b + 1; j < n; j++) { const x = s[j]; if (isN(x) || x[5] === "1" || x[2] == null) continue; const si = sinfo.get(x[1]); if (si) ds.push(gidx(fi, x[1], si), x[2] - dep); }
        if (!ds.length) continue;
        const pk = ds.join(",");
        let pi = pidx.get(pk);
        if (pi === undefined) { pi = profiles.length; pidx.set(pk, pi); profiles.push(ds); }
        const rr = rmap.get(t.r) || ["", "", ""], lk = [fi, rr[0], rr[1], t.hs, rr[2]].join("|");
        let li = lidx.get(lk);
        if (li === undefined) { li = labels.length; lidx.set(lk, li); labels.push([fi, rr[0], rr[1], t.hs, rr[2]]); }
        hosp[h].trips.push([gidx(fi, s[b][1], sinfo.get(s[b][1])), dep, pi, li]);
      }
    }
  }
  window.__T = {
    date, stops, profiles, labels, hosp,
    feeds: feeds.map((f) => [f.organization_name, f.feed_name, f.feed_license, f.latest_feed_start_date, f.latest_feed_end_date, f.organization_id, f.feed_id, f.organization_web_url || ""]),
  };
  return window.__T;
};
