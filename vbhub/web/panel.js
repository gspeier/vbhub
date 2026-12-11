(() => {
  const ROWS = 6, COLS = 22;
  const CHARS = {0: " "};
  "ABCDEFGHIJKLMNOPQRSTUVWXYZ".split("").forEach((c, i) => CHARS[i + 1] = c);
  "1234567890".split("").forEach((c, i) => CHARS[i + 27] = c);
  Object.assign(CHARS, {37:"!",38:"@",39:"#",40:"$",41:"(",42:")",44:"-",46:"+",47:"&",48:"=",49:";",50:":",
    52:"'",53:'"',54:"%",55:",",56:".",59:"/",60:"?",62:"°"});
  const COLORS = {63:"#D7372F",64:"#F28C28",65:"#F7C948",66:"#2E9E57",67:"#1F6FD1",68:"#7B4FC6",69:"#F2F2EE",70:"#141516"};
  let NAMES = {};          // what each source is called: from the hub (each plugin's title)

  const $ = (id) => document.getElementById(id);
  let token = localStorage.getItem("vbhub-token") || "";
  let live = null, draft = null, align = "center", heartBoard = false, prevGrid = null;

  // ---- board rendering ----
  const tilesEl = $("tiles");
  for (let i = 0; i < ROWS * COLS; i++) { const d = document.createElement("div"); d.className = "t"; tilesEl.appendChild(d); }
  function paint(grid) {
    const white = $("board").classList.contains("white");
    const cells = tilesEl.children;
    const text = [];
    for (let r = 0; r < ROWS; r++) {
      let line = "";
      for (let c = 0; c < COLS; c++) {
        const code = grid?.[r]?.[c] ?? 0, el = cells[r * COLS + c];
        const changed = prevGrid && prevGrid[r]?.[c] !== code;
        let bg = "", ch = CHARS[code] ?? "";
        if (code === 62 && heartBoard) ch = "♥";
        if (COLORS[code]) { bg = COLORS[code]; ch = ""; }
        if (code === 71) { bg = white ? "#1C1D1F" : "#F2F2EE"; ch = ""; }
        el.style.background = bg; el.textContent = ch;
        if (changed) { el.classList.remove("flip"); void el.offsetWidth; el.classList.add("flip"); }
        line += ch || (bg ? "■" : " ");
      }
      if (line.trim()) text.push(line.trim());
    }
    prevGrid = grid;
    $("board").setAttribute("aria-label", text.length ? "Board shows: " + text.join(" / ") : "Board is blank");
  }
  function show() {
    const isDraft = !!draft;
    $("boardWrap").classList.toggle("is-draft", isDraft);
    $("board").classList.toggle("draft", isDraft);
    paint(isDraft ? draft : (live || []));
  }

  // ---- api ----
  async function api(path, opts = {}) {
    const headers = {"Content-Type": "application/json"};
    if (token) headers.Authorization = "Bearer " + token;
    const r = await fetch(path, {...opts, headers});
    if (r.status === 403) { location.href = "/post"; throw new Error("poster"); }   // family posters get the simple page
    if (r.status === 401) {
      const detail = (await r.json().catch(() => ({}))).detail || "";
      if (/cloudflare/i.test(detail)) { const e = new Error(detail); e.signin = true; throw e; }   // a Cloudflare sign-in problem: say what it is
      $("signin").style.display = "block"; throw new Error("unauthorized");
    }
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
    return r.json();
  }
  const post = (path, body) => api(path, {method: "POST", body: body ? JSON.stringify(body) : undefined});

  // ---- helpers ----
  const label = (src) => {
    if (!src) return "";
    const [kind, name] = src.split(":");
    if (name && (kind === "plugin" || kind === "event" || kind === "web")) return NAMES[name] || name;
    if (kind === "web") return "a message from this panel";
    if (kind === "family" && name) return "a post from " + name.charAt(0).toUpperCase() + name.slice(1).replace(/-/g, " ");
    if (kind === "cli") return "a message from the command line";
    if (kind === "quiet") return "the quiet-hours screen";
    if (src === "home-assistant") return "a Home Assistant alert";
    return "a message from the API";
  };
  const clock = (ts) => new Date(ts * 1000).toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});
  const mins = (s) => s < 90 ? "a minute" : `${Math.round(s / 60)} minutes`;
  function li(what, meta, button) {
    const el = document.createElement("li");
    el.innerHTML = `<span class="what"></span>`;
    el.querySelector(".what").textContent = what;
    if (button) el.appendChild(button);
    if (meta) { const m = document.createElement("span"); m.className = "meta"; m.textContent = meta; el.appendChild(m); }
    return el;
  }
  function smallBtn(text, onClick) {
    const b = document.createElement("button"); b.className = "btn small"; b.textContent = text;
    b.addEventListener("click", async () => { b.disabled = true; try { await onClick(); } finally { b.disabled = false; refresh(); } });
    return b;
  }


  // After an install changes the pages, reload once to pick up the new version.
  function checkVersion(v) {
    const mine = document.documentElement.dataset.v;
    if (!v || !mine || v === mine) return;
    try { if (sessionStorage.getItem("vbhub-reloaded-for") === v) return; sessionStorage.setItem("vbhub-reloaded-for", v); } catch (e) {}
    location.reload();
  }

  // ---- refresh ----
  async function refresh() {
    let s;
    try { s = await api("/status"); } catch (e) {
      if (e.signin) $("statusLine").textContent = "Sign-in problem: " + e.message;
      else if (e.message !== "unauthorized" && e.message !== "poster") $("statusLine").textContent = "Can't reach the hub. It may be restarting.";
      return;
    }
    $("signin").style.display = "none";
    NAMES = s.titles || NAMES;
    if (s.transition) {             // say what "Usual" means: the hub's VBHUB_TRANSITION setting
      const t = s.transition, cap = w => w.charAt(0).toUpperCase() + w.slice(1);
      $("transitionDefault").textContent = !t.on || t.style === "classic" ? "Usual (Classic)"
        : `Usual (${cap(t.style)}, ${t.speed})`;
    }
    checkVersion(s.asset_version);
    heartBoard = !!s.heart_board;
    const white = s.board_color !== "black";                       // the board's own color, from the hub
    if ($("board").classList.contains("white") !== white) { $("board").classList.toggle("white", white); prevGrid = null; }
    live = s.current?.grid || null;
    show();

    const cur = s.current, now = Date.now() / 1000;
    const sl = $("statusLine"); sl.replaceChildren();
    const add = (text, tag) => { const el = tag ? document.createElement(tag) : document.createTextNode(text); if (tag) el.textContent = text; sl.appendChild(el); return el; };
    if (cur) { add("Showing "); add(label(cur.source), "strong"); } else add("Nothing has been shown yet");
    if (cur && s.held && cur.hold_until) add(`, held for another ${mins(cur.hold_until - now)}`);
    add(".");
    if (s.quiet?.active) add(" Quiet hours are on.");
    else if (s.rotation?.paused) add(" The rotation is paused.");
    if (s.last_error) add(" Last write failed: " + s.last_error, "span").className = "problem";
    $("release").hidden = !s.held;

    const q = $("queue"); q.replaceChildren();
    s.pending.forEach(m => q.appendChild(li(m.summary || "(blank)", `Waiting: from ${label(m.source)}`,
      smallBtn("Remove", () => api(`/queue/${m.id}`, {method: "DELETE"})))));
    (s.rotation?.upcoming || []).forEach(u => {
      const what = u.name === "quiet" ? (s.quiet?.active ? "Quiet hours: the rotation picks up after" : "Quiet hours begin")
        : u.follow_up ? `${NAMES[u.name] || u.name}, continued` : NAMES[u.name] || u.name;
      q.appendChild(li(what, `About ${clock(u.at)}`));
    });
    if (!q.children.length) q.appendChild(li(s.rotation?.paused ? "The rotation is paused" : "Nothing coming up", ""));

    const r = s.rotation;
    $("rotationLine").textContent = r.playlist.length
      ? `Now playing the ${r.block} list: ${[...new Set(r.playlist)].map(n => NAMES[n] || n).join(", ")}.`
      : "Nothing is set to rotate right now.";
    const minutes = (s) => Math.round(s / 60 * 100) / 100;
    if (document.activeElement !== $("dwell")) $("dwell").value = minutes(r.dwell_seconds);
    $("resetDwell").hidden = r.dwell_seconds === r.default_dwell_seconds;
    $("resetDwell").textContent = `Back to default (${minutes(r.default_dwell_seconds)} min)`;
    $("pause").textContent = r.paused ? "Resume the rotation" : "Pause the rotation";
    $("pause").onclick = async () => { await post(r.paused ? "/rotation/resume" : "/rotation/pause"); refresh(); };

    const qs = s.quiet;
    if (!qs?.enabled) $("quietLine").textContent = "Quiet hours are off. Set VBHUB_QUIET_HOURS to turn them on.";
    else {
      const [a, b] = qs.window.split("-");
      const fmt = (t) => new Date(`2000-01-01T${t}`).toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});
      let t = `Quiet from ${fmt(a)} to ${fmt(b)}. `;
      t += qs.active ? "The board is quiet now: only urgent messages, your messages, and allowed alerts show." : "The board is awake.";
      if (qs.override === true) t += " Quiet early tonight.";
      if (qs.override === false) t += " Staying awake until the next scheduled change.";
      $("quietLine").textContent = t;
    }
    $("quietAuto").hidden = qs?.override == null;
  }

  async function slowRefresh() {
    try {
      const [plugins, hist, health] = await Promise.all([api("/plugins"), api("/history?limit=10"), api("/health/detail")]);
      const pl = $("plugins"); pl.replaceChildren();
      plugins.forEach(p => { if (p.title) NAMES[p.name] = p.title; });
      plugins.filter(p => p.rotation || p.events || p.off_because).forEach(p => {
        const el = document.createElement("li");
        const bad = (p.health && !p.health.ok) || !!p.off_because;
        const sw = document.createElement(p.rotation ? "label" : "span"); sw.className = "switch";
        sw.innerHTML = (p.rotation ? `<input type="checkbox">` : "") + `<span class="plugin-name"><span class="dot${bad ? " bad" : ""}"></span></span>`;
        sw.querySelector(".plugin-name").append(NAMES[p.name] || p.name);
        if (p.rotation) {
          const box = sw.querySelector("input"); box.checked = p.enabled;
          box.setAttribute("aria-label", `Include ${NAMES[p.name] || p.name} in the rotation`);
          box.addEventListener("change", async () => { await post(`/plugins/${p.name}/${box.checked ? "enable" : "disable"}`); refresh(); });
        }
        el.appendChild(sw);
        if (p.rotation) el.appendChild(smallBtn("Show now", async () => {
          const res = await post(`/plugins/${p.name}/show`);
          if (!res.shown) alert(res.reason);
        }));
        const meta = document.createElement("span"); meta.className = "meta" + (bad ? " problem" : "");
        meta.textContent = p.off_because ? `Off until its settings are fixed: ${p.off_because}`
          : bad ? `Not working: ${p.health.last_error}` : p.rotation ? "" : "Shows up when something happens, like a finished workout";
        if (meta.textContent) el.appendChild(meta);
        pl.appendChild(el);
      });
      const h = $("history"); h.replaceChildren();
      if (!hist.length) h.appendChild(li("Nothing yet", ""));
      hist.forEach(x => h.appendChild(li(x.summary || "(blank)", `${clock(x.written_at)}: ${label(x.source)}`)));
      const sys = $("system"); sys.replaceChildren();
      const p = document.createElement("p");
      if (health.problems.length) {
        p.className = "problem";
        p.textContent = "Needs attention: " + health.problems.map(n => NAMES[n] || n).join(", ") + ".";
      } else p.textContent = "Everything is working.";
      sys.appendChild(p);
      const n = document.createElement("p"); n.className = "meta";
      n.textContent = health.notifications ? "Phone alerts are on." : "Phone alerts are off. Set VBHUB_NOTIFY_NTFY to get them.";
      sys.appendChild(n);
    } catch (e) { /* refresh() reports connection problems */ }
  }

  // ---- composer ----
  let previewTimer, dropped = "";
  const leftOut = (chars) => `Left out ${chars.join(" ")}: the board doesn't have ${chars.length > 1 ? "those" : "that"}. `;
  BoardText.attach($("text"), (gone) => { dropped = leftOut(gone); $("composeNote").textContent = dropped; $("composeNote").classList.add("warn"); });
  $("text").addEventListener("input", () => {
    const has = $("text").value.trim().length > 0;
    $("send").disabled = $("clearDraft").disabled = !has;
    clearTimeout(previewTimer);
    if (!has) { draft = null; show(); $("composeNote").textContent = ""; return; }
    previewTimer = setTimeout(async () => {
      try {
        const res = await post("/preview", {text: $("text").value, align});
        draft = res.grid; show();
        const note = $("composeNote");
        note.textContent = dropped + (res.warnings.length ? res.warnings.join(". ") + "." : "This is how it will look.");
        note.classList.toggle("warn", !!dropped || res.warnings.length > 0);
        dropped = "";
      } catch (e) {}
    }, 250);
  });
  document.querySelectorAll(".seg button").forEach(b => b.addEventListener("click", () => {
    align = b.dataset.align;
    document.querySelectorAll(".seg button").forEach(x => x.setAttribute("aria-pressed", x === b));
    $("text").dispatchEvent(new Event("input"));
  }));
  $("clearDraft").addEventListener("click", () => { $("text").value = ""; $("text").dispatchEvent(new Event("input")); });
  $("send").addEventListener("click", async () => {
    $("send").disabled = true;
    try {
      const body = {text: $("text").value, align, source: "web",
        priority: $("priority").value, hold_seconds: Number($("hold").value)};
      if ($("transition").value) body.transition = $("transition").value;
      const res = await post("/message", body);
      $("text").value = ""; draft = null;
      $("composeNote").classList.remove("warn");
      $("composeNote").textContent = res.waiting_for_quiet_hours
        ? "Sent. It's quiet hours, so it will show in the morning (choose Urgent to show it now)."
        : res.position ? `Sent. It's number ${res.position} in line.` : "Sent to the board.";
      $("clearDraft").disabled = true;
      refresh();
    } catch (e) { $("composeNote").textContent = "Couldn't send: " + e.message; $("composeNote").classList.add("warn"); $("send").disabled = false; }
  });

  // ---- how often the rotation changes ----
  async function setDwell(minutes) {
    const note = $("dwellNote");
    try {
      const r = await post("/rotation/dwell", {minutes});
      note.classList.remove("warn");
      note.textContent = `Saved. A new screen every ${Math.round(r.dwell_seconds / 60 * 100) / 100} minutes, starting now.`;
      $("dwell").blur(); refresh();
    } catch (e) { note.textContent = "Couldn't change it: " + e.message; note.classList.add("warn"); }
  }
  $("setDwell").addEventListener("click", () => {
    const m = Number($("dwell").value);
    if (!m || m <= 0) { $("dwellNote").textContent = "Enter a number of minutes, like 2.5."; $("dwellNote").classList.add("warn"); return; }
    setDwell(m);
  });
  $("dwell").addEventListener("keydown", (e) => { if (e.key === "Enter") $("setDwell").click(); });
  $("resetDwell").addEventListener("click", () => setDwell(null));

  // ---- other controls ----
  $("skip").addEventListener("click", async () => { await post("/rotation/next"); setTimeout(refresh, 600); });
  $("release").addEventListener("click", async () => { await post("/release"); refresh(); });
  $("quietNow").addEventListener("click", async () => { await post("/quiet", {mode: "quiet"}); refresh(); });
  $("stayAwake").addEventListener("click", async () => { await post("/quiet", {mode: "awake"}); refresh(); });
  $("quietAuto").addEventListener("click", async () => { await post("/quiet", {mode: "auto"}); refresh(); });
  $("saveToken").addEventListener("click", () => {
    token = $("token").value.trim(); localStorage.setItem("vbhub-token", token); refresh(); slowRefresh();
  });

  refresh(); slowRefresh();
  setInterval(refresh, 5000);
  setInterval(slowRefresh, 20000);
})();
