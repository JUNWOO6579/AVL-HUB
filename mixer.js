// =====================================================================
// AVL HUB 채널 상세 화면
// 서버 메시지: metadata / console_status / fader / mute (기존) + mixer_schema / mixer_param / mixer_meters
// 컨트롤은 콘솔에서 '값이 실제로 돌아온' 파라미터만 보인다 (기종별로 없는 기능은 자동으로 숨김).
// =====================================================================
"use strict";

const state = {
    ws: null,
    banks: [],
    bankId: null,
    target: "ch/1",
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
                    renderBanks(); renderRail();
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
            if (m.target === state.target) applySchema(m);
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

function setConn(on) { const d = $("#mx-conn"); d.className = "dot " + (on ? "on" : "off"); }
function setModel(name) { state.model = name; $("#mx-model").textContent = name; }

// ------------------------------------------------------ 뱅크 / 채널 레일
function renderBanks() {
    const box = $("#mx-banks");
    box.innerHTML = "";
    state.banks.forEach(b => {
        const btn = document.createElement("button");
        btn.textContent = b.name;
        btn.className = b.id === state.bankId ? "on" : "";
        btn.onclick = () => { state.bankId = b.id; renderBanks(); renderRail(); };
        box.appendChild(btn);
    });
}

function currentChannels() {
    const bank = state.banks.find(b => b.id === state.bankId);
    return bank ? bank.channels : [];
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
            if (ch.id === state.target) renderOut();
        };
        rail.appendChild(el);
        updateRail(ch.id);
    });
    send({ type: "mixer_names_get", targets: chans.map(c => c.id) });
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

// ------------------------------------------------------ 선택 채널 상세
function selectTarget(target, force) {
    if (target === state.target && !force) return;
    state.target = target;
    document.querySelectorAll(".rail-strip").forEach(el => el.classList.toggle("sel", el.dataset.target === target));
    $("#mx-chip").textContent = target.replace("ch/", "CH ").replace("dca/", "DCA ").replace("main/1", "MAIN")
        .replace("aux/", "AUX ").replace("bus/", "BUS ").replace("mix/", "MIX ").toUpperCase();
    state.schema = {};
    buildControls([]);
    send({ type: "mixer_strip_get", target });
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
        if (p.group === "eq") drawEq();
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
    state.values[`${target}|${key}`] = value;
    if (key === "name" || key === "mute" || key === "fader") updateRail(target);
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
    if (key.startsWith("eq")) drawEq();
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

function initFader() {
    const fader = $("#mx-fader");
    let dragging = false;
    const setFromEvent = (e) => {
        const r = fader.getBoundingClientRect();
        let v = 1 - (e.clientY - r.top) / r.height;
        v = Math.max(0, Math.min(1, v));
        if (Math.abs(v - 0.75) < 0.012) v = 0.75;  // 0 dB 근처는 살짝 붙게
        setParam(state.target, "fader", v);
        renderOut();
        updateRail(state.target);
    };
    fader.addEventListener("pointerdown", e => { dragging = true; fader.setPointerCapture(e.pointerId); setFromEvent(e); });
    fader.addEventListener("pointermove", e => { if (dragging) setFromEvent(e); });
    fader.addEventListener("pointerup", () => { dragging = false; });
    fader.addEventListener("dblclick", () => { setParam(state.target, "fader", 0.75); renderOut(); });
    $("#mx-mute").onclick = () => {
        const v = !state.values[`${state.target}|mute`];
        setParam(state.target, "mute", v);
        renderOut(); updateRail(state.target);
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
    $("#mx-meter-big").style.height = `${meterPct(state.meters[state.target])}%`;
}

function meterLoop() {
    // 서버는 12초 동안 요청이 없으면 미터 스트림을 멈춘다. 화면이 보일 때만 5초마다 갱신.
    if ($("#mx-meter-on").checked && document.visibilityState === "visible") send({ type: "mixer_meters", on: true });
}

// ------------------------------------------------------ EQ 그래프
const EQ = { fMin: 20, fMax: 20000, gMax: 18, fs: 48000 };

function eqBandValues() {
    const out = [];
    for (let b = 1; b <= 4; b++) {
        const g = state.values[`${state.target}|eq${b}_gain`];
        const f = state.values[`${state.target}|eq${b}_freq`];
        const q = state.values[`${state.target}|eq${b}_q`];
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
        const db = bands.reduce((s, b) => s + peakingDb(f, b), 0);
        const y = gToY(Math.max(-EQ.gMax, Math.min(EQ.gMax, db)), h);
        x === 0 ? g.moveTo(x, y) : g.lineTo(x, y);
    }
    g.strokeStyle = eqOn ? "#ff7700" : "rgba(255,119,0,0.35)"; g.lineWidth = 2.5; g.stroke(); g.lineWidth = 1;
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
