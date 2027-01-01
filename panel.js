// =====================================================================
// AVL 터치 패널 v2
// - 상단 상태바 (서버 연결 / 장비 상태 / 현재 씬 / 시계)
// - 실행 피드백 (실행 중 → 완료 / 실패), 현재 씬 강조
// - 오작동 방지: 손을 뗄 때 실행, 위험 버튼은 길게 누르기
// - 6칸 전부 매크로용, 페이지는 스와이프 + 하단 점
// =====================================================================

const SLOTS_PER_PAGE = 6;
const HOLD_MS = 900;           // 위험 버튼 길게 누르기 시간
const MOVE_CANCEL_PX = 14;     // 이만큼 움직이면 탭이 아니라 스와이프로 판단
const SWIPE_PX = 70;
const REPLY_TIMEOUT_MS = 5000; // 서버 응답(macro_state)이 없으면 실패 표시

let deckPages = [[
    { title: "All On", icon: "⚡", macro_idx: 0 },
    { title: "Speech", icon: "🎙️", macro_idx: 1 },
    { title: "Band", icon: "🎸", macro_idx: 2 },
    { title: "Prayer", icon: "🕯️", macro_idx: 3 },
    { title: "Video", icon: "🎬", macro_idx: 4 }
]];
let macros = [];
let currentPage = 0;
let ws = null;
let online = false;
let activeMacroIdx = null;
const runningTimers = {};   // macro_idx -> timeout id

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const isEmoji = (s) => /\p{Extended_Pictographic}/u.test(s || "") && [...(s || "")].length <= 4;

// ---------------------------------------------------------------------
// 렌더링
// ---------------------------------------------------------------------
function pageCount() {
    return Math.max(1, deckPages.length);
}

function renderDeck(direction = 0) {
    const grid = $("deck-grid");
    currentPage = Math.min(Math.max(0, currentPage), pageCount() - 1);

    const draw = () => {
        grid.innerHTML = "";
        const items = deckPages[currentPage] || [];
        for (let slot = 0; slot < SLOTS_PER_PAGE; slot++) {
            grid.appendChild(buildKey(items[slot]));
        }
        renderFooter();
    };

    if (direction === 0) { draw(); return; }
    grid.classList.add(direction > 0 ? "slide-left" : "slide-right");
    setTimeout(() => {
        draw();
        grid.classList.remove("slide-left", "slide-right");
    }, 140);
}

function buildKey(item) {
    const key = document.createElement("div");
    key.className = "key";

    if (!item || item.macro_idx === undefined || item.macro_idx < 0) {
        key.classList.add("empty");
        key.innerHTML = item && item.title ? `<div class="key-title" style="font-size:16px">${esc(item.title)}</div>` : "";
        return key;
    }

    const macro = macros[item.macro_idx] || {};
    const danger = item.confirm !== undefined ? !!item.confirm : macro.power === 0;
    const icon = item.icon || "";

    key.dataset.macroIdx = item.macro_idx;
    if (danger) key.classList.add("danger");
    if (item.macro_idx === activeMacroIdx) key.classList.add("active");
    if (runningTimers[item.macro_idx]) key.classList.add("running");

    key.innerHTML = `
        <span class="badge now">● LIVE</span>
        <span class="badge hold">HOLD</span>
        <span class="spinner"></span>
        ${icon ? (isEmoji(icon) ? `<div class="key-icon">${esc(icon)}</div>` : `<div class="key-tag">${esc(icon)}</div>`) : ""}
        <div class="key-title">${esc(item.title || macro.name || "Untitled")}</div>
        ${macro.desc ? `<div class="key-desc">${esc(macro.desc)}</div>` : ""}
        <div class="hold-bar"></div>
    `;
    if (danger) key.style.setProperty("--hold-ms", `${HOLD_MS}ms`);
    return key;
}

function renderFooter() {
    const f = $("footer");
    const total = pageCount();
    if (total <= 1) { f.innerHTML = ""; return; }

    let html = `<div class="page-arrow ${currentPage === 0 ? "disabled" : ""}" data-nav="-1">◀</div>`;
    for (let i = 0; i < total; i++) {
        html += `<div class="page-dot ${i === currentPage ? "on" : ""}" data-page="${i}"><i></i></div>`;
    }
    html += `<div class="page-arrow ${currentPage === total - 1 ? "disabled" : ""}" data-nav="1">▶</div>`;
    f.innerHTML = html;
}

