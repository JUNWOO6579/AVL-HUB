// =====================================================================
// AVL HUB 믹서 화면: 콘솔(채널 스트립 전체) + 채널 상세
// 서버 메시지: metadata / console_status / fader / mute (기존) + mixer_schema / mixer_param / mixer_meters
// 컨트롤은 콘솔에서 '값이 실제로 돌아온' 파라미터만 보인다 (기종별로 없는 기능은 자동으로 숨김).
// =====================================================================
"use strict";

const state = {
    ws: null,
    banks: [],
    bankId: null,
    target: "ch/1",
    view: "console",     // console | detail
    bus: 0,              // 0 = MAIN, N = 채널 페이더가 BUS N 으로 보내는 양을 조절
    busCount: 0,
    connected: null,
    drag: null,          // 지금 손으로 잡고 있는 "target|key". 콘솔이 되돌려 주는 값에 페이더가 튀지 않게 한다
    schemas: {},         // target -> { key -> schema item }
    schema: {},          // key -> schema item (현재 선택 채널)
    values: {},          // "target|key" -> value  (모든 채널 캐시)
    meters: {},          // target -> dBFS
    model: "",
};

const BAND_COLORS = ["#ff7700", "#f2c94c", "#2fb5a8", "#7c8cff"];
const $ = (sel, root = document) => root.querySelector(sel);

// ------------------------------------------------------ 페이더 곡선 (서버 faderlaw.py 와 동일)
function normToDb(p) {
    p = Math.max(0, Math.min(1, p));
    if (p <= 0) return -Infinity;
    if (p >= 0.5) return p * 40 - 30;
    if (p >= 0.25) return p * 80 - 50;
    if (p >= 0.0625) return p * 160 - 70;
    return p * 480 - 90;
}
function dbToNorm(db) {
    if (db <= -90) return 0;
    if (db >= 10) return 1;
    if (db >= -10) return (db + 30) / 40;
    if (db >= -30) return (db + 50) / 80;
    if (db >= -60) return (db + 70) / 160;
    return (db + 90) / 480;
}
function fmtDb(db) { return db === -Infinity || db <= -89.9 ? "-∞" : (db > 0 ? "+" : "") + db.toFixed(1); }

// 슬라이더(0~1000 정수) <-> 실제 값
function toSlider(item, v) {
    if (item.scale === "fader") return Math.round(v * 1000);
    if (item.scale === "log") return Math.round(Math.log(v / item.min) / Math.log(item.max / item.min) * 1000);
    return Math.round((v - item.min) / (item.max - item.min) * 1000);
}
function fromSlider(item, s) {
    const t = s / 1000;
    if (item.scale === "fader") return t;
    if (item.scale === "log") return item.min * Math.pow(item.max / item.min, t);
    return item.min + t * (item.max - item.min);
}
function fmtValue(item, v) {
    if (v === undefined || v === null) return "";
    if (item.scale === "fader") return fmtDb(normToDb(v));
    if (item.key === "pan") return v === 0 ? "C" : (v < 0 ? `L${Math.round(-v)}` : `R${Math.round(v)}`);
    if (item.unit === "Hz") return v >= 1000 ? `${(v / 1000).toFixed(v >= 10000 ? 1 : 2)}k` : `${Math.round(v)}`;
    if (item.unit === ":1") return `${(+v).toFixed(1)}:1`;
    if (item.unit === "ms") return `${(+v).toFixed(v < 10 ? 1 : 0)}ms`;
    if (item.unit === "dB") return `${(+v).toFixed(1)}`;
    return (+v).toFixed(2);
}

// ------------------------------------------------------ WebSocket
function getHubToken() {
    const q = new URLSearchParams(location.search).get("token");
    if (q) localStorage.setItem("hub_token", q);
    return localStorage.getItem("hub_token") || "";
}

function connect() {
    const host = location.hostname || "127.0.0.1";
    const t = getHubToken();
    const ws = new WebSocket(`ws://${host}:8765/` + (t ? `?token=${encodeURIComponent(t)}` : ""));
    state.ws = ws;
    ws.onopen = () => {
        $("#mx-auth").classList.add("hidden");
        selectTarget(state.target, true);
        loadBank();
    };
    ws.onmessage = (e) => {
        let m;
        try { m = JSON.parse(e.data); } catch { return; }
        handle(m);
    };
    ws.onclose = (e) => {
        setConn(false);
        if (e.code === 4401) { $("#mx-auth").classList.remove("hidden"); return; }
        setTimeout(connect, 2000);
    };
}

function send(obj) {
    if (state.ws && state.ws.readyState === WebSocket.OPEN) state.ws.send(JSON.stringify(obj));
}

// 같은 파라미터를 드래그 중 연속으로 보낼 때 50ms 마다 마지막 값만 전송
const pendingSets = new Map();
let flushTimer = null;
function setParam(target, key, value) {
    state.values[`${target}|${key}`] = value;
    touchStrip(target);
    pendingSets.set(`${target}|${key}`, { type: "mixer_param_set", target, key, value });
    if (!flushTimer) flushTimer = setTimeout(() => {
        pendingSets.forEach(msg => send(msg));
        pendingSets.clear();
        flushTimer = null;
    }, 50);
}

