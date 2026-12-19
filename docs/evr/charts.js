/* 既存バス路線の EV 化シミュレータ: グラフ（SVG を自分で描く。外部ライブラリなし）。
 * 折れ線・面グラフ（十字線とツールチップ、凡例、基準線、表での表示）と、行の中に置く小さな折れ線。
 * SVG の要素と属性: https://developer.mozilla.org/ja/docs/Web/SVG
 * ポインターの動き（pointermove など）: https://developer.mozilla.org/ja/docs/Web/API/Pointer_events
 */
(function (root) {
  "use strict";
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const NS = "http://www.w3.org/2000/svg";

  /** 目盛りの刻みを、きりのよい数にする。 */
  function niceStep(span, n) {
    const raw = span / Math.max(n, 1);
    const p = Math.pow(10, Math.floor(Math.log10(raw)));
    const m = raw / p;
    return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * p;
  }
  function ticks(min, max, n) {
    const step = niceStep(max - min || 1, n);
    const out = [];
    for (let v = Math.ceil(min / step - 1e-9) * step; v <= max + step * 1e-6; v += step) out.push(+v.toFixed(10));
    return out;
  }

  /** y の値を x の位置で内挿する（pts は x の小さい順）。 */
  function valueAt(pts, x) {
    if (!pts.length) return null;
    if (x <= pts[0][0]) return pts[0][1];
    for (let i = 1; i < pts.length; i++) {
      if (x <= pts[i][0]) {
        const a = pts[i - 1], b = pts[i];
        const t = b[0] === a[0] ? 1 : (x - a[0]) / (b[0] - a[0]);
        return a[1] + (b[1] - a[1]) * t;
      }
    }
    return pts[pts.length - 1][1];
  }

  /**
   * 折れ線グラフを el の中に描く。
   * cfg: { label, series: [{ name, color, pts: [[x, y]], area, step }], xMin, xMax, xTicks: [{ v, label }], yMin, yMax,
   *        yTicks: [{ v, label }], refs: [{ y, label }], bands: [{ x0, x1 }], tip: (x) => HTML, height,
   *        table: { head: [..], rows: [[..]] }, tableOpen, onTable: (開いているか) => void }
   */
  function line(el, cfg) {
    const W = Math.max(280, Math.floor(el.clientWidth || 320));
    const H = cfg.height || 200;
    const padL = cfg.padL || 44, padR = 12, padT = 12, padB = 26;
    const iw = W - padL - padR, ih = H - padT - padB;
    const x0 = cfg.xMin, x1 = cfg.xMax, y0 = cfg.yMin, y1 = cfg.yMax;
    const sx = (x) => padL + (x - x0) / (x1 - x0 || 1) * iw;
    const sy = (y) => padT + (1 - (y - y0) / (y1 - y0 || 1)) * ih;
    const f = (v) => v.toFixed(1);
    let g = "";
    // 充電などの時間帯（うすい帯）
    for (const b of cfg.bands || []) {
      const a = Math.max(b.x0, x0), z = Math.min(b.x1, x1);
      if (z > a) g += `<rect class="ch-band" x="${f(sx(a))}" y="${padT}" width="${f(sx(z) - sx(a))}" height="${ih}"></rect>`;
    }
    // 横の目盛り線と y の目盛り
    for (const t of cfg.yTicks) {
      const y = sy(t.v);
      g += `<line class="${t.v === y0 ? "ch-axis" : "ch-grid"}" x1="${padL}" x2="${W - padR}" y1="${f(y)}" y2="${f(y)}"></line>`;
      g += `<text class="ch-tick" x="${padL - 6}" y="${f(y + 4)}" text-anchor="end">${esc(t.label)}</text>`;
    }
    for (const t of cfg.xTicks) {
      const x = sx(t.v);
      g += `<line class="ch-axis" x1="${f(x)}" x2="${f(x)}" y1="${padT + ih}" y2="${padT + ih + 4}"></line>`;
      g += `<text class="ch-tick" x="${f(x)}" y="${H - 6}" text-anchor="middle">${esc(t.label)}</text>`;
    }
    // 基準線（破線。名前と数字を添える）
    for (const r of cfg.refs || []) {
      if (r.y < y0 || r.y > y1) continue;
      const y = sy(r.y);
      g += `<line class="ch-ref" x1="${padL}" x2="${W - padR}" y1="${f(y)}" y2="${f(y)}"></line>`;
      g += `<text class="ch-reflabel" x="${W - padR - 2}" y="${f(y - 5)}" text-anchor="end">${esc(r.label)}</text>`;
    }
    // 系列
    cfg.series.forEach((s, k) => {
      if (!s.pts.length) return;
      let d = "";
      s.pts.forEach((p, i) => {
        const X = f(sx(Math.min(Math.max(p[0], x0), x1))), Y = f(sy(Math.min(Math.max(p[1], y0), y1)));
        if (i && s.step) d += `H${X}`;
        d += `${i ? (s.step ? "V" : "L") : "M"}${s.step && i ? Y : X + " " + Y}`;
      });
      if (s.area) {
        const first = s.pts[0], last = s.pts[s.pts.length - 1];
        g += `<path class="ch-area" style="fill:${s.color}" d="${d}L${f(sx(Math.min(last[0], x1)))} ${f(sy(y0))}L${f(sx(Math.max(first[0], x0)))} ${f(sy(y0))}Z"></path>`;
      }
      g += `<path class="ch-line" style="stroke:${s.color}" d="${d}"></path>`;
      if (s.endDot) {
        const last = s.pts[s.pts.length - 1];
        g += `<circle class="ch-dot" style="fill:${s.color}" cx="${f(sx(last[0]))}" cy="${f(sy(last[1]))}" r="4"></circle>`;
      }
      g += `<circle class="ch-hover" data-k="${k}" style="fill:${s.color}" r="4.5" cx="-99" cy="-99"></circle>`;
    });
    g += `<line class="ch-cross" x1="-99" x2="-99" y1="${padT}" y2="${padT + ih}"></line>`;
    g += `<rect class="ch-hit" x="${padL}" y="${padT}" width="${iw}" height="${ih}"></rect>`;

    const legend = cfg.series.length > 1
      ? `<div class="ch-legend">${cfg.series.map((s) => `<span><i style="background:${s.color}"></i>${esc(s.name)}</span>`).join("")}</div>` : "";
    const tbl = cfg.table
      ? `<div class="ch-tablewrap" ${cfg.tableOpen ? "" : "hidden"}><table class="tbl"><thead><tr>${cfg.table.head.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${
        cfg.table.rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>` : "";
    el.classList.add("chart");
    el.innerHTML = `${legend}<div class="ch-plot"><svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${esc(cfg.label || "")}">${g}</svg><div class="ch-tip" hidden></div></div>${
      cfg.table ? `<button type="button" class="linkbtn ch-tablebtn" aria-expanded="${cfg.tableOpen ? "true" : "false"}">${cfg.tableOpen ? "表を閉じる" : "表で見る"}</button>` : ""}${tbl}`;

    const svg = el.querySelector("svg"), tip = el.querySelector(".ch-tip"), cross = el.querySelector(".ch-cross");
    const dots = [...el.querySelectorAll(".ch-hover")];
    const hide = () => { tip.hidden = true; cross.setAttribute("x1", -99); cross.setAttribute("x2", -99); dots.forEach((c) => c.setAttribute("cx", -99)); };
    const move = (ev) => {
      const box = svg.getBoundingClientRect();
      const px = (ev.clientX - box.left) * (W / box.width);
      if (px < padL - 2 || px > W - padR + 2) { hide(); return; }
      let x = x0 + (Math.min(Math.max(px, padL), W - padR) - padL) / iw * (x1 - x0);
      if (cfg.snap) x = cfg.snap(x);
      const X = sx(x);
      cross.setAttribute("x1", f(X)); cross.setAttribute("x2", f(X));
      dots.forEach((c) => {
        const s = cfg.series[+c.dataset.k];
        const v = s.at ? s.at(x) : valueAt(s.pts, x);
        if (v == null) { c.setAttribute("cx", -99); return; }
        c.setAttribute("cx", f(X)); c.setAttribute("cy", f(sy(Math.min(Math.max(v, y0), y1))));
      });
      const html = cfg.tip ? cfg.tip(x) : null;
      if (!html) { tip.hidden = true; return; }
      tip.innerHTML = html; tip.hidden = false;
      const tw = tip.offsetWidth, left = X + 12 + tw > W ? X - 12 - tw : X + 12;
      tip.style.left = Math.max(0, left) * (box.width / W) + "px";
      tip.style.top = "6px";
    };
    svg.addEventListener("pointermove", move);
    svg.addEventListener("pointerdown", move);
    svg.addEventListener("pointerleave", hide);
    const btn = el.querySelector(".ch-tablebtn");
    if (btn) btn.addEventListener("click", () => {
      const wrap = el.querySelector(".ch-tablewrap");
      wrap.hidden = !wrap.hidden;
      btn.setAttribute("aria-expanded", wrap.hidden ? "false" : "true");
      btn.textContent = wrap.hidden ? "表で見る" : "表を閉じる";
      if (cfg.onTable) cfg.onTable(!wrap.hidden);
    });
  }

  /** 行の中に置く小さな折れ線（軸なし）。pts: [[x, y]]、ref: 基準の y。SVG の文字列を返す。 */
  function spark(pts, o) {
    const W = o.width || 120, H = o.height || 28, pad = 3;
    if (!pts.length) return "";
    const x0 = o.xMin, x1 = o.xMax, y0 = o.yMin, y1 = o.yMax;
    const sx = (x) => pad + (x - x0) / (x1 - x0 || 1) * (W - 2 * pad);
    const sy = (y) => pad + (1 - (Math.min(Math.max(y, y0), y1) - y0) / (y1 - y0 || 1)) * (H - 2 * pad);
    const d = pts.map((p, i) => `${i ? "L" : "M"}${sx(p[0]).toFixed(1)} ${sy(p[1]).toFixed(1)}`).join("");
    const last = pts[pts.length - 1], first = pts[0];
    let low = pts[0];
    for (const p of pts) if (p[1] < low[1]) low = p;
    const ref = o.ref != null ? `<line class="ch-ref" x1="${pad}" x2="${W - pad}" y1="${sy(o.ref).toFixed(1)}" y2="${sy(o.ref).toFixed(1)}"></line>` : "";
    return `<svg class="spark" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true">${ref}` +
      `<path class="ch-area" style="fill:${o.color}" d="${d}L${sx(last[0]).toFixed(1)} ${sy(y0).toFixed(1)}L${sx(first[0]).toFixed(1)} ${sy(y0).toFixed(1)}Z"></path>` +
      `<path class="ch-line" style="stroke:${o.color};stroke-width:1.5" d="${d}"></path>` +
      `<circle style="fill:${o.color}" cx="${sx(low[0]).toFixed(1)}" cy="${sy(low[1]).toFixed(1)}" r="2.5"></circle></svg>`;
  }

  root.EVRCharts = { line, spark, ticks, valueAt, NS };
})(typeof self !== "undefined" ? self : this);