function goPage(p) {
    const target = Math.min(Math.max(0, p), pageCount() - 1);
    if (target === currentPage) return;
    const dir = target > currentPage ? 1 : -1;
    currentPage = target;
    renderDeck(dir);
}

function refreshKeyStates() {
    document.querySelectorAll(".key[data-macro-idx]").forEach(k => {
        const idx = Number(k.dataset.macroIdx);
        k.classList.toggle("active", idx === activeMacroIdx);
        k.classList.toggle("running", !!runningTimers[idx]);
    });
}

function keysFor(idx) {
    return document.querySelectorAll(`.key[data-macro-idx="${idx}"]`);
}

function flash(idx, cls) {
    keysFor(idx).forEach(k => {
        k.classList.remove("flash-ok", "flash-err");
        void k.offsetWidth;
        k.classList.add(cls);
        setTimeout(() => k.classList.remove(cls), 900);
    });
}

let toastTimer = null;
function toast(msg, kind = "") {
    const t = $("toast");
    t.textContent = msg;
    t.className = `show ${kind}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.className = kind; }, kind === "err" ? 4000 : 2000);
}

// ---------------------------------------------------------------------
// 상태바
// ---------------------------------------------------------------------
const CHIP_ORDER = [
    ["console", "Audio"],
    ["switcher", "Video"],
    ["ptz", "Camera"],
    ["light", "Light"],
    ["power", "Power"]
];

function renderStatus(st) {
    const devices = st.devices || {};
    $("chips").innerHTML = CHIP_ORDER.map(([key, label]) => {
        const d = devices[key];
        if (!d) return "";
        const cls = d.ok === true ? "ok" : d.ok === false ? "bad" : "";
        let extra = "";
        if (key === "switcher" && d.pgm) extra = ` <b>PGM ${esc(d.pgm)}</b>`;
        if (key === "console" && d.label) extra = ` <b>${esc(d.label)}</b>`;
        return `<div class="chip ${cls}"><span class="dot"></span>${label}${extra}</div>`;
    }).join("");

    if (st.active_macro_idx !== undefined && st.active_macro_idx !== activeMacroIdx) {
        activeMacroIdx = st.active_macro_idx;
        refreshKeyStates();
    }
    $("now-scene").innerHTML = `Now <b>${esc(st.active_macro_name || "-")}</b>`;
}

function setOnline(v) {
    online = v;
    document.body.classList.toggle("offline", !v);
    $("link-text").textContent = v ? "Online" : "Hub offline · reconnecting";
    if (!v) $("chips").innerHTML = "";
}

function tickClock() {
    const d = new Date();
    $("clock").textContent = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

// ---------------------------------------------------------------------
// 입력 처리 (탭 / 길게 누르기 / 스와이프)
// ---------------------------------------------------------------------
let gesture = null;

function onPointerDown(e) {
    const key = e.target.closest(".key[data-macro-idx]");
    gesture = { x: e.clientX, y: e.clientY, key, moved: false, holdTimer: null, fired: false };
    if (!key) return;

    key.classList.add("pressed");
    if (key.classList.contains("danger")) {
        key.classList.add("holding");
        gesture.holdTimer = setTimeout(() => {
            gesture.fired = true;
            key.classList.remove("holding", "pressed");
            fireKey(key);
        }, HOLD_MS);
    }
}

function onPointerMove(e) {
    if (!gesture || gesture.moved) return;
    if (Math.abs(e.clientX - gesture.x) > MOVE_CANCEL_PX || Math.abs(e.clientY - gesture.y) > MOVE_CANCEL_PX) {
        gesture.moved = true;
        cancelKeyPress();
    }
}

function onPointerUp(e) {
    if (!gesture) return;
    const g = gesture;
    gesture = null;

    // 하단 페이지 네비
    const nav = e.target.closest("[data-nav]");
    const dot = e.target.closest("[data-page]");
    if (!g.moved && nav) { goPage(currentPage + Number(nav.dataset.nav)); return; }
    if (!g.moved && dot) { goPage(Number(dot.dataset.page)); return; }

    // 스와이프
    const dx = e.clientX - g.x;
    if (g.moved && Math.abs(dx) > SWIPE_PX && Math.abs(dx) > Math.abs(e.clientY - g.y)) {
        goPage(currentPage + (dx < 0 ? 1 : -1));
        return;
    }

    if (!g.key) return;
    clearTimeout(g.holdTimer);
    g.key.classList.remove("pressed", "holding");
    if (g.moved || g.fired) return;

    if (g.key.classList.contains("danger")) {
        toast("Press and hold this button to run it", "err");
        return;
    }
    fireKey(g.key);
}

function cancelKeyPress() {
    if (gesture && gesture.key) {
        clearTimeout(gesture.holdTimer);
        gesture.key.classList.remove("pressed", "holding");
    }
}

function fireKey(key) {
    const idx = Number(key.dataset.macroIdx);
    if (!online || !ws || ws.readyState !== WebSocket.OPEN) {
        toast("Not connected to the hub, nothing was sent", "err");
        flash(idx, "flash-err");
        return;
    }
    ws.send(JSON.stringify({ type: "master_macro_by_idx", macro_idx: idx }));
    markRunning(idx);
}

function markRunning(idx) {
    clearTimeout(runningTimers[idx]);
    runningTimers[idx] = setTimeout(() => {
        delete runningTimers[idx];
        refreshKeyStates();
        flash(idx, "flash-err");
        toast("No response from the hub. Check the hub log.", "err");
    }, REPLY_TIMEOUT_MS);
    refreshKeyStates();
}

function onMacroState(msg) {
    const idx = msg.macro_idx;
    if (idx === null || idx === undefined) return;
    if (msg.state === "running") {
        if (!runningTimers[idx]) markRunning(idx);
        return;
    }
    clearTimeout(runningTimers[idx]);
    delete runningTimers[idx];
    if (msg.state === "done") {
        activeMacroIdx = idx;
        flash(idx, "flash-ok");
        toast(`✔ ${msg.name} done`, "ok");
    } else {
        activeMacroIdx = idx;
        flash(idx, "flash-err");
        toast(`✖ ${msg.name}: ${(msg.errors || []).join(", ") || "some steps failed"}`, "err");
    }
    refreshKeyStates();
}

// ---------------------------------------------------------------------
// WebSocket
// ---------------------------------------------------------------------
// 로그인 대신 접속 토큰(AVL_HUB_TOKEN)을 쓰는 기기용
// 최초 1회 ?token=XXXX 로 접속하면 이 기기에 저장된다
function getHubToken() {
    const q = new URLSearchParams(window.location.search).get("token");
    if (q) localStorage.setItem("hub_token", q);
    return localStorage.getItem("hub_token") || "";
}

function buildWsUrl(host) {
    const t = getHubToken();
    return `ws://${host}:8765/` + (t ? `?token=${encodeURIComponent(t)}` : "");
}

