/* IG Command Center — Modular Vanilla JS Controller */

const state = {
  view: "overview",
  days: 30,
  overview: null,
  demoTab: "city",
  eventFilter: "",
  diffTab: "gained",
  diffData: null,
  snapshots: [],
  media: [],
  comments: [],
  sse: null,
  desktopNotifs: false,
  mode: "demo",
};

const VIEW_META = {
  overview: ["Overview", "Account health, follower trends & live alerts"],
  activity: ["Activity & Alerts", "Webhook stream, polling deltas & export logs"],
  followers: ["Followers & Diffs", "Exact username tracking via Meta Accounts Center exports"],
  posts: ["Posts & Insights", "Performance breakdown across feed posts & Reels"],
  comments: ["Comments", "Search, reply, hide, or delete comments"],
  publish: ["Publish Studio", "Official 2-step container publishing flow"],
  settings: ["Settings & Setup", "Meta credentials, webhooks, alert channels & security"],
};

// ---------------- Helpers ----------------
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function fmtNum(n) {
  return Number(n || 0).toLocaleString();
}

function fmtRelTime(iso) {
  if (!iso) return "";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  const diffSec = Math.round((Date.now() - dt.getTime()) / 1000);
  if (diffSec < 60) return "just now";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  return `${Math.floor(diffSec / 86400)}d ago`;
}

function toast(msg, kind = "") {
  const wrap = $("#toast-container");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    credentials: "same-origin",
    headers: opts.body instanceof FormData ? {} : { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  if (res.status === 401) {
    $("#lock-screen").classList.add("open");
    throw new Error("Dashboard locked");
  }
  const text = await res.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { detail: text };
  }
  if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
  return data;
}