function handle(m) {
    switch (m.type) {
        case "metadata":
            if (m.model) setModel(m.model);
            if (typeof m.connected === "boolean") setConn(m.connected);
            if (Array.isArray(m.banks) && m.banks.length) {
                const ids = m.banks.map(b => b.id).join();
                if (ids !== state.banks.map(b => b.id).join()) {
                    state.banks = m.banks;
                    if (!state.banks.find(b => b.id === state.bankId)) state.bankId = state.banks[0].id;
                    // 콘솔 기종이 바뀌었으니 이전 콘솔의 값과 버스는 버린다
                    Object.assign(state, { schemas: {}, values: {}, meters: {}, busCount: 0 });
                    renderBusRow(); selectBus(0);
                    renderBanks(); renderBank();
                    selectTarget(state.target, true);
                }
            }
            break;
        case "console_status":
            setConn(m.connected); if (m.model) setModel(m.model);
            break;
        case "fader":
            onValue(m.target, "fader", m.value);
            break;
        case "mute":
            onValue(m.target, "mute", m.value === 1 || m.value === true);
            break;
        case "mixer_schema":
            onSchema(m);
            break;
        case "mixer_param":
            onValue(m.target, m.key, m.value);
            break;
        case "mixer_meters":
            Object.assign(state.meters, m.values || {});
            drawMeters();
            break;
    }
}

function setConn(on) {
    $("#mx-conn").className = "dot " + (on ? "on" : "off");
    const back = on && state.connected === false;
    state.connected = !!on;
    if (back) loadBank();  // 끊긴 동안 보낸 조회는 사라졌으므로 다시 읽는다
}
function setModel(name) { state.model = name; $("#mx-model").textContent = name; }

// ------------------------------------------------------ 뱅크 / 채널 레일
function renderBanks() {
    const box = $("#mx-banks");
    box.innerHTML = "";
    state.banks.forEach(b => {
        const btn = document.createElement("button");
        btn.textContent = b.name;
        btn.className = b.id === state.bankId ? "on" : "";
        btn.onclick = () => { state.bankId = b.id; renderBanks(); renderBank(); };
        box.appendChild(btn);
    });
}

function currentChannels() {
    const bank = state.banks.find(b => b.id === state.bankId);
    return bank ? bank.channels : [];
}

function renderBank() {
    renderConsole();
    renderRail();
    loadBank();
}

function renderRail() {
    const rail = $("#mx-rail");
    rail.innerHTML = "";
    const chans = currentChannels();
    chans.forEach(ch => {
        const el = document.createElement("div");
        el.className = "rail-strip" + (ch.id === state.target ? " sel" : "");
        el.dataset.target = ch.id;
        el.innerHTML = `
            <div class="rail-name">${escapeHtml(state.values[`${ch.id}|name`] || ch.name)}</div>
            <div class="rail-body">
                <div class="meter"><div class="meter-fill"></div></div>
                <div class="rail-level"><div></div></div>
            </div>
            <button class="rail-mute">M</button>`;
        el.onclick = (e) => { if (!e.target.classList.contains("rail-mute")) selectTarget(ch.id); };
        $(".rail-mute", el).onclick = () => {
            const v = !state.values[`${ch.id}|mute`];
            setParam(ch.id, "mute", v);
            updateRail(ch.id);
            touchStrip(ch.id);
            if (ch.id === state.target) renderOut();
        };
        rail.appendChild(el);
        updateRail(ch.id);
    });
}

function updateRail(target) {
    const el = $(`.rail-strip[data-target="${CSS.escape(target)}"]`);
    if (!el) return;
    const name = state.values[`${target}|name`];
    if (name) $(".rail-name", el).textContent = name;
    $(".rail-mute", el).classList.toggle("on", !!state.values[`${target}|mute`]);
    const f = state.values[`${target}|fader`];
    $(".rail-level > div", el).style.height = `${Math.round((f ?? 0) * 100)}%`;
}

function escapeHtml(s) { return String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }

// ------------------------------------------------------ 채널 색
// 콘솔에서 지정한 색이 있으면 그 색, 없으면 채널 이름으로 악기군을 짐작한다.
const COLORS = {
    red: "#e5484d", orange: "#f0883e", yellow: "#e0c03c", green: "#3fb95f", cyan: "#35b5c4",
    blue: "#4b7fe8", purple: "#9a6be0", pink: "#e06bb0", white: "#c9d1dc", gray: "#77808f",
};
const NAME_COLORS = [
    ["red", /kick|snare|h(i|igh)?-?hat|\btom|drum|overhead|\boh\b|cymbal|perc|cajon|킥|스네어|하이햇|드럼|심벌|퍼커션|카혼/i],
    ["orange", /bass|베이스/i],
    ["yellow", /guitar|gtr|\b[ea]\.?g\b|기타|일렉/i],
    ["blue", /key|piano|synth|string|organ|\bpad|건반|피아노|신디|스트링|오르간|현악/i],
    ["green", /vocal|\bvo?x|bgv|sing|choir|보컬|싱어|코러스|성가|합창/i],
    ["purple", /\bmc\b|pastor|speech|pulpit|host|설교|목사|강단|사회|발표|핸드|마이크/i],
    ["cyan", /\bpc\b|laptop|bgm|video|usb|music|음악|영상|노트북/i],
];
const KIND_COLORS = { bus: "cyan", mix: "cyan", mtx: "cyan", dca: "purple", main: "white" };

function darken(hex, k) {
    const bg = [20, 24, 31];
    return "rgb(" + [1, 3, 5].map((i, n) => Math.round(parseInt(hex.slice(i, i + 2), 16) * k + bg[n] * (1 - k))).join() + ")";
}
function channelColor(target) {
    let c = COLORS[state.values[`${target}|color`]];
    if (!c) {
        const name = state.values[`${target}|name`] || "";
        const hit = NAME_COLORS.find(([, re]) => re.test(name));
        c = COLORS[hit ? hit[0] : KIND_COLORS[target.split("/")[0]] || "gray"];
    }
    return { main: c, head: darken(c, 0.5) };
}

