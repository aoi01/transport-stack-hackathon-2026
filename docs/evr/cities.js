/* このアプリで選べる都市の一覧。上から順に読み込みを試し、データのある最初の都市を開く。
 * file は tsh.evr_build が書くデータ（window.EVR_DATA[key]）。basemap は下地の地図（なくても動く）。 */
window.EVR_CITIES = [
  { key: "yokohama", name: "横浜市営バス", file: "data/yokohama.js", basemap: { file: "basemap_yokohama.js", global: "JP_BASEMAP" } },
  { key: "sample", name: "作りものの町（動作確認用）", file: "data/sample.js" },
];