// ---------------- Navigation ----------------
function switchView(view) {
  state.view = view;
  $$(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $$(".view-section").forEach((s) => s.classList.toggle("active", s.id === `view-${view}`));
  const [title, sub] = VIEW_META[view] || VIEW_META.overview;
  $("#page-title").textContent = title;
  $("#topbar-sub").textContent = sub;
  $("#sidebar").classList.remove("open");

  if (view === "overview") loadOverview();
  if (view === "activity") loadActivity();
  if (view === "followers") loadSnapshots();
  if (view === "posts") loadMedia();
  if (view === "comments") loadComments();
  if (view === "settings") loadSettings();
  if (view === "publish") syncPublishPreview();
}

// ---------------- Overview ----------------
async function loadOverview() {
  try {
    const data = await api(`/api/overview?days=${state.days}`);
    state.overview = data;
    state.mode = data.mode;
    updateModeChrome(data);

    const a = data.account || {};
    $("#acct-avatar").src = a.profile_picture_url || "/static/demo/avatar.jpg";
    $("#prev-avatar").src = a.profile_picture_url || "/static/demo/avatar.jpg";
    $("#acct-name").textContent = a.name || a.username || "Not synced yet";
    $("#acct-handle").textContent = a.username ? `@${a.username}` : "@—";
    $("#prev-handle").textContent = a.username ? `@${a.username}` : "@account";
    $("#prev-handle-foot").textContent = a.username || "account";
    $("#acct-type").textContent = a.account_type || "CREATOR";
    $("#acct-bio").textContent = a.biography || (data.mode === "live" ? "Click Sync Now to pull your profile from Meta." : "");
    $("#acct-followers").textContent = fmtNum(a.followers_count);
    $("#acct-following").textContent = fmtNum(a.follows_count);
    $("#acct-posts").textContent = fmtNum(a.media_count);

    const k = data.kpis;
    const netEl = $("#kpi-net");
    netEl.textContent = `${k.net_followers >= 0 ? "+" : ""}${fmtNum(k.net_followers)}`;
    netEl.style.color = k.net_followers >= 0 ? "var(--gain)" : "var(--loss)";
    $("#kpi-gained").textContent = `+${fmtNum(k.followers_gained)}`;
    $("#kpi-lost").textContent = `-${fmtNum(k.followers_lost)}`;
    $("#kpi-reach").textContent = fmtNum(k.reach);
    $("#kpi-views").textContent = fmtNum(k.views);
    $("#kpi-eng-rate").textContent = `${k.engagement_rate}%`;
    $("#kpi-engaged").textContent = fmtNum(k.accounts_engaged);
    $("#kpi-unread").textContent = fmtNum(k.unread_events);
    updateUnreadBadge(k.unread_events);

    if (data.latest_diff) {
      $("#kpi-diff-summary").textContent = `Last diff: +${data.latest_diff.gained.length} / -${data.latest_diff.lost.length} · ${data.latest_diff.not_following_back.length} NFB`;
    } else {
      $("#kpi-diff-summary").textContent = "Upload export for exact handles";
    }

    const badge = $("#chart-growth-badge");
    badge.textContent = `${k.net_followers >= 0 ? "+" : ""}${fmtNum(k.net_followers)} (${state.days}d)`;
    badge.className = `tag ${k.net_followers >= 0 ? "gain" : "loss"}`;

    renderFollowerChart(data.insights || []);
    renderDeltaChart(data.insights || []);
    renderEventsList($("#overview-events"), (data.recent_events || []).slice(0, 6));
    renderTopPost(data.top_post);
    renderDemographics();
  } catch (err) {
    if (err.message !== "Dashboard locked") toast(err.message, "error");
  }
}

function updateModeChrome(data) {
  const pill = $("#sidebar-mode-pill");
  const isDisc = data.supervise_mode === "username_discovery" && data.target_username;
  pill.textContent = data.mode === "live" && isDisc ? "DISCOVERY" : data.mode.toUpperCase();
  pill.className = `mode-pill ${data.mode}`;
  $("#demo-banner").style.display = data.mode === "demo" ? "flex" : "none";
  $("#sim-row").style.display = data.mode === "demo" ? "flex" : "none";
  $("#btn-sim-quick").style.display = data.mode === "demo" ? "inline-flex" : "none";
  if (data.mode === "live" && isDisc && state.view === "overview") {
    $("#topbar-sub").textContent = `Supervising @${data.target_username} via Business Discovery (no target login)`;
  }

  const errBanner = $("#error-banner");
  if (data.last_error && data.mode === "live") {
    errBanner.style.display = "flex";
    errBanner.textContent = `Meta API Notice: ${data.last_error}`;
  } else {
    errBanner.style.display = "none";
  }

  if (data.last_poll) {
    $("#last-sync-text").textContent = `Last sync: ${fmtRelTime(data.last_poll.created_at)}`;
  }
}

function updateUnreadBadge(count) {
  const badge = $("#unread-badge");
  if (count > 0) {
    badge.textContent = count > 99 ? "99+" : String(count);
    badge.style.display = "inline-block";
  } else {
    badge.style.display = "none";
  }
}

function renderFollowerChart(rows) {
  const svg = $("#follower-chart");
  const tip = $("#follower-tooltip");
  if (!rows.length) {
    svg.innerHTML = `<text x="50%" y="50%" text-anchor="middle" fill="#8c8880" font-size="13">No daily Insights yet</text>`;
    return;
  }
  const W = 560, H = 210, padL = 48, padR = 14, padT = 14, padB = 26;
  const vals = rows.map((r) => Number(r.followers_count || 0));
  const minV = Math.min(...vals);
  const maxV = Math.max(...vals);
  const span = Math.max(1, maxV - minV);
  const yMin = Math.max(0, Math.floor(minV - span * 0.15));
  const yMax = Math.ceil(maxV + span * 0.15);
  const xStep = rows.length > 1 ? (W - padL - padR) / (rows.length - 1) : 0;
  const px = (i) => padL + i * xStep;
  const py = (v) => padT + (H - padT - padB) * (1 - (v - yMin) / Math.max(1, yMax - yMin));

  const grid = [0, 0.33, 0.66, 1].map((t) => {
    const val = Math.round(yMin + (yMax - yMin) * (1 - t));
    const y = padT + (H - padT - padB) * t;
    return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#ece9e2" stroke-width="1"/>
            <text x="${padL - 8}" y="${y + 4}" text-anchor="end" fill="#8c8880" font-size="10.5" font-family="JetBrains Mono, monospace">${fmtNum(val)}</text>`;
  }).join("");

  const pts = rows.map((r, i) => `${px(i).toFixed(1)},${py(vals[i]).toFixed(1)}`);
  const area = `M ${px(0).toFixed(1)},${H - padB} L ${pts.join(" L ")} L ${px(rows.length - 1).toFixed(1)},${H - padB} Z`;
  const line = `M ${pts.join(" L ")}`;

  const labelIdx = [0, Math.floor((rows.length - 1) / 2), rows.length - 1].filter((v, i, a) => a.indexOf(v) === i);
  const xLabels = labelIdx.map((i) => `<text x="${px(i)}" y="${H - 6}" text-anchor="${i === 0 ? "start" : i === rows.length - 1 ? "end" : "middle"}" fill="#8c8880" font-size="10.5" font-family="JetBrains Mono, monospace">${rows[i].day.slice(5)}</text>`).join("");

  const hitTargets = rows.map((r, i) => {
    const x = px(i);
    const w = Math.max(10, xStep || 20);
    return `<rect x="${x - w / 2}" y="${padT}" width="${w}" height="${H - padT - padB}" fill="transparent" data-idx="${i}"/>`;
  }).join("");

  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.innerHTML = `
    <defs>
      <linearGradient id="fgGrad" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#c8374b" stop-opacity="0.18"/>
        <stop offset="100%" stop-color="#c8374b" stop-opacity="0.0"/>
      </linearGradient>
    </defs>
    ${grid}
    <path d="${area}" fill="url(#fgGrad)"/>
    <path d="${line}" fill="none" stroke="#c8374b" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>
    <circle id="fg-dot" r="4" fill="#c8374b" stroke="#fff" stroke-width="2" style="display:none;"/>
    ${xLabels}
    ${hitTargets}
  `;

  $$("rect[data-idx]", svg).forEach((rect) => {
    rect.addEventListener("mouseenter", () => {
      const i = Number(rect.dataset.idx);
      const r = rows[i];
      const dot = $("#fg-dot", svg);
      dot.setAttribute("cx", px(i));
      dot.setAttribute("cy", py(vals[i]));
      dot.style.display = "block";
      tip.innerHTML = `${r.day}<br/><strong>${fmtNum(vals[i])}</strong> followers<br/>+${r.followers_gained} / -${r.followers_lost}`;
      const wrapW = $("#follower-chart-wrap").clientWidth;
      tip.style.left = `${(px(i) / W) * wrapW}px`;
      tip.style.top = `${(py(vals[i]) / H) * 220}px`;
      tip.classList.add("visible");
    });
  });
  svg.addEventListener("mouseleave", () => {
    const dot = $("#fg-dot", svg);
    if (dot) dot.style.display = "none";
    tip.classList.remove("visible");
  });
}

function renderDeltaChart(rows) {
  const svg = $("#delta-chart");
  const tip = $("#delta-tooltip");
  if (!rows.length) {
    svg.innerHTML = `<text x="50%" y="50%" text-anchor="middle" fill="#8c8880" font-size="13">No daily deltas yet</text>`;
    return;
  }
  const W = 400, H = 210, padL = 32, padR = 8, padT = 14, padB = 26;
  const maxGain = Math.max(10, ...rows.map((r) => Number(r.followers_gained || 0)));
  const maxLoss = Math.max(5, ...rows.map((r) => Number(r.followers_lost || 0)));
  const totalSpan = maxGain + maxLoss;
  const innerH = H - padT - padB;
  const zeroY = padT + (maxGain / totalSpan) * innerH;
  const slotW = (W - padL - padR) / rows.length;
  const barW = Math.max(3, slotW * 0.62);

  const bars = rows.map((r, i) => {
    const cx = padL + i * slotW + slotW / 2;
    const gH = (Number(r.followers_gained || 0) / totalSpan) * innerH;
    const lH = (Number(r.followers_lost || 0) / totalSpan) * innerH;
    return `
      <rect x="${cx - barW / 2}" y="${zeroY - gH}" width="${barW}" height="${Math.max(0, gH)}" rx="2" fill="#147a4b" opacity="0.88"/>
      <rect x="${cx - barW / 2}" y="${zeroY}" width="${barW}" height="${Math.max(0, lH)}" rx="2" fill="#b83227" opacity="0.82"/>
      <rect x="${padL + i * slotW}" y="${padT}" width="${slotW}" height="${innerH}" fill="transparent" data-didx="${i}"/>
    `;
  }).join("");

  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.innerHTML = `
    <line x1="${padL}" y1="${zeroY}" x2="${W - padR}" y2="${zeroY}" stroke="#c9c4ba" stroke-width="1"/>
    <text x="${padL - 6}" y="${zeroY + 4}" text-anchor="end" fill="#8c8880" font-size="10" font-family="JetBrains Mono, monospace">0</text>
    <text x="${padL - 6}" y="${padT + 8}" text-anchor="end" fill="#147a4b" font-size="10" font-family="JetBrains Mono, monospace">+${maxGain}</text>
    <text x="${padL - 6}" y="${H - padB}" text-anchor="end" fill="#b83227" font-size="10" font-family="JetBrains Mono, monospace">-${maxLoss}</text>
    ${bars}
    <text x="${padL}" y="${H - 6}" fill="#8c8880" font-size="10.5" font-family="JetBrains Mono, monospace">${rows[0].day.slice(5)}</text>
    <text x="${W - padR}" y="${H - 6}" text-anchor="end" fill="#8c8880" font-size="10.5" font-family="JetBrains Mono, monospace">${rows[rows.length - 1].day.slice(5)}</text>
  `;

  $$("rect[data-didx]", svg).forEach((rect) => {
    rect.addEventListener("mouseenter", () => {
      const i = Number(rect.dataset.didx);
      const r = rows[i];
      const net = Number(r.followers_gained) - Number(r.followers_lost);
      tip.innerHTML = `${r.day}<br/>Gained: +${r.followers_gained} · Lost: -${r.followers_lost}<br/>Net: <strong>${net >= 0 ? "+" : ""}${net}</strong>`;
      const wrapW = $("#delta-chart-wrap").clientWidth;
      const cx = padL + i * slotW + slotW / 2;
      tip.style.left = `${(cx / W) * wrapW}px`;
      tip.style.top = `${(zeroY / H) * 220}px`;
      tip.classList.add("visible");
    });
  });
  svg.addEventListener("mouseleave", () => tip.classList.remove("visible"));
}

function renderTopPost(post) {
  const container = $("#top-post-body");
  if (!post) {
    container.innerHTML = `<div class="empty-state">No posts synced yet.</div>`;
    return;
  }
  const er = post.reach > 0 ? ((post.total_interactions / post.reach) * 100).toFixed(1) : "—";
  container.innerHTML = `
    <div class="top-post" style="cursor:pointer;" id="open-top-post">
      <img class="top-post-img" src="${esc(post.thumbnail_url || post.media_url)}" alt="Top post" />
      <div style="min-width:0; flex:1;">
        <div style="font-size:12.5px; color:var(--ink-secondary); display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden;">${esc(post.caption || "Untitled post")}</div>
        <div class="top-post-metrics">
          <div class="mini-metric"><strong>${fmtNum(post.like_count)}</strong><span>Likes</span></div>
          <div class="mini-metric"><strong>${fmtNum(post.reach)}</strong><span>Reach</span></div>
          <div class="mini-metric"><strong>${er}%</strong><span>Eng. Rate</span></div>
        </div>
      </div>
    </div>
  `;
  $("#open-top-post").addEventListener("click", () => openMediaModal(post.ig_media_id));
}

function renderDemographics() {
  const wrap = $("#demographics-bars");
  const groups = (state.overview && state.overview.demographics) || {};
  const list = (groups[state.demoTab] || []).slice(0, 6);
  if (!list.length) {
    wrap.innerHTML = `<div class="empty-state" style="padding:18px;">Demographics unlock at 100+ followers in official Meta Insights.</div>`;
    return;
  }
  const maxVal = Math.max(1, ...list.map((x) => Number(x.value || 0)));
  wrap.innerHTML = list.map((item, i) => `
    <div class="bar-row">
      <div class="bar-row-head"><span>${esc(item.label)}</span><span>${fmtNum(item.value)}</span></div>
      <div class="bar-track"><div class="bar-fill ${i === 0 ? "accent" : ""}" style="width:${Math.round((item.value / maxVal) * 100)}%"></div></div>
    </div>
  `).join("");
}

// ---------------- Activity ----------------
function renderEventsList(container, events) {
  if (!events.length) {
    container.innerHTML = `<div class="empty-state">No alerts match this filter yet.</div>`;
    return;
  }
  container.innerHTML = events.map((ev) => `
    <div class="event-item ${ev.is_read ? "" : "unread"}">
      <div class="event-dot ${esc(ev.severity)}"></div>
      <div class="event-body">
        <div class="event-title">${esc(ev.title)}</div>
        <p class="event-desc">${esc(ev.body)}</p>
      </div>
      <div class="event-meta">
        <span>${fmtRelTime(ev.created_at)}</span>
        <span class="tag" style="font-size:10px;">${esc(ev.source)}</span>
      </div>
    </div>
  `).join("");
}

async function loadActivity() {
  try {
    const unreadOnly = state.eventFilter === "unread";
    const et = unreadOnly ? "" : state.eventFilter;
    const data = await api(`/api/events?event_type=${encodeURIComponent(et)}&unread_only=${unreadOnly}&limit=150`);
    renderEventsList($("#activity-list"), data.events || []);
    updateUnreadBadge(data.unread_count || 0);
  } catch (err) {
    if (err.message !== "Dashboard locked") toast(err.message, "error");
  }
}

// ---------------- Followers & Diffs ----------------
async function loadSnapshots() {
  try {
    const data = await api("/api/snapshots");
    state.snapshots = data.snapshots || [];
    state.diffData = data.latest_diff;
    renderSnapshotsTable();
    renderDiffReport(state.diffData);
  } catch (err) {
    if (err.message !== "Dashboard locked") toast(err.message, "error");
  }
}

function renderSnapshotsTable() {
  const tbody = $("#snapshots-tbody");
  const prevSel = $("#compare-prev");
  const currSel = $("#compare-curr");
  if (!state.snapshots.length) {
    tbody.innerHTML = `<tr><td colspan="4" class="empty-state">No snapshots uploaded yet.</td></tr>`;
    prevSel.innerHTML = "";
    currSel.innerHTML = "";
    return;
  }
  tbody.innerHTML = state.snapshots.map((s) => `
    <tr>
      <td><strong>${esc(s.source_label)}</strong></td>
      <td class="mono">${fmtNum(s.follower_count)}</td>
      <td class="mono">${fmtNum(s.following_count)}</td>
      <td class="mono" style="color:var(--ink-tertiary);">${esc(s.created_at.slice(0, 10))}</td>
    </tr>
  `).join("");
  const opts = state.snapshots.map((s) => `<option value="${s.id}">${esc(s.source_label)} (${fmtNum(s.follower_count)})</option>`).join("");
  prevSel.innerHTML = opts;
  currSel.innerHTML = opts;
  if (state.snapshots.length >= 2) {
    currSel.value = String(state.snapshots[0].id);
    prevSel.value = String(state.snapshots[1].id);
  }
}

function renderDiffReport(diff) {
  state.diffData = diff;
  const meta = $("#diff-meta-label");
  const container = $("#diff-handles");
  if (!diff) {
    meta.textContent = "Upload at least one snapshot (two to see gained/lost handles).";
    container.innerHTML = `<div class="empty-state" style="width:100%;">No diff computed yet.</div>`;
    return;
  }
  meta.textContent = `Mutuals: ${fmtNum(diff.mutuals_count)} · Gained: +${diff.gained.length} · Lost: -${diff.lost.length} · Don't follow back: ${diff.not_following_back.length}`;
  $("#cnt-gained").textContent = diff.gained.length;
  $("#cnt-lost").textContent = diff.lost.length;
  $("#cnt-nfb").textContent = diff.not_following_back.length;
  $("#cnt-fans").textContent = diff.fans.length;
  $("#cnt-nf").textContent = diff.new_following.length;
  $("#cnt-ubm").textContent = diff.unfollowed_by_me.length;

  const q = ($("#diff-search").value || "").trim().toLowerCase();
  const list = (diff[state.diffTab] || []).filter((u) => !q || u.toLowerCase().includes(q));
  if (!list.length) {
    container.innerHTML = `<div class="empty-state" style="width:100%; padding:22px;">No usernames in this category.</div>`;
    return;
  }
  const cls = state.diffTab === "gained" ? "gain" : state.diffTab === "lost" ? "loss" : "";
  container.innerHTML = list.map((u) => `<a class="handle-pill ${cls}" href="https://instagram.com/${encodeURIComponent(u)}" target="_blank" rel="noopener">@${esc(u)}</a>`).join("");
}

// ---------------- Posts & Modal ----------------
async function loadMedia() {
  try {
    const data = await api("/api/media?limit=60");
    state.media = data.items || [];
    const grid = $("#media-grid");
    if (!state.media.length) {
      grid.innerHTML = `<div class="card empty-state" style="grid-column:1/-1;">No media synced yet.</div>`;
      return;
    }
    grid.innerHTML = state.media.map((m) => {
      const er = m.reach > 0 ? ((m.total_interactions / m.reach) * 100).toFixed(1) + "%" : "—";
      return `
        <article class="media-card" data-mid="${esc(m.ig_media_id)}">
          <div class="media-thumb-wrap">
            <img class="media-thumb" src="${esc(m.thumbnail_url || m.media_url)}" alt="${esc((m.caption || "Instagram post").slice(0, 60))}" loading="lazy" />
            <span class="media-type-badge">${esc(m.media_product_type === "REELS" ? "REEL" : m.media_type.replace("_ALBUM", ""))}</span>
          </div>
          <div class="media-info">
            <p class="media-caption">${esc(m.caption || "No caption")}</p>
            <div class="media-stats-bar">
              <div class="media-stat"><strong>${fmtNum(m.like_count)}</strong><span>Likes</span></div>
              <div class="media-stat"><strong>${fmtNum(m.comments_count)}</strong><span>Cmts</span></div>
              <div class="media-stat"><strong>${fmtNum(m.saved)}</strong><span>Saves</span></div>
              <div class="media-stat"><strong>${er}</strong><span>Eng</span></div>
            </div>
          </div>
        </article>
      `;
    }).join("");
    $$(".media-card", grid).forEach((card) => {
      card.addEventListener("click", () => openMediaModal(card.dataset.mid));
    });
  } catch (err) {
    if (err.message !== "Dashboard locked") toast(err.message, "error");
  }
}

async function openMediaModal(mediaId) {
  try {
    const data = await api(`/api/media/${encodeURIComponent(mediaId)}`);
    const m = data.item;
    const cmts = data.comments || [];
    const er = m.reach > 0 ? ((m.total_interactions / m.reach) * 100).toFixed(2) + "%" : "—";
    $("#modal-title").textContent = `${m.media_product_type === "REELS" ? "Reel" : "Post"} Insights`;
    $("#modal-body").innerHTML = `
      <div class="grid-equal-2" style="align-items:start;">
        <img src="${esc(m.thumbnail_url || m.media_url)}" alt="Post preview" style="width:100%; border-radius:var(--radius-md); border:1px solid var(--border);" />
        <div>
          <p style="margin:0 0 14px; font-size:13.5px;">${esc(m.caption || "No caption")}</p>
          <div class="kpi-grid" style="grid-template-columns:repeat(2,1fr); gap:10px;">
            <div class="kpi-card" style="padding:12px;"><div class="kpi-label">Likes</div><div class="kpi-value" style="font-size:20px;">${fmtNum(m.like_count)}</div></div>
            <div class="kpi-card" style="padding:12px;"><div class="kpi-label">Comments</div><div class="kpi-value" style="font-size:20px;">${fmtNum(m.comments_count)}</div></div>
            <div class="kpi-card" style="padding:12px;"><div class="kpi-label">Reach</div><div class="kpi-value" style="font-size:20px;">${fmtNum(m.reach)}</div></div>
            <div class="kpi-card" style="padding:12px;"><div class="kpi-label">Views</div><div class="kpi-value" style="font-size:20px;">${fmtNum(m.views)}</div></div>
            <div class="kpi-card" style="padding:12px;"><div class="kpi-label">Saves / Shares</div><div class="kpi-value" style="font-size:18px;">${fmtNum(m.saved)} / ${fmtNum(m.shares)}</div></div>
            <div class="kpi-card" style="padding:12px;"><div class="kpi-label">Eng. Rate</div><div class="kpi-value" style="font-size:20px;">${er}</div></div>
          </div>
          ${m.permalink ? `<a href="${esc(m.permalink)}" target="_blank" rel="noopener" class="btn btn-sm">Open on Instagram ↗</a>` : ""}
        </div>
      </div>
      <h3 style="margin:18px 0 8px; font-size:14px;">Comments (${cmts.length})</h3>
      <div id="modal-comments">${renderCommentRowsHTML(cmts, false)}</div>
    `;
    bindCommentActions($("#modal-comments"), () => openMediaModal(mediaId));
    $("#media-modal").classList.add("open");
  } catch (err) {
    toast(err.message, "error");
  }
}

// ---------------- Comments ----------------
async function loadComments() {
  try {
    const q = ($("#comment-search").value || "").trim();
    const data = await api(`/api/comments?search=${encodeURIComponent(q)}&limit=150`);
    state.comments = data.comments || [];
    const el = $("#comments-list");
    el.innerHTML = renderCommentRowsHTML(state.comments, true);
    bindCommentActions(el, loadComments);
  } catch (err) {
    if (err.message !== "Dashboard locked") toast(err.message, "error");
  }
}

function renderCommentRowsHTML(list, showThumb) {
  if (!list.length) return `<div class="empty-state">No comments found.</div>`;
  return list.map((c) => `
    <div class="comment-item" data-cid="${esc(c.ig_comment_id)}">
      ${showThumb && (c.media_thumb || c.media_url) ? `<img class="comment-thumb" src="${esc(c.media_thumb || c.media_url)}" alt="Post" />` : ""}
      <div class="comment-content">
        <div class="comment-head">
          <span class="comment-user">@${esc(c.username)}</span>
          <span style="font-size:11.5px; color:var(--ink-tertiary); font-family:var(--font-mono);">${fmtRelTime(c.timestamp)}</span>
          ${c.is_hidden ? `<span class="tag warn">HIDDEN</span>` : ""}
          ${c.is_replied ? `<span class="tag gain">REPLIED</span>` : ""}
        </div>
        <p class="comment-text">${esc(c.text)}</p>
        ${c.reply_text ? `<div class="comment-reply-box"><strong>Your reply:</strong> ${esc(c.reply_text)}</div>` : ""}
        <div class="comment-actions">
          <input class="input reply-input" placeholder="Write a reply…" style="max-width:260px; padding:5px 9px; font-size:12.5px;" />
          <button class="btn btn-sm btn-primary btn-reply">Reply</button>
          <button class="btn btn-sm btn-hide" data-hidden="${c.is_hidden ? "1" : "0"}">${c.is_hidden ? "Unhide" : "Hide"}</button>
          <button class="btn btn-sm btn-danger btn-del">Delete</button>
        </div>
      </div>
    </div>
  `).join("");
}

function bindCommentActions(root, refreshFn) {
  $$(".comment-item", root).forEach((row) => {
    const cid = row.dataset.cid;
    const replyBtn = $(".btn-reply", row);
    const hideBtn = $(".btn-hide", row);
    const delBtn = $(".btn-del", row);
    replyBtn.addEventListener("click", async () => {
      const msg = $(".reply-input", row).value.trim();
      if (!msg) return;
      try {
        await api(`/api/comments/${encodeURIComponent(cid)}/reply`, {
          method: "POST",
          body: JSON.stringify({ message: msg }),
        });
        toast("Reply sent", "success");
        refreshFn();
      } catch (err) {
        toast(err.message, "error");
      }
    });
    hideBtn.addEventListener("click", async () => {
      const nextHide = hideBtn.dataset.hidden !== "1";
      try {
        await api(`/api/comments/${encodeURIComponent(cid)}/hide`, {
          method: "POST",
          body: JSON.stringify({ hide: nextHide }),
        });
        toast(nextHide ? "Comment hidden" : "Comment unhidden", "success");
        refreshFn();
      } catch (err) {
        toast(err.message, "error");
      }
    });
    delBtn.addEventListener("click", async () => {
      if (!confirm("Delete this comment?")) return;
      try {
        await api(`/api/comments/${encodeURIComponent(cid)}`, { method: "DELETE" });
        toast("Comment deleted", "success");
        refreshFn();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  });
}

// ---------------- Publish Preview ----------------
function syncPublishPreview() {
  const type = $("#pub-type").value;
  $("#pub-image-group").style.display = type === "IMAGE" ? "block" : "none";
  $("#pub-video-group").style.display = type === "REELS" ? "block" : "none";
  const cap = $("#pub-caption").value;
  $("#pub-char-count").textContent = cap.length;
  $("#prev-caption").textContent = cap ? ` ${cap}` : " Your caption will appear here.";
  const imgUrl = $("#pub-image-url").value.trim();
  const prevMedia = $("#prev-media");
  if (type === "IMAGE" && imgUrl) {
    prevMedia.innerHTML = `<img src="${esc(imgUrl)}" alt="Preview" onerror="this.parentElement.textContent='Could not load image URL'" />`;
  } else if (type === "REELS") {
    prevMedia.textContent = $("#pub-video-url").value.trim() ? "Reel video URL attached" : "Enter a Reel video URL to preview";
  } else {
    prevMedia.textContent = "Enter a media URL to preview";
  }
}

// ---------------- Settings ----------------
async function loadSettings() {
  try {
    const data = await api("/api/settings");
    const s = data.settings || {};
    $$("#settings-form [name]").forEach((el) => {
      if (s[el.name] !== undefined) el.value = s[el.name];
    });
    $$("#alert-toggles input[data-pref]").forEach((chk) => {
      chk.checked = (s[chk.dataset.pref] || "true").toLowerCase() === "true";
    });
    $("#rate-limit-tag").textContent = `Rate: ${data.rate_limit_pct || 0}%`;
    const logs = data.notification_logs || [];
    $("#notif-logs-tbody").innerHTML = logs.length
      ? logs.map((l) => `
          <tr>
            <td class="mono">${esc(l.channel)}</td>
            <td><span class="tag ${l.status === "sent" ? "gain" : "loss"}">${esc(l.status)}</span></td>
            <td style="font-size:12px; color:var(--ink-secondary);">${esc(l.detail)}</td>
          </tr>`).join("")
      : `<tr><td colspan="3" class="empty-state" style="padding:18px;">No external alerts sent yet.</td></tr>`;
  } catch (err) {
    if (err.message !== "Dashboard locked") toast(err.message, "error");
  }
}

// ---------------- SSE Live Stream ----------------
function connectSSE() {
  if (state.sse) state.sse.close();
  const es = new EventSource("/api/events/stream");
  state.sse = es;
  es.addEventListener("connected", () => {
    $("#sse-dot").classList.add("connected");
    $("#sse-label").textContent = "Live";
  });
  es.addEventListener("event", (e) => {
    try {
      const ev = JSON.parse(e.data);
      toast(ev.title, ev.severity === "success" ? "success" : ev.severity === "warning" ? "error" : "");
      if (state.desktopNotifs && "Notification" in window && Notification.permission === "granted") {
        new Notification(ev.title, { body: ev.body || "" });
      }
      if (state.view === "overview") loadOverview();
      if (state.view === "activity") loadActivity();
      const curBadge = Number($("#unread-badge").textContent.replace("+", "")) || 0;
      updateUnreadBadge(curBadge + 1);
    } catch { /* ignore malformed SSE */ }
  });
  es.onerror = () => {
    $("#sse-dot").classList.remove("connected");
    $("#sse-label").textContent = "Reconnecting";
  };
}

// ---------------- Boot & Listeners ----------------
async function init() {
  $$(".nav-btn").forEach((btn) => btn.addEventListener("click", () => switchView(btn.dataset.view)));
  $$("[data-goto]").forEach((btn) => btn.addEventListener("click", () => switchView(btn.dataset.goto)));
  $("#menu-toggle").addEventListener("click", () => $("#sidebar").classList.toggle("open"));
  $("#banner-connect-btn").addEventListener("click", () => switchView("settings"));

  $("#range-select").addEventListener("change", (e) => {
    state.days = Number(e.target.value);
    loadOverview();
  });

  $("#btn-sync").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const res = await api("/api/sync", { method: "POST" });
      toast(res.detail || `Synced @${res.username} (${res.new_events || 0} new alerts)`, "success");
      loadOverview();
    } catch (err) {
      toast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  $$("[data-demo-tab]").forEach((chip) => {
    chip.addEventListener("click", () => {
      $$("[data-demo-tab]").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      state.demoTab = chip.dataset.demoTab;
      renderDemographics();
    });
  });

  $$("#event-filters .chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      $$("#event-filters .chip").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      state.eventFilter = chip.dataset.etype;
      loadActivity();
    });
  });

  $("#btn-mark-all-read").addEventListener("click", async () => {
    await api("/api/events/read", { method: "POST", body: JSON.stringify({}) });
    toast("All alerts marked as read", "success");
    loadActivity();
    if (state.overview) loadOverview();
  });

  $("#btn-sim-quick").addEventListener("click", async () => {
    const types = ["comment", "follower_gain", "like_change", "mention", "message"];
    const pick = types[Math.floor(Math.random() * types.length)];
    await api("/api/events/simulate", { method: "POST", body: JSON.stringify({ event_type: pick }) });
  });

  $$("[data-sim]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api("/api/events/simulate", { method: "POST", body: JSON.stringify({ event_type: btn.dataset.sim }) });
      } catch (err) {
        toast(err.message, "error");
      }
    });
  });

  // Snapshot upload + drag-and-drop
  const dz = $("#zip-dropzone");
  ["dragenter", "dragover"].forEach((evt) => dz.addEventListener(evt, (e) => { e.preventDefault(); dz.classList.add("dragover"); }));
  ["dragleave", "drop"].forEach((evt) => dz.addEventListener(evt, (e) => { e.preventDefault(); dz.classList.remove("dragover"); }));
  dz.addEventListener("drop", (e) => {
    if (e.dataTransfer.files && e.dataTransfer.files.length) {
      $("#snap-zip").files = e.dataTransfer.files;
      toast(`Selected ${e.dataTransfer.files[0].name}`);
    }
  });

  $("#snapshot-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("#btn-upload-snap");
    btn.disabled = true;
    try {
      const fd = new FormData(e.currentTarget);
      const res = await api("/api/snapshots/upload", { method: "POST", body: fd });
      toast(`Saved snapshot (+${res.diff.gained.length} / -${res.diff.lost.length})`, "success");
      await loadSnapshots();
      renderDiffReport(res.diff);
    } catch (err) {
      toast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  $("#btn-compare-snaps").addEventListener("click", async () => {
    const prevId = Number($("#compare-prev").value);
    const currId = Number($("#compare-curr").value);
    if (!prevId || !currId) return;
    try {
      const res = await api("/api/snapshots/compare", {
        method: "POST",
        body: JSON.stringify({ prev_snapshot_id: prevId, curr_snapshot_id: currId }),
      });
      renderDiffReport(res.diff);
      toast("Snapshots compared", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $$("#diff-tabs .tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$("#diff-tabs .tab-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.diffTab = btn.dataset.diff;
      renderDiffReport(state.diffData);
    });
  });
  $("#diff-search").addEventListener("input", () => renderDiffReport(state.diffData));
  $("#btn-copy-diff").addEventListener("click", async () => {
    const list = (state.diffData && state.diffData[state.diffTab]) || [];
    if (!list.length) return;
    await navigator.clipboard.writeText(list.map((u) => `@${u}`).join("\n"));
    toast(`Copied ${list.length} handles`, "success");
  });

  // Comments search debounce
  let cTimer = null;
  $("#comment-search").addEventListener("input", () => {
    clearTimeout(cTimer);
    cTimer = setTimeout(loadComments, 220);
  });

  // Publish
  ["change", "input"].forEach((ev) => {
    $("#pub-type").addEventListener(ev, syncPublishPreview);
    $("#pub-image-url").addEventListener(ev, syncPublishPreview);
    $("#pub-video-url").addEventListener(ev, syncPublishPreview);
    $("#pub-caption").addEventListener(ev, syncPublishPreview);
  });
  $("#publish-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await api("/api/publish", {
        method: "POST",
        body: JSON.stringify({
          media_type: $("#pub-type").value,
          image_url: $("#pub-image-url").value.trim(),
          video_url: $("#pub-video-url").value.trim(),
          caption: $("#pub-caption").value.trim(),
        }),
      });
      toast(res.detail || "Published to Instagram!", "success");
      $("#pub-caption").value = "";
      syncPublishPreview();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  // Settings
  $("#settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const updates = {};
    $$("#settings-form [name]").forEach((el) => { updates[el.name] = el.value; });
    $$("#alert-toggles input[data-pref]").forEach((chk) => { updates[chk.dataset.pref] = chk.checked ? "true" : "false"; });
    try {
      await api("/api/settings", { method: "PUT", body: JSON.stringify({ updates }) });
      toast("Settings saved", "success");
      loadSettings();
      loadOverview();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $$("[data-test-ch]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const res = await api("/api/settings/test-notification", {
          method: "POST",
          body: JSON.stringify({ channel: btn.dataset.testCh }),
        });
        toast(`${res.channel}: ${res.detail}`, res.ok ? "success" : "error");
        loadSettings();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  });

  $("#btn-desktop-notif").addEventListener("click", async () => {
    if (!("Notification" in window)) return toast("Browser notifications not supported.", "error");
    const perm = await Notification.requestPermission();
    state.desktopNotifs = perm === "granted";
    toast(perm === "granted" ? "Browser alerts enabled" : "Browser alerts blocked", perm === "granted" ? "success" : "error");
  });

  // Modal close
  $("#modal-close").addEventListener("click", () => $("#media-modal").classList.remove("open"));
  $("#media-modal").addEventListener("click", (e) => {
    if (e.target === $("#media-modal")) $("#media-modal").classList.remove("open");
  });

  // Auth lock
  $("#lock-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/auth/login", { method: "POST", body: JSON.stringify({ pin: $("#lock-pin-input").value }) });
      $("#lock-screen").classList.remove("open");
      $("#lock-error").textContent = "";
      connectSSE();
      loadOverview();
    } catch (err) {
      $("#lock-error").textContent = err.message;
    }
  });

  const auth = await api("/api/auth/status").catch(() => ({ locked: false }));
  if (auth.locked) {
    $("#lock-screen").classList.add("open");
    return;
  }
  await loadOverview();
  connectSSE();
}

document.addEventListener("DOMContentLoaded", init);