// ------------------------------------------------------ 화면 전환
function showView(view) {
    state.view = view;
    document.body.classList.toggle("view-console", view === "console");
    document.body.classList.toggle("view-detail", view === "detail");
    document.querySelectorAll("#mx-views button").forEach(b => b.classList.toggle("on", b.dataset.view === view));
    if (view === "detail") {
        $(".rail-strip.sel")?.scrollIntoView({ block: "nearest", inline: "nearest" });
        requestAnimationFrame(drawEq);
    }
}
function openDetail(target, group) {
    selectTarget(target);
    showView("detail");
    // 카드 높이는 콘솔 값이 들어온 뒤 정해지므로 잠깐 기다렸다 옮긴다
    if (group) setTimeout(() => $(`.card[data-group="${group}"]`)?.scrollIntoView({ block: "nearest" }), 400);
}

// ------------------------------------------------------ 콘솔에서 값 읽기
// 미니 그래프를 그리려면 채널마다 수십 개 값이 필요하다. 한꺼번에 물으면 콘솔이 놓칠 수 있어 채널을 하나씩 나눠 묻는다.
let loadTimer = null;
function loadBank() {
    clearTimeout(loadTimer);
    const ids = currentChannels().map(c => c.id);
    if (!ids.length) return;
    send({ type: "mixer_names_get", targets: [...new Set([...ids, "main/1"])] });
    requestBusNames();
    const queue = [...new Set([...ids, masterTarget()])];
    const next = () => {
        const t = queue.shift();
        if (!t) return;
        send({ type: "mixer_strip_get", target: t });
        loadTimer = setTimeout(next, 120);
    };
    loadTimer = setTimeout(next, 200);
}

// ------------------------------------------------------ 버스 선택 줄
function busTarget(n) {
    for (const b of state.banks) {
        const hit = b.channels.find(c => c.id === `bus/${n}` || c.id === `mix/${n}`);
        if (hit) return hit.id;
    }
    return null;
}
function masterTarget() { return (state.bus && busTarget(state.bus)) || "main/1"; }

function requestBusNames() {
    const t = [];
    for (let n = 1; n <= state.busCount; n++) if (busTarget(n)) t.push(busTarget(n));
    if (t.length) send({ type: "mixer_names_get", targets: t });
}

function renderBusRow() {
    const row = $("#mx-buses");
    row.innerHTML = "";
    for (let n = 0; n <= state.busCount; n++) {
        const btn = document.createElement("button");
        btn.className = n === state.bus ? "on" : "";
        btn.dataset.target = n ? busTarget(n) || "" : "main/1";
        btn.innerHTML = `<b>${n ? `BUS ${n}` : "MAIN"}</b><span></span>`;
        btn.onclick = () => selectBus(n);
        row.appendChild(btn);
        updateBusName(btn.dataset.target);
    }
    row.classList.toggle("hidden", !state.busCount);
}
function updateBusName(target) {
    if (!target) return;
    const el = $(`#mx-buses button[data-target="${CSS.escape(target)}"] span`);
    if (el) el.textContent = state.values[`${target}|name`] || (target === "main/1" ? "메인 믹스" : "");
}
function selectBus(n) {
    state.bus = n;
    document.querySelectorAll("#mx-buses button").forEach((b, i) => b.classList.toggle("on", i === n));
    document.body.classList.toggle("bus-mode", n > 0);
    $("#mx-mode").textContent = n ? `페이더가 BUS ${n} 센드를 조절합니다` : "";
    renderMaster();
    strips.forEach(st => touchStrip(st.target));
    send({ type: "mixer_names_get", targets: [masterTarget()] });
    send({ type: "mixer_strip_get", target: masterTarget() });
}

// ------------------------------------------------------ 채널 스트립
let strips = [];  // { target, master, el, ... }
const SCALE = [10, 5, 0, -5, -10, -20, -30, -40, -60];
const SCALE_HTML = SCALE.map(db => `<i style="bottom:${(dbToNorm(db) * 100).toFixed(1)}%"${db === 0 ? ' class="zero"' : ""}>${db > 0 ? "+" + db : Math.abs(db)}</i>`).join("")
    + '<i style="bottom:0">∞</i>';
const KNOB_HTML = '<svg viewBox="0 0 40 40"><path class="k-bg" d="M9.4 30.6A15 15 0 1 1 30.6 30.6"/><path class="k-arc"/><circle cx="20" cy="20" r="11"/><line class="k-ptr" x1="20" y1="18" x2="20" y2="10.5"/></svg>';

function paintKnob(box, t, zero) {  // t, zero: 0~1
    const ang = v => (-135 + 270 * v) * Math.PI / 180;
    const pt = a => `${(20 + 15 * Math.sin(a)).toFixed(2)} ${(20 - 15 * Math.cos(a)).toFixed(2)}`;
    const a = ang(Math.min(t, zero)), b = ang(Math.max(t, zero));
    $(".k-arc", box).setAttribute("d", b - a < 0.02 ? "" : `M${pt(a)}A15 15 0 ${b - a > Math.PI ? 1 : 0} 1 ${pt(b)}`);
    $(".k-ptr", box).setAttribute("transform", `rotate(${-135 + 270 * t} 20 20)`);
}

// 노브도 페이더처럼 위아래로 끈 만큼만 움직인다. 두 번 누르면 0 / 센터.
function bindKnob(el, target, getKey) {
    let start = null;
    const set = (key, v) => setParam(target, key, v);
    const paintBoth = key => { if (target === state.target) paint(key, state.values[`${target}|${key}`]); };
    el.addEventListener("pointerdown", e => {
        const key = getKey(), item = key && state.schemas[target]?.[key], v = state.values[`${target}|${key}`];
        if (!item || v === undefined || state.drag) return;
        start = { key, item, y: e.clientY, s: toSlider(item, v) };
        state.drag = `${target}|${key}`;
        el.setPointerCapture(e.pointerId);
    });
    el.addEventListener("pointermove", e => {
        if (!start) return;
        const dy = start.y - e.clientY;
        if (!start.moved && Math.abs(dy) < 4) return;
        start.moved = true;
        let v = fromSlider(start.item, Math.max(0, Math.min(1000, start.s + dy * 5)));
        v = start.key === "pan" ? (Math.abs(v) < 3 ? 0 : Math.round(v)) : Math.round(v * 2) / 2;
        set(start.key, v);
        paintBoth(start.key);
    });
    const end = () => { if (start) { start = null; state.drag = null; } };
    ["pointerup", "pointercancel", "lostpointercapture"].forEach(n => el.addEventListener(n, end));
    el.addEventListener("dblclick", () => {
        const key = getKey();
        if (key !== "pan" && key !== "trim") return;  // 입력 게인은 0 으로 되돌리면 위험하니 제외
        set(key, 0); paintBoth(key);
    });
}

