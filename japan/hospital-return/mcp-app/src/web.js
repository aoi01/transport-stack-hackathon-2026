// Web page entry for 通院の帰り便ナビ (published as a claude.ai artifact from ../web/).
// Loads data/*.json next to the page, remembers the last choices in localStorage, and routes the four views on the hash.
import "./ui.css";
import { mountUI, skeleton, VIEWS } from "./ui.js";

const root = document.getElementById("app");
root.innerHTML = skeleton(false);

const FILES = ["hospitals", "stops", "places", "profiles", "labels", "pharmacies", "feeds"];
const store = {
  get(k) { try { return JSON.parse(localStorage.getItem("kaeri." + k)); } catch { return null; } },
  set(k, v) { try { localStorage.setItem("kaeri." + k, JSON.stringify(v)); } catch { /* storage may be unavailable */ } },
};
const viewOf = () => { const v = location.hash.slice(1); return VIEWS.includes(v) ? v : "yoyaku"; };

Promise.all(FILES.map((f) => fetch("data/" + f + ".json").then((r) => { if (!r.ok) throw new Error(f + " " + r.status); return r.json(); })))
  .then((res) => {
    const ui = mountUI(root, Object.fromEntries(FILES.map((f, i) => [f, res[i]])), { store });
    ui.apply({ view: viewOf() });
    window.addEventListener("hashchange", () => { ui.setView(viewOf()); window.scrollTo(0, 0); });
  })
  .catch((e) => {
    root.innerHTML = '<div class="kb-wrap" style="padding-top:24px"><div class="card"><p>データを読み込めませんでした（' + String(e.message).replace(/[<&]/g, "") + "）。ページを開き直してください。</p></div></div>";
  });