function connectPanelWS() {
    const host = window.location.hostname || "127.0.0.1";
    ws = new WebSocket(buildWsUrl(host));

    ws.onopen = () => setOnline(true);

    ws.onmessage = (e) => {
        let data;
        try { data = JSON.parse(e.data); } catch { return; }

        switch (data.type) {
            case "hub_sync":
                if (Array.isArray(data.macros)) macros = data.macros;
                if (Array.isArray(data.deck_pages)) deckPages = data.deck_pages;
                renderDeck();
                break;
            case "device_status":
                renderStatus(data);
                break;
            case "macro_state":
                onMacroState(data);
                break;
            case "force_reload":
                location.reload();
                break;
        }
    };

    ws.onclose = (e) => {
        setOnline(false);
        // 로그인이 필요하면 로그인 화면으로 갔다가 돌아온다
        if (e.code === 4401) { location.replace("index.html?next=panel.html"); return; }
        setTimeout(connectPanelWS, 2000);
    };
    ws.onerror = () => { try { ws.close(); } catch { } };
}

document.addEventListener("DOMContentLoaded", () => {
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("pointermove", onPointerMove);
    document.addEventListener("pointerup", onPointerUp);
    document.addEventListener("pointercancel", () => { cancelKeyPress(); gesture = null; });
    document.addEventListener("contextmenu", e => e.preventDefault());

    tickClock();
    setInterval(tickClock, 1000);
    renderDeck();
    connectPanelWS();
});