function makeStrip(ch, master) {
    const target = ch.id;
    const el = document.createElement("section");
    el.className = "st" + (master ? " master" : "") + (!master && target === state.target ? " sel" : "");
    el.dataset.target = target;
    el.innerHTML = `
        <button class="st-head"><small></small><b></b></button>
        <div class="st-trim st-knob">${KNOB_HTML}<div><small></small><output></output></div></div>
        <button class="st-box st-eq"><small>EQ</small><svg viewBox="0 0 100 30" preserveAspectRatio="none"><path/></svg></button>
        <button class="st-box st-dyn"><small>DYN <i>G</i> <i>C</i></small><svg viewBox="0 0 100 30" preserveAspectRatio="none"><path/></svg></button>
        <button class="st-box st-sends"><small>SENDS <output></output></small><div></div></button>
        <div class="st-pan st-knob">${KNOB_HTML}<output></output></div>
        <button class="st-btn st-mute">MUTE</button>
        <button class="st-btn st-sel">SEL</button>
        <button class="st-btn st-assign"></button>
        <div class="st-fader"><div class="st-scale">${SCALE_HTML}</div><div class="st-track"><div class="st-cap"></div></div><div class="st-meter"><div></div></div></div>
        <div class="st-db"></div>`;
    const st = { target, name: ch.name, master, el, meter: $(".st-meter > div", el) };
    const val = k => state.values[`${target}|${k}`];
    st.trimKey = () => (val("gain") !== undefined ? "gain" : val("trim") !== undefined ? "trim" : null);
    // 버스 모드에서는 채널 페이더가 그 버스로 보내는 양이 된다
    st.faderKey = () => {
        if (master || !state.bus) return "fader";
        const k = `send${state.bus}_level`;
        return state.schemas[target]?.[k] ? k : null;
    };
    $(".st-head", el).onclick = $(".st-sel", el).onclick = () => openDetail(target);
    $(".st-eq", el).onclick = () => openDetail(target, "eq");
    $(".st-dyn", el).onclick = () => openDetail(target, "dyn");
    $(".st-sends", el).onclick = () => openDetail(target, "sends");
    $(".st-mute", el).onclick = () => {
        setParam(target, "mute", !val("mute"));
        updateRail(target);
        if (target === state.target) renderOut();
    };
    $(".st-assign", el).onclick = () => {
        const k = `send${state.bus}_on`;
        if (!state.schemas[target]?.[k]) return;
        setParam(target, k, !val(k));
        if (target === state.target) paint(k, val(k));
    };
    bindKnob($(".st-trim", el), target, st.trimKey);
    bindKnob($(".st-pan", el), target, () => "pan");
    bindFader($(".st-fader", el), () => { const key = st.faderKey(); return key && { target, key }; }, r => {
        paintStrip(st);
        updateRail(target);
        if (target === state.target) paint(r.key, val(r.key));
    });
    strips.push(st);
    return st;
}

function renderConsole() {
    strips = [];
    const rack = $("#mx-rack");
    rack.innerHTML = "";
    // 메인은 오른쪽에 늘 보이므로 마지막 뱅크에서는 뺀다
    currentChannels().filter(ch => ch.id !== "main/1").forEach(ch => rack.appendChild(makeStrip(ch, false).el));
    rack.scrollLeft = 0;
    renderMaster();
    strips.forEach(paintStrip);
    paintRows();
}
function renderMaster() {
    strips = strips.filter(st => !st.master);
    const box = $("#mx-master"), t = masterTarget();
    box.innerHTML = "";
    const st = makeStrip({ id: t, name: t === "main/1" ? "MAIN LR" : targetLabel(t) }, true);
    box.appendChild(st.el);
    paintStrip(st);
}

// 값이 한꺼번에 많이 들어오므로 화면은 프레임당 한 번만 그린다
const dirty = new Set();
function touchStrip(target) {
    if (!dirty.size) requestAnimationFrame(() => {
        const now = new Set(dirty);
        dirty.clear();
        strips.forEach(st => { if (now.has(st.target)) paintStrip(st); });
        paintRows();
    });
    dirty.add(target);
}

// 이 뱅크의 어느 채널에도 없는 기능은 줄 자체를 접어 페이더에 자리를 준다
function paintRows() {
    const rack = $("#mx-console");
    ["trim", "eq", "dyn", "sends", "pan"].forEach(k =>
        rack.classList.toggle(`no-${k}`, !strips.some(st => !st.el.classList.contains(`off-${k}`))));
}

