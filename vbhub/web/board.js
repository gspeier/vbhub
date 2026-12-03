// Shared split-flap board renderer. Usage: const b = Board(el); b.paint(grid, {heart, white});
window.Board = function (el) {
  const ROWS = 6, COLS = 22;
  const CHARS = {0: " "};
  "ABCDEFGHIJKLMNOPQRSTUVWXYZ".split("").forEach((c, i) => CHARS[i + 1] = c);
  "1234567890".split("").forEach((c, i) => CHARS[i + 27] = c);
  Object.assign(CHARS, {37:"!",38:"@",39:"#",40:"$",41:"(",42:")",44:"-",46:"+",47:"&",48:"=",49:";",50:":",
    52:"'",53:'"',54:"%",55:",",56:".",59:"/",60:"?",62:"°"});
  const COLORS = {63:"#D7372F",64:"#F28C28",65:"#F7C948",66:"#2E9E57",67:"#1F6FD1",68:"#7B4FC6",69:"#F2F2EE",70:"#141516"};
  const tiles = el.querySelector(".tiles");
  for (let i = 0; i < ROWS * COLS; i++) { const d = document.createElement("div"); d.className = "t"; tiles.appendChild(d); }
  let prev = null;
  return {
    paint(grid, opts = {}) {
      const cells = tiles.children, text = [];
      for (let r = 0; r < ROWS; r++) {
        let line = "";
        for (let c = 0; c < COLS; c++) {
          const code = grid?.[r]?.[c] ?? 0, cell = cells[r * COLS + c];
          let bg = "", ch = CHARS[code] ?? "";
          if (code === 62 && opts.heart) ch = "♥";
          if (COLORS[code]) { bg = COLORS[code]; ch = ""; }
          if (code === 71) { bg = opts.white ? "#1C1D1F" : "#F2F2EE"; ch = ""; }
          cell.style.background = bg; cell.textContent = ch;
          if (prev && prev[r]?.[c] !== code) { cell.classList.remove("flip"); void cell.offsetWidth; cell.classList.add("flip"); }
          line += ch || (bg ? "■" : " ");
        }
        if (line.trim()) text.push(line.trim());
      }
      prev = grid;
      el.setAttribute("aria-label", text.length ? "Board shows: " + text.join(" / ") : "Board is blank");
    },
    reset() { prev = null; },
  };
};

// Keeps message boxes to what the board can show. Shared by the control panel and the posting page.
//   BoardText.attach(textarea, onRemoved)  filters as you type (and on paste), keeping the cursor in place
//   BoardText.clean(text)                  -> {text, removed: [characters dropped]}
// Lowercase is fine (the board shows capitals). Curly quotes, dashes and accents become plain
// ones (e becomes E). Braces stay so {red} and friends work. Everything else (emoji, symbols) goes.
window.BoardText = (() => {
  const OK = /[A-Za-z0-9 \n!@#$()\-+&=;:'"%,./?°{}]/;
  const SWAP = {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
    "…": "...", "\t": " ", "\r": "", [String.fromCharCode(160)]: " "};   // last one: a non-breaking space

  function cleanChar(ch) {
    if (OK.test(ch)) return ch;
    if (ch in SWAP) return SWAP[ch];
    const plain = ch.normalize("NFD").replace(/\p{M}/gu, "");     // e with an accent -> e
    return [...plain].every(c => OK.test(c)) && plain ? plain : null;
  }

  function clean(text) {
    let out = "";
    const removed = [];
    for (const ch of text) {                                      // for..of keeps emoji whole
      const c = cleanChar(ch);
      if (c === null) { if (!removed.includes(ch)) removed.push(ch); } else out += c;
    }
    return {text: out, removed};
  }

  function attach(box, onRemoved) {
    box.setAttribute("autocapitalize", "characters");              // phones offer capitals, like the board
    box.addEventListener("input", (e) => {
      const before = box.value, r = clean(before);
      if (r.text === before) return;
      const caret = clean(before.slice(0, box.selectionStart)).text.length;
      box.value = r.text;
      box.setSelectionRange(caret, caret);
      if (r.removed.length && onRemoved) onRemoved(r.removed);
    }, true);                                                      // capture: runs before the page's preview handler
  }
  return {clean, attach};
})();
