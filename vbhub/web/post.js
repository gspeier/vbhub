(() => {
  const $ = (id) => document.getElementById(id);
  const board = Board($("board"));
  let me = null, draft = null, align = "center", timer;

  async function api(path, opts = {}) {
    const headers = {"Content-Type": "application/json"};
    const token = localStorage.getItem("vbhub-token");   // only used on the home network
    if (token) headers.Authorization = "Bearer " + token;
    const r = await fetch(path, {...opts, headers, credentials: "same-origin"});
    const body = await r.json().catch(() => ({}));
    if (!r.ok) { const e = new Error(body.detail || r.statusText); e.status = r.status; throw e; }
    return body;
  }
  const show = () => {
    $("tag").hidden = !draft; $("board").classList.toggle("draft", !!draft);
    const white = me?.board_color !== "black";
    $("board").classList.toggle("white", white);
    board.paint(draft || me?.board || [], {white, heart: !!me?.heart_board});
  };
  const ago = (ts) => {
    const m = Math.round((Date.now() / 1000 - ts) / 60);
    return m < 1 ? "just now" : m < 60 ? `${m} min ago` : new Date(ts * 1000).toLocaleString([], {weekday: "short", hour: "numeric", minute: "2-digit"});
  };
  const stateText = (p) => p.state === "showing" ? "On the board now"
    : p.state === "waiting" ? (p.quiet ? "Waiting: quiet hours, it'll show in the morning" : p.position ? `Up next (number ${p.position} in line)` : "Up next")
    : `Shown ${ago(p.at)}`;


  // After an install changes the pages, reload once to pick up the new version.
  function checkVersion(v) {
    const mine = document.documentElement.dataset.v;
    if (!v || !mine || v === mine) return;
    try { if (sessionStorage.getItem("vbhub-reloaded-for") === v) return; sessionStorage.setItem("vbhub-reloaded-for", v); } catch (e) {}
    location.reload();
  }

  async function load() {
    try { me = await api("/family/me"); }
    catch (e) {
      $("app").style.display = "none"; $("denied").style.display = "block";
      $("hello").textContent = "";
      $("denied").textContent = e.status === 403 ? e.message + ". Ask a parent to add you."
        : e.status === 401 && /cloudflare/i.test(e.message) ? "Sign-in problem: " + e.message
        : e.status === 401 ? "Sign in to post. If you're at home, open this through the family link instead."
        : "Can't reach the board right now. Try again in a minute.";
      return;
    }
    checkVersion(me.asset_version);
    $("hello").textContent = `Hi ${me.name[0] + me.name.slice(1).toLowerCase()}. Your posts are signed with your name.`;
    const L = me.limits;
    $("rules").textContent = `Posts stay up about ${Math.round(L.hold_seconds / 60)} minutes. You can send ${L.max_per_hour} an hour, ` +
      `a couple of minutes apart. ${me.quiet ? "It's quiet hours right now, so new posts wait for the morning." : "During quiet hours, posts wait for the morning."}`;
    const ul = $("posts"); ul.replaceChildren();
    if (!me.posts.length) { const li = document.createElement("li"); li.innerHTML = `<span class="state">Nothing yet. Your first post will show up here.</span>`; ul.appendChild(li); }
    me.posts.forEach(p => {
      const li = document.createElement("li");
      const what = document.createElement("span"); what.className = "what"; what.textContent = p.summary;
      const st = document.createElement("span"); st.className = "state" + (p.state === "showing" ? " live" : ""); st.textContent = stateText(p);
      li.append(what);
      if (p.state === "waiting") {
        const b = document.createElement("button"); b.className = "undo"; b.textContent = "Take it back";
        b.onclick = async () => { await api(`/family/post/${p.id}`, {method: "DELETE"}); load(); };
        li.append(b);
      }
      li.append(st); ul.appendChild(li);
    });
    show();
  }

  let dropped = "";
  BoardText.attach($("text"), (gone) => {
    dropped = `Left out ${gone.join(" ")}: the board doesn't have ${gone.length > 1 ? "those" : "that"}. `;
    $("note").className = "note warn"; $("note").textContent = dropped;
  });
  $("text").addEventListener("input", () => {
    const text = $("text").value;
    $("send").disabled = !text.trim();
    clearTimeout(timer);
    if (!text.trim()) { draft = null; show(); return; }
    timer = setTimeout(async () => {
      try {
        const r = await api("/family/preview", {method: "POST", body: JSON.stringify({text, align})});
        draft = r.grid; show();
        $("note").className = dropped ? "note warn" : "note";
        $("note").textContent = dropped + "This is how it'll look, with your name at the bottom.";
        dropped = "";
      } catch (e) { $("note").className = "note warn"; $("note").textContent = e.message; }
    }, 250);
  });
  document.querySelectorAll(".seg button").forEach(b => b.addEventListener("click", () => {
    align = b.dataset.align;
    document.querySelectorAll(".seg button").forEach(x => x.setAttribute("aria-pressed", x === b));
    $("text").dispatchEvent(new Event("input"));
  }));
  $("send").addEventListener("click", async () => {
    $("send").disabled = true;
    try {
      const r = await api("/family/post", {method: "POST", body: JSON.stringify({text: $("text").value, align})});
      $("text").value = ""; draft = null;
      $("note").className = "note ok";
      $("note").textContent = r.state === "showing" ? "It's on the board." : r.quiet ? "Sent. It's quiet hours, so it'll show in the morning." : "Sent. It'll be on the board shortly.";
      load();
    } catch (e) { $("note").className = "note warn"; $("note").textContent = e.message; $("send").disabled = false; }
  });

  load(); setInterval(load, 15000);
})();