function paintStrip(st) {
    const { el, target } = st;
    const val = k => state.values[`${target}|${k}`];
    const color = channelColor(target);
    el.style.setProperty("--c", color.main);
    el.style.setProperty("--c-head", color.head);

    const isCh = target.startsWith("ch/");
    $(".st-head small", el).textContent = isCh ? target.slice(3) : targetLabel(target);
    $(".st-head b", el).textContent = val("name") || st.name;

    const trimKey = st.trimKey(), trimItem = trimKey && state.schemas[target]?.[trimKey];
    el.classList.toggle("off-trim", !trimItem);
    if (trimItem) {
        const box = $(".st-trim", el), v = val(trimKey);
        paintKnob(box, toSlider(trimItem, v) / 1000, toSlider(trimItem, trimKey === "trim" ? 0 : trimItem.min) / 1000);
        $("small", box).textContent = trimKey.toUpperCase();
        $("output", box).textContent = (v > 0 ? "+" : "") + (+v).toFixed(1);
    }

    const pan = val("pan"), panItem = state.schemas[target]?.pan;
    el.classList.toggle("off-pan", pan === undefined || !panItem);
    if (pan !== undefined && panItem) {
        paintKnob($(".st-pan", el), toSlider(panItem, pan) / 1000, 0.5);
        $(".st-pan output", el).textContent = fmtValue({ key: "pan" }, Math.round(pan));
    }

    paintEqBox(st, val);
    paintDynBox(st, val);
    paintSends(st, val);

    $(".st-mute", el).classList.toggle("on", !!val("mute"));
    const assign = $(".st-assign", el), onKey = `send${state.bus}_on`;
    assign.textContent = state.bus ? `BUS ${state.bus}` : "";
    assign.classList.toggle("on", !!val(onKey));
    assign.classList.toggle("none", st.master || !state.schemas[target]?.[onKey]);

    const key = st.faderKey(), f = key ? val(key) : undefined;
    $(".st-cap", el).style.bottom = `${(f ?? 0.75) * 100}%`;
    el.classList.toggle("no-value", f === undefined);
    el.classList.toggle("no-fader", !key);
    $(".st-db", el).textContent = f === undefined ? "—" : fmtDb(normToDb(f));
}

function paintEqBox(st, val) {
    const bands = eqBandValues(st.target), on = val("eq_on");
    st.el.classList.toggle("off-eq", on === undefined && !bands.length);
    const box = $(".st-eq", st.el);
    box.classList.toggle("on", !!on);
    const sig = JSON.stringify([bands, on, val("hpf_on"), val("hpf_freq")]);
    if (st.eqSig === sig) return;
    st.eqSig = sig;
    let d = "";
    if (bands.length || val("hpf_on")) for (let x = 0; x <= 100; x += 2) {
        const db = eqCurveDb(xToF(x, 100), st.target, bands, on !== false);
        d += `${x ? "L" : "M"}${x} ${(15 - Math.max(-15, Math.min(15, db)) * 0.95).toFixed(1)}`;
    }
    $("path", box).setAttribute("d", d);
}

// 게이트 + 컴프의 입출력 곡선. 가로 = 입력 -80~0 dB, 세로 = 출력
function paintDynBox(st, val) {
    const g = val("gate_on"), c = val("dyn_on");
    st.el.classList.toggle("off-dyn", g === undefined && c === undefined);
    const box = $(".st-dyn", st.el), lit = box.querySelectorAll("i");
    lit[0].classList.toggle("on", !!g);
    lit[1].classList.toggle("on", !!c);
    box.classList.toggle("on", !!(g || c));
    const gThr = val("gate_thr"), cThr = val("dyn_thr");
    let d = "";
    if ((g && gThr !== undefined) || (c && cThr !== undefined)) for (let x = 0; x <= 100; x += 2) {
        const inp = -80 + x * 0.8;
        let out = inp;
        if (g && gThr !== undefined && inp < gThr) out -= val("gate_range") ?? 60;
        if (c && cThr !== undefined) {
            if (inp > cThr) out -= (inp - cThr) * (1 - 1 / (val("dyn_ratio") || 1));
            out += val("dyn_gain") || 0;
        }
        d += `${x ? "L" : "M"}${x} ${(29 - Math.max(0, Math.min(1, (out + 80) / 80)) * 28).toFixed(1)}`;
    }
    $("path", box).setAttribute("d", d);
}

function paintSends(st, val) {
    let html = "", on = 0, known = 0;
    for (let n = 1; n <= state.busCount; n++) {
        const lv = val(`send${n}_level`), isOn = val(`send${n}_on`);
        if (lv !== undefined) known++;
        const active = isOn !== false && lv > 0;
        if (active) on++;
        html += `<i class="${active ? "on" : ""}${n === state.bus ? " cur" : ""}" style="height:${active ? Math.max(8, lv * 100) : 4}%"></i>`;
    }
    st.el.classList.toggle("off-sends", !known);
    if (st.sendHtml === html) return;
    st.sendHtml = html;
    $(".st-sends div", st.el).innerHTML = html;
    $(".st-sends output", st.el).textContent = `${on}/${state.busCount}`;
}

// ------------------------------------------------------ 선택 채널 상세
function selectTarget(target, force) {
    if (target === state.target && !force) return;
    state.target = target;
    document.querySelectorAll(".rail-strip").forEach(el => el.classList.toggle("sel", el.dataset.target === target));
    document.querySelectorAll(".st").forEach(el => el.classList.toggle("sel", el.dataset.target === target));
    $("#mx-chip").textContent = targetLabel(target);
    paintDetailColor();
    state.schema = {};
    buildControls([]);
    send({ type: "mixer_strip_get", target });
}

function targetLabel(target) {
    if (target === "main/1") return "MAIN";
    const [kind, n] = target.split("/");
    return `${kind.toUpperCase()} ${n}`;
}

function paintDetailColor() {
    const c = channelColor(state.target);
    $("#mx-detail").style.setProperty("--c", c.main);
    $("#mx-detail").style.setProperty("--c-head", c.head);
}

function onSchema(m) {
    const map = {};
    m.params.forEach(p => { map[p.key] = p; });
    state.schemas[m.target] = map;
    const buses = m.params.filter(p => p.group === "sends" && p.kind === "num").length;
    if (buses > state.busCount) { state.busCount = buses; renderBusRow(); requestBusNames(); }
    touchStrip(m.target);
    if (m.target === state.target && !Object.keys(state.schema).length) applySchema(m);
}

