// Cheat sheet: what each controller does in djay.
// Mirrors the mappings generated in ~/docs/traktor2djay (output/report.md). Update both together.
(function () {
  "use strict";
  var STEMS = ["Drums", "Bass", "Harmonic", "Vocals"];
  var LED = ["#ff4a00", "#ff00ff", "#00ff00", "#0000ff"];

  function cell(title, rows, led) {
    return '<div class="cheat-cell"><b>' + (led ? '<i style="--led:' + led + '"></i>' : "") + title + "</b><dl>" +
      rows.map(function (r) { return "<dt>" + r[0] + "</dt><dd>" + r[1] + "</dd>"; }).join("") + "</dl></div>";
  }
  function grid(cells) { return '<div class="cheat-grid">' + cells.join("") + "</div>"; }
  function table(head, rows) {
    return "<table><thead><tr>" + head.map(function (h) { return "<th>" + h + "</th>"; }).join("") + "</tr></thead><tbody>" +
      rows.map(function (r) { return "<tr>" + r.map(function (c, i) { return "<td" + (i === r.length - 1 ? ' class="cc"' : "") + ">" + c + "</td>"; }).join("") + "</tr>"; }).join("") +
      "</tbody></table>";
  }

  function twister() {
    var cells = ["Deck 1", "Deck 1", "Deck 2", "Deck 2"].map(function (d, i) {
      return '<div class="cheat-col' + (i > 1 ? " d2" : "") + '">' + d + "</div>";
    });
    STEMS.forEach(function (stem, r) {
      var vol = cell(stem, [["Turn", "Volume"], ["Push", "Mute"]], LED[r]);
      var eq = cell(stem, [["Turn", "Neural Mix EQ"], ["Push", "Solo"]], LED[r]);
      cells.push(vol, eq, eq, vol);
    });
    return grid(cells) + "<p>LED blinks when the stem is muted (outer columns) or soloed (inner columns), steady when off. " +
      "The ring shows purple when an EQ is centred. The side buttons do nothing in djay.</p>";
  }

  function lpd8() {
    // Top row = deck 2 knobs / pads 5-8, as on the hardware: knobs 1-4 deck 2, 5-8 deck 1; pads 1-4 deck 1, 5-8 deck 2.
    function page(k1, k2, p1, p2) {
      var knobs = [], pads = [];
      for (var i = 0; i < 4; i++) knobs.push(cell("Knob " + (i + 1), [k1[i]]));
      for (i = 0; i < 4; i++) knobs.push(cell("Knob " + (i + 5), [k2[i]]));
      for (i = 0; i < 4; i++) pads.push(cell("Pad " + (i + 5), [p2[i]]));
      for (i = 0; i < 4; i++) pads.push(cell("Pad " + (i + 1), [p1[i]]));
      return '<div class="cheat-pair">' + grid(pads) + grid(knobs) + "</div>";
    }
    function deck(n, names) { return names.map(function (x) { return ["D" + n, x]; }); }
    var mute = STEMS.map(function (s) { return s + " mute"; }), vol = STEMS.map(function (s) { return s + " volume"; });
    var sel = STEMS.map(function (s) { return "Filter " + s.toLowerCase(); });
    var sweep = STEMS.map(function () { return "Filter sweep"; });
    var fxk = ["Wet/dry, all FX", "FX 1 amount", "FX 2 amount", "FX 3 amount"], fxp = ["FX on, hold", "FX 1, hold", "FX 2, hold", "FX 3, hold"];
    return "<h2>Stems</h2>" + page(deck(2, vol), deck(1, vol), deck(1, mute), deck(2, mute)) +
      "<p>Pad 6 mutes only while held.</p>" +
      "<h2>Stem filter</h2>" + page(deck(2, sweep), deck(1, sweep), deck(1, sel), deck(2, sel)) +
      "<p>djay has one filter per deck. Tap a pad to choose the stem, then turn any filter knob for that deck.</p>" +
      "<h2>FX</h2>" + page(deck(1, fxk), deck(2, fxk), deck(2, fxp), deck(1, fxp)) +
      "<h2>FX page, pads sending CC</h2>" +
      table(["Action", "Deck 1", "Deck 2", "MIDI"], [
        ["FX 1 previous", "Pad 5", "Pad 1", "ch 5, CC 16 / 12"], ["FX 1 next", "Pad 6", "Pad 2", "ch 5, CC 17 / 13"],
        ["Deck FX on/off", "Pad 7", "Pad 4", "ch 5, CC 18 / 15"]]) +
      "<h2>Tap page</h2>" + table(["Action", "Deck 1", "Deck 2", "MIDI"], [["Tap BPM", "Pad 1", "Pad 5", "ch 2, C2 / E2"]]);
  }

  function streamdeck() {
    var h = ["Button", "Deck 1", "Deck 2", "MIDI"];
    return '<div class="cheat-pair"><div><h2>Decks</h2>' + table(h, [
      ["Load selected track", "&#10003;", "&#10003;", "CC 82 / 83"], ["Tap BPM", "&#10003;", "&#10003;", "CC 17 / 18"],
      ["Key", "&#10003;", "&#10003;", "CC 71 / 72"], ["Sync, hold", "both decks", "", "CC 118"], ["Quantize, hold", "both decks", "", "CC 110"]]) +
      "<h2>Stems</h2>" + table(h, [
      ["Mute", "&#10003;", "&#10003;", "CC 21&ndash;24 / 25&ndash;28"], ["Volume", "&#10003;", "&#10003;", "CC 40, 42, 44, 46 / 50, 52, 54, 56"],
      ["Choose stem to filter", "&#10003;", "&#10003;", "CC 61&ndash;64 / 65&ndash;68"], ["Filter sweep", "&#10003;", "&#10003;", "CC 41, 43, 45, 47 / 51, 53, 55, 57"]]) +
      "</div><div><h2>FX</h2>" + table(h, [
      ["FX on/off", "both decks", "", "CC 91"], ["FX on, hold", "&#10003;", "&#10003;", "CC 99 / 100"],
      ["FX 1, 2, 3 on/off", "both decks", "", "CC 92, 93, 94"], ["Wet/dry, all FX", "both decks", "", "CC 95"],
      ["FX 1, 2, 3 amount", "both decks", "", "CC 96, 97, 98"], ["FX 1 previous / next", "both decks", "", "CC 101 / 102"]]) +
      "<h2>Browse and preview</h2>" + table(["Button", "MIDI"], [
      ["Next track", "ch 2, CC 25"], ["Previous track", "ch 2, CC 26"], ["Preview selected track", "CC 30, ch 2 CC 28"], ["Locate track", "ch 2, CC 2"],
      ["Preview skip forward", "ch 2, CC 22"], ["Preview skip back", "ch 2, CC 23"]]) +
      "</div></div><p>Channel 1 unless shown. Within each group the order is drums, bass, harmonic, vocals. " +
      "Buttons do not light up to show djay&rsquo;s state. No function in djay: auto-gain view (CC 20, 29), load into preview (CC 31), " +
      "analyze (CC 89), CC 90 and ch 2 CC 29.</p>";
  }

  var TABS = [["Twister", twister], ["LPD8", lpd8], ["Stream Deck", streamdeck]];
  var el = document.createElement("div");
  el.className = "cheat"; el.hidden = true;
  el.setAttribute("role", "dialog"); el.setAttribute("aria-label", "djay controller layouts");
  el.innerHTML = '<div class="cheat-head"><div class="cheat-tabs" role="tablist">' +
    TABS.map(function (t) { return '<button type="button" role="tab">' + t[0] + "</button>"; }).join("") +
    '</div><button type="button" class="cheat-close">Close</button></div><div class="cheat-body">' +
    TABS.map(function (t) { return "<section>" + t[1]() + "</section>"; }).join("") + "</div>";
  document.body.appendChild(el);

  var tabs = el.querySelectorAll("[role=tab]"), pages = el.querySelectorAll("section"), body = el.querySelector(".cheat-body");
  function show(n) {
    for (var i = 0; i < pages.length; i++) { pages[i].hidden = i !== n; tabs[i].setAttribute("aria-selected", String(i === n)); }
    body.scrollTop = 0;
    try { localStorage.setItem("cheat-tab", String(n)); } catch (e) { /* private mode */ }
  }
  Array.prototype.forEach.call(tabs, function (t, i) { t.addEventListener("click", function () { show(i); }); });
  var saved = 0;
  try { saved = Number(localStorage.getItem("cheat-tab")) || 0; } catch (e) { /* private mode */ }
  show(saved < TABS.length ? saved : 0);

  function toggle(open) { el.hidden = !open; }
  document.getElementById("cheat-open").addEventListener("click", function () { toggle(true); });
  el.querySelector(".cheat-close").addEventListener("click", function () { toggle(false); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") toggle(false); });
  // app.js blocks touch scrolling on the whole page; keep it for the sheet body.
  body.addEventListener("touchmove", function (e) { e.stopPropagation(); }, { passive: true });
})();