function applySchema(m) {
    state.schema = {};
    m.params.forEach(p => { state.schema[p.key] = p; });
    $("#mx-note").textContent = m.verified ? "" : "이 기종의 상세 제어는 실기 검증 전입니다";
    buildControls(m.params);
    // 1.5초 안에 값이 하나도 안 온 카드는 '미지원'으로 표시
    setTimeout(markEmptyCards, 1500);
}

function buildControls(params) {
    document.querySelectorAll("[data-toggles]").forEach(el => { el.innerHTML = ""; });
    document.querySelectorAll("[data-controls]").forEach(el => { el.innerHTML = ""; });
    document.querySelectorAll(".card").forEach(c => c.classList.remove("is-empty"));
    const nameInput = $("#mx-name");
    nameInput.value = state.values[`${state.target}|name`] || "";
    nameInput.disabled = !params.find(p => p.key === "name");

    const eqBands = {};
    params.forEach(p => {
        if (p.key === "name" || p.key === "color" || p.key === "fader" || p.key === "mute") return;
        if (p.group === "eq" && /^eq\d_/.test(p.key)) {
            const b = p.key[2];
            (eqBands[b] = eqBands[b] || []).push(p);
            return;
        }
        if (p.group === "sends") {
            if (p.key.endsWith("_level")) buildSendRow(p);
            return;
        }
        if (p.kind === "bool") buildToggle(p, $(`[data-toggles="${p.group}"]`));
        else if (p.kind === "num") buildSlider(p, $(`[data-controls="${p.group}"]`));
    });
    Object.keys(eqBands).sort().forEach(b => {
        const box = document.createElement("div");
        box.className = "eq-band";
        box.style.setProperty("--band-color", BAND_COLORS[(+b - 1) % 4]);
        $('[data-controls="eq"]').appendChild(box);
        eqBands[b].forEach(p => buildSlider(p, box, p.key.endsWith("_freq") ? "Hz" : p.key.endsWith("_gain") ? "dB" : "Q"));
    });
    // 이미 캐시된 값은 바로 그린다
    Object.keys(state.schema).forEach(k => {
        const v = state.values[`${state.target}|${k}`];
        if (v !== undefined) paint(k, v);
    });
    renderOut();
    drawEq();
}

function buildToggle(p, box) {
    if (!box) return;
    const b = document.createElement("button");
    b.className = "tgl pending";
    b.dataset.key = p.key;
    b.textContent = p.label;
    b.onclick = () => {
        const v = !b.classList.contains("on");
        setParam(state.target, p.key, v);
        paint(p.key, v);
    };
    box.appendChild(b);
}

function buildSlider(p, box, label) {
    if (!box) return;
    const row = document.createElement("div");
    row.className = "ctl pending";
    row.dataset.key = p.key;
    row.innerHTML = `<label>${escapeHtml(label || p.label)}</label><input type="range" min="0" max="1000" step="1"><output></output>`;
    const input = $("input", row);
    input.oninput = () => {
        const v = fromSlider(p, +input.value);
        setParam(state.target, p.key, v);
        $("output", row).textContent = fmtValue(p, v);
        if (p.group === "eq" || p.key.startsWith("hpf")) drawEq();
    };
    // 더블탭으로 기본값 (게인류 0, 팬 센터)
    input.ondblclick = () => {
        const def = p.key === "pan" || /gain$|trim/.test(p.key) ? 0 : null;
        if (def === null || def < p.min || def > p.max) return;
        setParam(state.target, p.key, def);
        paint(p.key, def);
    };
    box.appendChild(row);
}

function buildSendRow(p) {
    const box = $('[data-controls="sends"]');
    const onKey = `send${p.bus}_on`;
    const row = document.createElement("div");
    row.className = "send-row pending";
    row.dataset.key = p.key;
    row.innerHTML = `<button class="tgl" data-key="${onKey}">BUS ${p.bus}</button><input type="range" min="0" max="1000"><output></output>`;
    const input = $("input", row);
    input.oninput = () => {
        const v = +input.value / 1000;
        setParam(state.target, p.key, v);
        $("output", row).textContent = fmtDb(normToDb(v));
    };
    $(".tgl", row).onclick = (e) => {
        const v = !e.target.classList.contains("on");
        setParam(state.target, onKey, v);
        paint(onKey, v);
    };
    box.appendChild(row);
}

function onValue(target, key, value) {
    if (state.drag === `${target}|${key}`) return;
    state.values[`${target}|${key}`] = value;
    if (key === "name" || key === "mute" || key === "fader") updateRail(target);
    touchStrip(target);
    if (key === "name") updateBusName(target);
    if (target === state.target && (key === "name" || key === "color")) { paintDetailColor(); drawEq(); }
    if (target !== state.target) return;
    paint(key, value);
}

// 값 하나를 화면에 반영 (처음 값이 오면 컨트롤을 보이게)
function paint(key, value) {
    if (key === "name") {
        const n = $("#mx-name");
        if (document.activeElement !== n) n.value = value || "";
        return;
    }
    if (key === "fader" || key === "mute") { renderOut(); return; }
    const sendOn = key.match(/^send(\d+)_on$/);
    if (sendOn) {
        const btn = $(`.send-row .tgl[data-key="${key}"]`);
        if (btn) btn.classList.toggle("on", !!value);
        return;
    }
    const el = $(`[data-key="${CSS.escape(key)}"]`);
    if (!el) return;
    el.classList.remove("pending");
    el.closest(".card")?.classList.remove("is-empty");
    const item = state.schema[key];
    if (el.classList.contains("tgl")) {
        el.classList.toggle("on", !!value);
    } else if (item) {
        const input = $("input", el);
        if (input && document.activeElement !== input) input.value = toSlider(item, value);
        $("output", el).textContent = item.kind === "num" && el.classList.contains("send-row")
            ? fmtDb(normToDb(value)) : fmtValue(item, value);
    }
    if (key.startsWith("eq") || key.startsWith("hpf")) drawEq();
}

function markEmptyCards() {
    document.querySelectorAll(".card").forEach(card => {
        const shown = card.querySelectorAll("[data-key]:not(.pending)").length;
        const any = card.querySelectorAll("[data-key]").length;
        card.classList.toggle("is-empty", any === 0 || shown === 0);
    });
}

// ------------------------------------------------------ 출력: 팬, 큰 페이더, 뮤트
function renderOut() {
    const t = state.target;
    const f = state.values[`${t}|fader`];
    const thumb = $("#mx-fader .vf-thumb");
    thumb.style.bottom = `${(f ?? 0.75) * 100}%`;
    $("#mx-db").textContent = f === undefined ? "— dB" : `${fmtDb(normToDb(f))} dB`;
    $("#mx-mute").classList.toggle("on", !!state.values[`${t}|mute`]);
}

// 페이더는 '누른 곳으로 점프'하지 않고 끈 만큼만 움직인다. 공연 중 스치기만 해도 레벨이 튀는 사고를 막기 위해서다.
// ref() -> { target, key } | null,  onMove() -> 값이 바뀔 때마다 다시 그리기
function bindFader(el, ref, onMove) {
    let start = null;
    el.addEventListener("pointerdown", e => {
        const r = ref();
        if (!r || state.drag) return;
        const v = state.values[`${r.target}|${r.key}`];
        start = { ...r, y: e.clientY, v: v ?? 0.75, h: el.clientHeight };
        state.drag = `${r.target}|${r.key}`;
        el.setPointerCapture(e.pointerId);
        el.classList.add("drag");
    });
    el.addEventListener("pointermove", e => {
        if (!start) return;
        const dy = start.y - e.clientY;
        if (!start.moved && Math.abs(dy) < 3) return;
        start.moved = true;
        let v = Math.max(0, Math.min(1, start.v + dy / start.h));
        if (Math.abs(v - 0.75) < 0.008) v = 0.75;  // 0 dB 근처는 살짝 붙게
        setParam(start.target, start.key, v);
        onMove(start);
    });
    const end = () => { if (start) { start = null; state.drag = null; el.classList.remove("drag"); } };
    el.addEventListener("pointerup", end);
    el.addEventListener("pointercancel", end);
    el.addEventListener("lostpointercapture", end);
}

function initFader() {
    const fader = $("#mx-fader");
    bindFader(fader, () => ({ target: state.target, key: "fader" }), r => {
        renderOut(); updateRail(r.target); touchStrip(r.target);
    });
    fader.addEventListener("dblclick", () => {
        setParam(state.target, "fader", 0.75);
        renderOut(); updateRail(state.target); touchStrip(state.target);
    });
    $("#mx-mute").onclick = () => {
        const v = !state.values[`${state.target}|mute`];
        setParam(state.target, "mute", v);
        renderOut(); updateRail(state.target); touchStrip(state.target);
    };
    $("#mx-name").addEventListener("change", e => setParam(state.target, "name", e.target.value.trim()));
}

// ------------------------------------------------------ 미터
function meterPct(db) { return db === undefined ? 0 : Math.max(0, Math.min(100, (db + 60) / 60 * 100)); }

function drawMeters() {
    document.querySelectorAll(".rail-strip").forEach(el => {
        const fill = $(".meter-fill", el);
        if (fill) fill.style.height = `${meterPct(state.meters[el.dataset.target])}%`;
    });
    strips.forEach(st => {
        const db = state.meters[st.target];
        st.el.classList.toggle("has-meter", db !== undefined);
        if (db !== undefined) st.meter.style.height = `${100 - meterPct(db)}%`;
    });
    $("#mx-meter-big").style.height = `${meterPct(state.meters[state.target])}%`;
}

function meterLoop() {
    // 서버는 12초 동안 요청이 없으면 미터 스트림을 멈춘다. 화면이 보일 때만 5초마다 갱신.
    if ($("#mx-meter-on").checked && document.visibilityState === "visible") send({ type: "mixer_meters", on: true });
}

// ------------------------------------------------------ EQ 그래프
const EQ = { fMin: 20, fMax: 20000, gMax: 18, fs: 48000 };

function eqBandValues(target = state.target) {
    const out = [];
    for (let b = 1; b <= 4; b++) {
        const g = state.values[`${target}|eq${b}_gain`];
        const f = state.values[`${target}|eq${b}_freq`];
        const q = state.values[`${target}|eq${b}_q`];
        if (f !== undefined && g !== undefined) out.push({ b, f: +f, g: +g, q: q !== undefined ? +q : 1 });
    }
    return out;
}

// RBJ 피킹 필터 크기 응답 (dB). 실제 콘솔 EQ 와 모양이 조금 다를 수 있는 '참고용 곡선'.
function peakingDb(freq, band) {
    const A = Math.pow(10, band.g / 40), w0 = 2 * Math.PI * band.f / EQ.fs;
    const alpha = Math.sin(w0) / (2 * Math.max(0.1, band.q));
    const b0 = 1 + alpha * A, b1 = -2 * Math.cos(w0), b2 = 1 - alpha * A;
    const a0 = 1 + alpha / A, a1 = -2 * Math.cos(w0), a2 = 1 - alpha / A;
    const w = 2 * Math.PI * freq / EQ.fs;
    const re = (c0, c1, c2) => c0 + c1 * Math.cos(w) + c2 * Math.cos(2 * w);
    const im = (c1, c2) => -(c1 * Math.sin(w) + c2 * Math.sin(2 * w));
    const num = Math.hypot(re(b0, b1, b2), im(b1, b2)), den = Math.hypot(re(a0, a1, a2), im(a1, a2));
    return 20 * Math.log10(num / den);
}

// HPF 는 18 dB/oct 로 가정한 참고용 곡선
function hpfDb(freq, target) {
    const fc = state.values[`${target}|hpf_freq`];
    if (!fc || !state.values[`${target}|hpf_on`]) return 0;
    return -10 * Math.log10(1 + Math.pow(fc / freq, 6));
}
function eqCurveDb(freq, target, bands, eqOn) {
    return (eqOn ? bands.reduce((s, b) => s + peakingDb(freq, b), 0) : 0) + hpfDb(freq, target);
}

function fToX(f, w) { return Math.log(f / EQ.fMin) / Math.log(EQ.fMax / EQ.fMin) * w; }
function xToF(x, w) { return EQ.fMin * Math.pow(EQ.fMax / EQ.fMin, x / w); }
function gToY(g, h) { return h / 2 - g / EQ.gMax * (h / 2 - 12); }
function yToG(y, h) { return (h / 2 - y) / (h / 2 - 12) * EQ.gMax; }

function drawEq() {
    const c = $("#mx-eq");
    if (!c || c.offsetParent === null) return;
    const dpr = window.devicePixelRatio || 1;
    const w = c.clientWidth, h = c.clientHeight;
    if (c.width !== Math.round(w * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); }
    const g = c.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    // 격자
    g.strokeStyle = "rgba(255,255,255,0.07)"; g.fillStyle = "#6b7280"; g.font = "10px sans-serif";
    [50, 100, 200, 500, 1000, 2000, 5000, 10000].forEach(f => {
        const x = fToX(f, w); g.beginPath(); g.moveTo(x, 0); g.lineTo(x, h); g.stroke();
        g.fillText(f >= 1000 ? `${f / 1000}k` : f, x + 3, h - 4);
    });
    [-12, -6, 0, 6, 12].forEach(db => {
        const y = gToY(db, h); g.beginPath(); g.moveTo(0, y); g.lineTo(w, y);
        g.strokeStyle = db === 0 ? "rgba(255,255,255,0.18)" : "rgba(255,255,255,0.07)"; g.stroke();
        g.fillText(`${db > 0 ? "+" : ""}${db}`, 4, y - 3);
    });
    const bands = eqBandValues();
    if (!bands.length) return;
    const eqOn = state.values[`${state.target}|eq_on`] !== false;
    // 합성 곡선
    g.beginPath();
    for (let x = 0; x <= w; x += 2) {
        const f = xToF(x, w);
        const db = eqCurveDb(f, state.target, bands, true);
        const y = gToY(Math.max(-EQ.gMax, Math.min(EQ.gMax, db)), h);
        x === 0 ? g.moveTo(x, y) : g.lineTo(x, y);
    }
    g.strokeStyle = channelColor(state.target).main; g.globalAlpha = eqOn ? 1 : 0.35;
    g.lineWidth = 2.5; g.stroke(); g.lineWidth = 1; g.globalAlpha = 1;
    // 밴드 점
    bands.forEach(b => {
        g.beginPath(); g.arc(fToX(b.f, w), gToY(b.g, h), 9, 0, Math.PI * 2);
        g.fillStyle = BAND_COLORS[(b.b - 1) % 4]; g.globalAlpha = eqOn ? 1 : 0.4; g.fill(); g.globalAlpha = 1;
        g.fillStyle = "#111"; g.font = "bold 10px sans-serif"; g.fillText(b.b, fToX(b.f, w) - 3, gToY(b.g, h) + 4);
    });
}

function initEqDrag() {
    const c = $("#mx-eq");
    let band = null;
    const pos = e => { const r = c.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top, r.width, r.height]; };
    c.addEventListener("pointerdown", e => {
        const [x, y, w, h] = pos(e);
        let best = null, bestD = 30;
        eqBandValues().forEach(b => {
            const d = Math.hypot(fToX(b.f, w) - x, gToY(b.g, h) - y);
            if (d < bestD) { best = b.b; bestD = d; }
        });
        if (best) { band = best; c.setPointerCapture(e.pointerId); }
    });
    c.addEventListener("pointermove", e => {
        if (!band) return;
        const [x, y, w, h] = pos(e);
        const fItem = state.schema[`eq${band}_freq`], gItem = state.schema[`eq${band}_gain`];
        if (fItem) {
            const f = Math.max(fItem.min, Math.min(fItem.max, xToF(Math.max(0, Math.min(w, x)), w)));
            setParam(state.target, `eq${band}_freq`, f); paint(`eq${band}_freq`, f);
        }
        if (gItem) {
            const gv = Math.max(gItem.min, Math.min(gItem.max, yToG(y, h)));
            setParam(state.target, `eq${band}_gain`, gv); paint(`eq${band}_gain`, gv);
        }
    });
    c.addEventListener("pointerup", () => { band = null; });
}

// ------------------------------------------------------ 시작
window.addEventListener("load", () => {
    document.body.classList.toggle("embed", new URLSearchParams(location.search).has("embed"));
    document.querySelectorAll("#mx-views button").forEach(b => { b.onclick = () => showView(b.dataset.view); });
    showView("console");
    renderBusRow();
    renderConsole();
    initFader();
    initEqDrag();
    $("#mx-token-save").onclick = () => {
        localStorage.setItem("hub_token", $("#mx-token").value.trim());
        connect();
    };
    $("#mx-meter-on").onchange = meterLoop;
    window.addEventListener("resize", drawEq);
    setInterval(meterLoop, 5000);
    connect();
    setTimeout(meterLoop, 800);
});
