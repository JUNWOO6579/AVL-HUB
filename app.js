let ws;
let currentConsoleBanks = [];
let currentBank = null;
let activePTZCam = 1;
let activePTZPresetMap = {};
let currentServerConfig = {};
let editMacroIndex = null;
let schedules = [];
let editScheduleIdx = null;

// 비디오 스위처 전역 상태
let switcherCatalog = {};
let currentSwitcherConf = { model: "atem_mini", ip: "192.168.219.10" };
let currentActiveSwitcherChannel = 1;
let currentPreviewChannel = null;

const defaultMacros = [
    { name: "전체 순차 켜기", desc: "순차전원 ALL ON / 믹서 준비", power: 1, snap: 1, unmutes: ["ch/1"], ptz_cam: 1, ptz: 1 },
    { name: "설교 / 발언", desc: "강단 마이크 오픈 / 타이트 샷", snap: 2, unmutes: ["ch/1"], mutes: ["ch/2","ch/3"], ptz_cam: 1, ptz: 2, switcher: 2 },
    { name: "찬양 / 밴드", desc: "악기군 오픈 / 와이드 풀샷", snap: 3, unmutes: ["ch/1","ch/2","ch/3","ch/4","ch/5","ch/6","ch/7","ch/8"], ptz_cam: 2, ptz: 3, switcher: 1 },
    { name: "성찬 / 기도", desc: "차분한 조명 / BGM 채널만 오픈", snap: 1, unmutes: ["ch/5"], mutes: ["ch/1","ch/2","ch/3"], ptz_cam: 1, ptz: 4 },
    { name: "영상 상영", desc: "PC 오디오 오픈 / 스위처 PPT", snap: 1, unmutes: ["aux/1","aux/2"], switcher: 4 },
    { name: "전체 순차 끄기", desc: "All Mute / 순차전원 OFF", snap: 1, unmutes: [], mutes: ["ch/1","ch/2","ch/3"], ptz_cam: 1, ptz: 8, power: 0 }
];

let macros = defaultMacros;

// =====================================================================
// 스트림덱 2x3 미니 페이징
// =====================================================================
let currentEditorPage = 0;
let currentSelectedSlot = null;

let deckPages = [
    [
        { title: "전체 켜기", icon: "⚡", macro_idx: 0 },
        { title: "설교/발언", icon: "🎙️", macro_idx: 1 },
        { title: "찬양/밴드", icon: "🎸", macro_idx: 2 },
        { title: "성찬/기도", icon: "🕯️", macro_idx: 3 },
        { title: "영상 상영", icon: "🎬", macro_idx: 4 }
    ]
];

const DAY_NAMES = ["일", "월", "화", "수", "목", "금", "토"];

const CONSOLE_MODELS = {
    // id 는 서버 consoles/__init__.py CONSOLE_REGISTRY 키와 같아야 함. ok:false = 드라이버 없음(안내만 표시)
    "Behringer": [
        { id: "WING", name: "WING / WING Compact / Rack", port: 2223 },
        { id: "X32", name: "X32 Series", port: 10023 },
        { id: "XR18", name: "X Air XR12/16/18", port: 10024 }
    ],
    "Midas": [
        { id: "M32", name: "M32 / M32R / M32C", port: 10023 },
        { id: "MR18", name: "MR12 / MR18", port: 10024 },
        { id: "HD96", name: "Heritage-D 96 (미지원)", port: 0, ok: false },
        { id: "PRO", name: "PRO Series (미지원)", port: 0, ok: false }
    ],
    "Yamaha": [
        { id: "DM3", name: "DM3 / DM3 Standard", port: 49280 },
        { id: "DM7", name: "DM7 / DM7 Compact", port: 49280 },
        { id: "TF", name: "TF Series", port: 49280 },
        { id: "CL_QL", name: "CL / QL Series", port: 49280 },
        { id: "Rivage", name: "RIVAGE PM Series", port: 49280 }
    ],
    "AllenHeath": [
        { id: "dLive", name: "dLive", port: 51325 },
        { id: "Avantis", name: "Avantis", port: 51325 },
        { id: "SQ", name: "SQ-5 / SQ-6 / SQ-7", port: 51325 },
        { id: "Qu", name: "Qu-5 / Qu-6 / Qu-7", port: 51325 },
        { id: "CQ", name: "CQ-12T / 18T / 20B", port: 51325 }
    ],
    "Soundcraft": [
        { id: "Ui", name: "Ui12 / Ui16 / Ui24R", port: 80 },
        { id: "Si", name: "Si Expression / Impact (미지원)", port: 3804, ok: false },
        { id: "Vi", name: "Vi Series (미지원)", port: 3804, ok: false }
    ],
    "DiGiCo": [
        { id: "GENERIC_OSC", name: "SD / Quantum (Generic OSC 설정 필요)", port: 8000 }
    ],
    "PreSonus": [
        { id: "StudioLive", name: "StudioLive Series III (미지원)", port: 53000, ok: false }
    ],
    "Generic": [
        { id: "GENERIC_OSC", name: "Generic OSC (주소 직접 설정)", port: 8000 }
    ]
};

// =====================================================================
// 1. 로그인 인증 및 세션 관리
// =====================================================================
// 로그인 확인은 서버(accounts.py)가 한다. 성공하면 서버가 쿠키를 심고, 웹소켓도 그 쿠키로 통과한다
let authMode = "login";
// 터치 패널·믹서 화면에서 로그인하러 온 경우 끝나고 돌아갈 화면
const AUTH_RETURN_PAGES = ["panel.html", "mixer.html"];

async function authApi(action, body = {}) {
    let res, data;
    try {
        res = await fetch(`/api/auth/${action}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body)
        });
        data = await res.json();
    } catch {
        throw new Error("서버에 연결하지 못했어요. 잠시 뒤 다시 해 주세요.");
    }
    if (!res.ok) throw new Error(data.error || "요청을 처리하지 못했어요.");
    return data;
}

function showAuthError(msg) {
    const el = document.getElementById("login-error");
    el.textContent = msg || "";
    el.style.display = msg ? "block" : "none";
}

function setAuthMode(mode) {
    authMode = mode;
    const signup = mode === "signup";
    document.getElementById("auth-tab-login").classList.toggle("active", !signup);
    document.getElementById("auth-tab-signup").classList.toggle("active", signup);
    document.querySelectorAll(".signup-only").forEach(el => {
        el.style.display = signup ? "" : "none";
        el.querySelectorAll("input").forEach(i => { i.required = signup; });
    });
    document.getElementById("login-pw").autocomplete = signup ? "new-password" : "current-password";
    document.getElementById("login-submit").textContent = signup ? "가입하고 시작하기" : "로그인";
    showAuthError("");
}

// 로그인돼 있으면 화면을 열고 서버에 연결, 아니면 로그인 창을 띄운다
async function checkLoginStatus() {
    const overlay = document.getElementById("login-overlay");
    overlay.style.display = "flex";
    let st;
    try {
        st = await authApi("state");
    } catch (err) {
        showAuthError(err.message);
        setTimeout(checkLoginStatus, 3000);
        return;
    }
    if (st.user) {
        enterHub();
        return;
    }
    setAuthMode(st.has_users ? "login" : "signup");
    document.getElementById("auth-first").style.display = st.has_users ? "none" : "block";
    document.getElementById("login-id").focus();
}

function enterHub() {
    const next = new URLSearchParams(location.search).get("next");
    if (AUTH_RETURN_PAGES.includes(next)) {
        location.replace(next);
        return;
    }
    document.getElementById("login-overlay").style.display = "none";
    switchView("overview");
    connectWS();
}

async function handleLogin(e) {
    e.preventDefault();
    const val = id => document.getElementById(id).value;
    const signup = authMode === "signup";
    if (signup && val("login-pw") !== val("signup-pw2")) {
        showAuthError("두 비밀번호가 달라요.");
        return;
    }
    const btn = document.getElementById("login-submit");
    btn.disabled = true;
    showAuthError("");
    try {
        await authApi(authMode, {
            id: val("login-id"), pw: val("login-pw"),
            ...(signup ? { code: val("signup-code") } : {})
        });
        ["login-pw", "signup-pw2", "signup-code"].forEach(id => { document.getElementById(id).value = ""; });
        enterHub();
    } catch (err) {
        showAuthError(err.message);
    } finally {
        btn.disabled = false;
    }
}

async function handleLogout() {
    if (!confirm("로그아웃 하시겠습니까?")) return;
    try {
        await authApi("logout");
        location.reload();
    } catch (err) {
        alert(err.message);
    }
}

// 하드웨어 설정 화면의 계정 관리
async function loadAccounts(action = "members", body = {}) {
    try {
        const data = await authApi(action, body);
        document.getElementById("acct-code").textContent = data.code;
        const list = document.getElementById("acct-list");
        list.innerHTML = "";
        data.members.forEach(m => {
            const row = document.createElement("div");
            row.className = "acct-row";
            const name = document.createElement("span");
            name.textContent = m.id + (m.id === data.user ? " (나)" : "");
            row.appendChild(name);
            if (m.id !== data.user) {
                const del = document.createElement("button");
                del.className = "fluent-btn";
                del.textContent = "삭제";
                del.onclick = () => {
                    if (confirm(`'${m.id}' 계정을 삭제할까요? 로그인된 기기도 바로 끊깁니다.`)) loadAccounts("remove", { id: m.id });
                };
                row.appendChild(del);
            }
            list.appendChild(row);
        });
    } catch (err) {
        addLog(err.message, "error");
    }
}

function renewJoinCode() {
    if (confirm("가입 코드를 새로 만들까요? 지금 코드로는 더 이상 가입할 수 없습니다.")) loadAccounts("new-code");
}

// =====================================================================
// 2. 사이드바 라우팅
// =====================================================================
function switchView(viewName) {
    document.querySelectorAll('.view-section').forEach(el => el.classList.remove('active'));
    document.querySelectorAll('.nav-item').forEach(el => el.classList.remove('active'));

    const targetView = document.getElementById(`view-${viewName}`);
    if (targetView) targetView.classList.add('active');

    const activeNav = document.querySelector(`.nav-item[data-view="${viewName}"]`);
    if (activeNav) activeNav.classList.add('active');

    if (viewName === 'overview') renderMacros();
    if (viewName === 'scheduler') renderSchedules();
    if (viewName === 'audio') { renderBankTabs(); renderFaders(); }
    if (viewName === 'ptz') { renderPTZCamTabs(); renderPTZPresets(); }
    if (viewName === 'switcher') renderSwitcherChannels();
    if (viewName === 'lighting') renderLightingCues();
    if (viewName === 'deck') renderDeckEditor();
    if (viewName === 'settings') loadAccounts();
}

function goToHome(e) {
    if (e) { e.preventDefault(); e.stopPropagation(); }
    switchView('overview');
}

// =====================================================================
// 3. 씬 매크로 관리 및 실행
// =====================================================================
function renderMacros() {
    const container = document.getElementById("macro-container");
    if (!container) return;
    container.innerHTML = "";

    macros.forEach((m, idx) => {
        const card = document.createElement("div");
        card.className = "macro-card" + (idx === hubStatus.active_macro_idx ? " is-active" : "");
        card.onclick = () => runMacro(idx);
        card.innerHTML = `
            <div class="macro-actions">
                <button class="btn-card-act" onclick="openMacroEdit(event, ${idx})">✎</button>
                <button class="btn-card-act" style="color:var(--accent-red);" onclick="deleteMacro(event, ${idx})">✕</button>
            </div>
            <div class="title">${m.name}</div>
            <div class="desc">${m.desc || ""}</div>
        `;
        container.appendChild(card);
    });

    const addCard = document.createElement("div");
    addCard.className = "add-card";
    addCard.innerHTML = `<div>+ 씬 매크로 추가</div><div style="font-size:11px; font-weight:normal; margin-top:4px;">(새 원클릭 프리셋)</div>`;
    addCard.onclick = () => openNewMacroModal();
    container.appendChild(addCard);
}

function runMacro(idx) {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    const targetMacro = macros[idx];
    ws.send(JSON.stringify({ type: "master_macro", macro: targetMacro, macro_idx: idx }));

    if (targetMacro.ptz) {
        const cam = targetMacro.ptz_cam || 1;
        activePTZPresetMap[cam] = targetMacro.ptz;
        if (activePTZCam === cam) renderPTZPresets();
    }

    if (targetMacro.switcher) {
        currentActiveSwitcherChannel = targetMacro.switcher;
        highlightActiveSwitcherButton(currentActiveSwitcherChannel);
    }
}

function openNewMacroModal() {
    editMacroIndex = null;
    document.getElementById("macro-modal-title").textContent = "새 원클릭 씬 매크로 추가";
    document.getElementById("m-edit-title").value = "";
    document.getElementById("m-edit-desc").value = "";
    document.getElementById("m-edit-power").value = "";
    document.getElementById("m-edit-snap").value = "";
    document.getElementById("m-edit-unmute").value = "";
    document.getElementById("m-edit-mute").value = "";
    fillMacroEditorSelects();
    document.getElementById("m-edit-ptz-cam").value = "1";
    document.getElementById("m-edit-ptz").value = "";
    document.getElementById("m-edit-switcher").value = "";
    document.getElementById("m-edit-lighting").value = "";
    renderChannelChips();
    openModal("macro-edit");
}

function openMacroEdit(e, idx) {
    e.stopPropagation();
    editMacroIndex = idx;
    const m = macros[idx];
    document.getElementById("macro-modal-title").textContent = `씬 매크로 수정 (#${idx+1})`;
    document.getElementById("m-edit-title").value = m.name || "";
    document.getElementById("m-edit-desc").value = m.desc || "";
    document.getElementById("m-edit-power").value = (m.power !== undefined && m.power !== null) ? m.power : "";
    document.getElementById("m-edit-snap").value = m.snap || "";
    document.getElementById("m-edit-unmute").value = (m.unmutes || []).join(",");
    document.getElementById("m-edit-mute").value = (m.mutes || []).join(",");
    fillMacroEditorSelects();
    document.getElementById("m-edit-ptz-cam").value = String(m.ptz_cam || 1);
    document.getElementById("m-edit-ptz").value = m.ptz || "";
    document.getElementById("m-edit-switcher").value = m.switcher ? String(m.switcher) : "";
    document.getElementById("m-edit-lighting").value = (m.lighting !== undefined && m.lighting !== null) ? m.lighting : "";
    renderChannelChips();
    openModal("macro-edit");
}

function deleteMacro(e, idx) {
    e.stopPropagation();
    if (!confirm(`'${macros[idx].name}' 매크로를 삭제하시겠습니까?`)) return;
    macros.splice(idx, 1);
    syncHubData();
    renderMacros();
    renderDeckEditor();
}

function saveMacroEdit() {
    const title = document.getElementById("m-edit-title").value.trim();
    if (!title) return alert("버튼 명칭을 입력해 주세요.");

    const pwrVal = document.getElementById("m-edit-power").value;
    const snapVal = document.getElementById("m-edit-snap").value;
    const ptzCamVal = document.getElementById("m-edit-ptz-cam").value;
    const ptzVal = document.getElementById("m-edit-ptz").value;
    const swVal = document.getElementById("m-edit-switcher").value;
    const lightVal = document.getElementById("m-edit-lighting").value;

    const macroData = {
        name: title,
        desc: document.getElementById("m-edit-desc").value.trim(),
        power: pwrVal !== "" ? parseInt(pwrVal) : null,
        snap: snapVal !== "" ? parseInt(snapVal) : null,
        unmutes: document.getElementById("m-edit-unmute").value.split(",").map(s => s.trim()).filter(Boolean),
        mutes: document.getElementById("m-edit-mute").value.split(",").map(s => s.trim()).filter(Boolean),
        ptz_cam: ptzCamVal !== "" ? parseInt(ptzCamVal) : 1,
        ptz: ptzVal !== "" ? parseInt(ptzVal) : null,
        switcher: swVal !== "" ? parseInt(swVal) : null,
        lighting: lightVal !== "" ? parseFloat(lightVal) : null
    };

    if (editMacroIndex === null) macros.push(macroData);
    else macros[editMacroIndex] = macroData;

    syncHubData();
    renderMacros();
    renderDeckEditor();
    closeModal("macro-edit");
}

function syncHubData() {
    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({
            type: "update_hub_data",
            macros: macros,
            deck_pages: deckPages,
            lighting_cues: lightingCues,
            switcher: currentSwitcherConf
        }));
    }
}

// =====================================================================
// 4. 스케줄러 관리
// =====================================================================
function renderSchedules() {
    const tbody = document.getElementById("schedule-list-body");
    if (!tbody) return;
    tbody.innerHTML = "";

    if (schedules.length === 0) {
        tbody.innerHTML = `<tr><td colspan="6" style="text-align: center; padding: 24px; color: var(--text-muted);">등록된 스케줄이 없습니다. 우측 상단의 버튼을 눌러 추가하세요.</td></tr>`;
        return;
    }

    schedules.forEach((item, idx) => {
        const tr = document.createElement("tr");
        tr.style.borderBottom = "1px solid var(--border)";
        const dayBadges = (item.days || []).map(d => `<span style="display:inline-block; padding: 2px 6px; background: rgba(0,120,212,0.2); border-radius: 4px; font-size: 11px; margin-right: 2px;">${DAY_NAMES[d]}</span>`).join("");
        const macroName = macros[item.macro_idx] ? macros[item.macro_idx].name : "(삭제된 매크로)";

        tr.innerHTML = `
            <td style="padding: 12px 16px;">
                <input type="checkbox" ${item.enabled ? "checked" : ""} onchange="toggleScheduleEnable(${idx}, this.checked)">
            </td>
            <td style="padding: 12px 16px; font-weight: bold;">${item.name}</td>
            <td style="padding: 12px 16px;">${dayBadges || "요일 없음"}</td>
            <td style="padding: 12px 16px; color: var(--accent-orange); font-weight: bold;">${item.time}</td>
            <td style="padding: 12px 16px;">${macroName}</td>
            <td style="padding: 12px 16px; text-align: right;">
                <button class="btn-card-act" onclick="openEditSchedule(${idx})">✎</button>
                <button class="btn-card-act" style="color:var(--accent-red);" onclick="deleteSchedule(${idx})">✕</button>
            </td>
        `;
        tbody.appendChild(tr);
    });
}

function openNewScheduleModal() {
    editScheduleIdx = null;
    document.getElementById("sched-modal-title").textContent = "새 스케줄 등록";
    document.getElementById("sched-name").value = "";
    document.getElementById("sched-time").value = "09:00";
    document.querySelectorAll(".day-btn").forEach(b => b.classList.remove("active"));
    populateScheduleMacroSelect();
    openModal("schedule-edit");
}

function populateScheduleMacroSelect(selectedIdx = 0) {
    const sel = document.getElementById("sched-macro-select");
    if (!sel) return;
    sel.innerHTML = "";
    macros.forEach((m, idx) => {
        const opt = document.createElement("option");
        opt.value = idx;
        opt.textContent = `${idx + 1}. ${m.name}`;
        if (idx === selectedIdx) opt.selected = true;
        sel.appendChild(opt);
    });
}

function openEditSchedule(idx) {
    editScheduleIdx = idx;
    const item = schedules[idx];
    document.getElementById("sched-modal-title").textContent = "스케줄 수정";
    document.getElementById("sched-name").value = item.name;
    document.getElementById("sched-time").value = item.time;

    document.querySelectorAll(".day-btn").forEach(b => {
        const day = parseInt(b.dataset.day);
        if (item.days.includes(day)) b.classList.add("active");
        else b.classList.remove("active");
    });

    populateScheduleMacroSelect(item.macro_idx);
    openModal("schedule-edit");
}

function saveScheduleItem() {
    const name = document.getElementById("sched-name").value.trim();
    const time = document.getElementById("sched-time").value;
    const macro_idx = parseInt(document.getElementById("sched-macro-select").value);

    const days = [];
    document.querySelectorAll(".day-btn.active").forEach(b => {
        days.push(parseInt(b.dataset.day));
    });

    if (!name || !time) return alert("명칭과 시간을 정확히 입력해 주세요.");
    if (days.length === 0) return alert("최소 1개 이상의 요일을 선택해야 합니다.");

    const schedData = {
        name: name,
        time: time,
        days: days,
        macro_idx: macro_idx,
        enabled: true
    };

    if (editScheduleIdx === null) schedules.push(schedData);
    else schedules[editScheduleIdx] = { ...schedules[editScheduleIdx], ...schedData };

    syncSchedulerData();
    renderSchedules();
    closeModal("schedule-edit");
}

function toggleScheduleEnable(idx, isEnabled) {
    schedules[idx].enabled = isEnabled;
    syncSchedulerData();
}

function deleteSchedule(idx) {
    if (!confirm("이 스케줄을 삭제하시겠습니까?")) return;
    schedules.splice(idx, 1);
    syncSchedulerData();
    renderSchedules();
}

function syncSchedulerData() {
    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({
            type: "update_schedules",
            schedules: schedules
        }));
    }
}

document.addEventListener("click", (e) => {
    if (e.target && e.target.classList.contains("day-btn")) {
        e.target.classList.toggle("active");
    }
});

// =====================================================================
// 5. 동적 콘솔 뱅크 및 페이더 렌더러
// =====================================================================
function renderBankTabs() {
    const tabContainer = document.querySelector("#view-audio .bank-tabs");
    if (!tabContainer) return;
    tabContainer.innerHTML = "";

    if (!currentConsoleBanks || currentConsoleBanks.length === 0) return;

    const validIds = currentConsoleBanks.map(b => b.id);
    if (!validIds.includes(currentBank)) {
        currentBank = currentConsoleBanks[0].id;
    }

    currentConsoleBanks.forEach(b => {
        const btn = document.createElement("button");
        btn.className = `bank-btn ${b.id === currentBank ? "active" : ""}`;
        btn.textContent = b.name;
        btn.onclick = () => {
            currentBank = b.id;
            renderBankTabs();
            renderFaders();
        };
        tabContainer.appendChild(btn);
    });
}

function renderFaders() {
    const rack = document.getElementById("fader-rack");
    if (!rack) return;
    rack.innerHTML = "";

    if (!currentConsoleBanks || currentConsoleBanks.length === 0) return;

    const activeBank = currentConsoleBanks.find(b => b.id === currentBank) || currentConsoleBanks[0];
    const channels = activeBank.channels || [];

    rack.style.gridTemplateColumns = `repeat(${Math.max(8, channels.length)}, minmax(75px, 1fr))`;

    channels.forEach(item => {
        const strip = document.createElement("div");
        strip.className = "strip";
        strip.innerHTML = `
            <div class="strip-name">${item.name}</div>
            <button class="btn-mute" data-mute-target="${item.id}" onclick="toggleMuteVal('${item.id}', this)">MUTE</button>
            <div class="fader-box">
                <input type="range" class="slider" data-target="${item.id}" min="0.0" max="1.0" step="0.005" value="0.75"
                       oninput="setFaderVal('${item.id}', this.value)">
            </div>
        `;
        rack.appendChild(strip);
    });
}

// 콘솔 피드백 상태 (target -> 값). 뱅크를 바꿔도 마지막 값을 다시 그린다.
const mixerState = {};

function applyMixerState(onlyType, onlyTarget) {
    Object.entries(mixerState).forEach(([key, value]) => {
        const [type, target] = [key.slice(0, key.indexOf(":")), key.slice(key.indexOf(":") + 1)];
        if (onlyTarget && (type !== onlyType || target !== onlyTarget)) return;
        if (type === "fader") {
            const el = document.querySelector(`.slider[data-target="${target}"]`);
            if (el && document.activeElement !== el) el.value = value;  // 사용자가 잡고 있는 페이더는 건드리지 않음
        } else {
            const btn = document.querySelector(`.btn-mute[data-mute-target="${target}"]`);
            if (btn) btn.classList.toggle("active", Number(value) === 1);
        }
    });
}

function updateConsoleStatus(connected, model) {
    const el = document.getElementById("console-status");
    if (!el) return;
    el.textContent = `${model || "CONSOLE"}: ${connected ? "CONNECTED" : "OFFLINE"}`;
    el.style.color = connected ? "var(--accent-green)" : "var(--accent-red)";
}

function loadSnapshot() {
    const sel = document.getElementById("snap-select");
    if (!sel || !sel.value) return;
    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "recall", action: "direct", num: parseInt(sel.value) }));
    }
}

function navRecall(dir) {
    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "recall", action: dir }));
    }
}

function setFaderVal(target, val) {
    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "fader", target: target, value: parseFloat(val) }));
    }
}

function toggleMuteVal(target, btn) {
    const isMuted = btn.classList.toggle("active");
    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "mute", target: target, value: isMuted ? 1 : 0 }));
    }
}

// =====================================================================
// 6. 스트림덱 2x3 미니 표준 페이징 에디터
// =====================================================================
function changeDeckPreviewPage(delta) {
    const totalPages = Math.max(1, deckPages.length);
    currentEditorPage += delta;
    if (currentEditorPage < 0) currentEditorPage = 0;
    if (currentEditorPage >= totalPages) currentEditorPage = totalPages - 1;
    currentSelectedSlot = 0;
    renderDeckEditor();
}

function renderDeckEditor() {
    const grid = document.getElementById("deck-editor-grid");
    if (!grid) return;
    grid.innerHTML = "";

    const totalPages = Math.max(1, deckPages.length);
    if (currentEditorPage >= totalPages) currentEditorPage = totalPages - 1;
    if (currentEditorPage < 0) currentEditorPage = 0;

    const pageText = `Page ${currentEditorPage + 1} / ${totalPages}`;
    const ind1 = document.getElementById("deck-preview-page-indicator");
    if (ind1) ind1.textContent = pageText;

    const currentItems = deckPages[currentEditorPage] || [];

    // 터치 패널 v2: 6칸 모두 매크로 슬롯 (페이지 이동은 패널에서 스와이프/하단 점)
    for (let slot = 0; slot < 6; slot++) {
        const slotEl = document.createElement("div");
        slotEl.className = "editor-slot";
        const item = currentItems[slot];
        const used = item && item.macro_idx !== undefined && item.macro_idx >= 0;
        if (currentSelectedSlot === slot) slotEl.classList.add("selected");
        if (!used) slotEl.style.opacity = "0.55";

        const hold = used && (item.confirm !== undefined ? item.confirm : (macros[item.macro_idx] || {}).power === 0);
        slotEl.innerHTML = `
            ${used && item.icon && !(/\p{Extended_Pictographic}/u.test(item.icon) && [...item.icon].length <= 4)
                ? `<span class="slot-tag">${escHtml(item.icon)}</span>`
                : `<span class="slot-icon" style="font-size: 26px; margin-bottom: 4px;">${escHtml(used ? (item.icon || '') : '＋')}</span>`}
            <span class="slot-title" style="font-size: 12px; font-weight: bold;">${escHtml(used ? (item.title || '미지정') : '빈 슬롯')}</span>
            ${hold ? '<span style="font-size:10px;color:var(--accent-red);margin-top:2px;">길게 누르기</span>' : ''}
        `;
        slotEl.onclick = () => selectSlotForEdit(slot);
        grid.appendChild(slotEl);
    }

    if (currentSelectedSlot !== null && currentItems[currentSelectedSlot]) {
        loadSlotForm(currentSelectedSlot);
    }
}

function setNavSlot(el, title, icon, clickHandler) {
    el.style.border = "2px dashed #58a6ff";
    el.style.background = "rgba(88, 166, 255, 0.14)";
    el.style.cursor = "pointer";
    el.innerHTML = `
        <span class="slot-icon" style="font-size: 24px; color: #58a6ff; margin-bottom: 4px;">${icon}</span>
        <span class="slot-title" style="font-size: 11px; color: #58a6ff; font-weight: bold;">${title}</span>
    `;
    el.onclick = clickHandler;
}

function addNewDeckPage() {
    const newPage = [];
    deckPages.push(newPage);
    currentEditorPage = deckPages.length - 1;
    currentSelectedSlot = 0;
    renderDeckEditor();
    syncHubData();
}

function deleteCurrentDeckPage() {
    if (deckPages.length <= 1) {
        alert("최소 1개의 기본 페이지는 유지되어야 합니다.");
        return;
    }
    if (!confirm(`현재 페이지 (Page ${currentEditorPage + 1})를 삭제하시겠습니까?`)) return;

    deckPages.splice(currentEditorPage, 1);
    if (currentEditorPage > 0) currentEditorPage--;
    currentSelectedSlot = 0;
    renderDeckEditor();
    syncHubData();
}

function selectSlotForEdit(idx) {
    currentSelectedSlot = idx;
    renderDeckEditor();
    loadSlotForm(idx);
}

function loadSlotForm(idx) {
    const configPanel = document.getElementById("slot-config-panel");
    if (!configPanel) return;
    configPanel.style.display = "block";

    const item = deckPages[currentEditorPage][idx] || { title: "", icon: "", macro_idx: -1 };
    document.getElementById("selected-slot-title").textContent = `[Page ${currentEditorPage + 1}] 슬롯 #${idx + 1} 설정`;
    document.getElementById("slot-input-title").value = item.title || "";
    document.getElementById("slot-input-icon").value = item.icon || "";
    const holdSel = document.getElementById("slot-input-hold");
    if (holdSel) holdSel.value = item.confirm === undefined ? "auto" : (item.confirm ? "1" : "0");

    const sel = document.getElementById("slot-input-action");
    if (sel) {
        sel.innerHTML = `<option value="-1">[미사용 / 비움]</option>`;
        macros.forEach((m, mIdx) => {
            const opt = document.createElement("option");
            opt.value = mIdx;
            opt.textContent = `매크로 #${mIdx + 1}: ${m.name}`;
            if (item.macro_idx === mIdx) opt.selected = true;
            sel.appendChild(opt);
        });
    }
}

function updateSlotPreview() {
    if (currentSelectedSlot === null) return;
    const page = deckPages[currentEditorPage];
    while (page.length <= currentSelectedSlot) page.push({ title: "", icon: "", macro_idx: -1 });
    const item = page[currentSelectedSlot];

    const holdSel = document.getElementById("slot-input-hold");
    if (holdSel) {
        if (holdSel.value === "auto") delete item.confirm;
        else item.confirm = holdSel.value === "1";
    }
    item.title = document.getElementById("slot-input-title").value;
    item.icon = document.getElementById("slot-input-icon").value;
    item.macro_idx = parseInt(document.getElementById("slot-input-action").value);

    renderDeckEditor();
}

function saveDeckLayoutToServer() {
    syncHubData();
    alert("터치패널로 페이지 레이아웃이 전송되었습니다!");
}

// =====================================================================
// 7. PTZ 카메라 제어 로직
// =====================================================================
function renderPTZCamTabs() {
    const tabContainer = document.getElementById("ptz-cam-tabs");
    if (!tabContainer) return;
    tabContainer.innerHTML = "";

    if (!currentServerConfig.PTZ_CAMERAS || Object.keys(currentServerConfig.PTZ_CAMERAS).length === 0) {
        currentServerConfig.PTZ_CAMERAS = {
            "1": { name: "CAM 1", ip: "192.168.219.131", port: 52381 },
            "2": { name: "CAM 2", ip: "192.168.219.132", port: 52381 },
            "3": { name: "CAM 3", ip: "192.168.219.133", port: 52381 },
            "4": { name: "CAM 4", ip: "192.168.219.134", port: 52381 }
        };
    }

    const camKeys = Object.keys(currentServerConfig.PTZ_CAMERAS).sort((a, b) => parseInt(a) - parseInt(b));
    if (!camKeys.includes(String(activePTZCam)) && camKeys.length > 0) activePTZCam = parseInt(camKeys[0]);

    camKeys.forEach((key) => {
        const camNum = parseInt(key);
        const camData = currentServerConfig.PTZ_CAMERAS[key] || {};
        const displayName = camData.name ? `${camNum}. ${camData.name}` : `CAMERA ${camNum}`;

        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `bank-btn ${camNum === activePTZCam ? "active" : ""}`;
        btn.textContent = displayName;
        btn.onclick = (e) => {
            e.preventDefault();
            selectPTZCam(camNum);
        };
        tabContainer.appendChild(btn);
    });

    updatePTZCamConfigPanel();
}

function selectPTZCam(camNum) {
    activePTZCam = parseInt(camNum);
    _showPTZCheck("");
    renderPTZCamTabs();
    renderPTZPresets();
}

function updatePTZCamConfigPanel() {
    const cameras = currentServerConfig.PTZ_CAMERAS || {};
    const camData = cameras[String(activePTZCam)] || { name: `CAM ${activePTZCam}`, ip: "", port: 52381 };

    const label = document.getElementById("current-cam-label");
    const nameInput = document.getElementById("ptz-target-name");
    const ipInput = document.getElementById("ptz-target-ip");
    const portInput = document.getElementById("ptz-target-port");

    if (label) label.textContent = `CAM ${activePTZCam} 설정`;
    if (nameInput) nameInput.value = camData.name || `CAM ${activePTZCam}`;
    if (ipInput) ipInput.value = camData.ip || "";
    if (portInput) portInput.value = camData.port || 52381;
    const protoSel = document.getElementById("ptz-target-proto");
    if (protoSel) protoSel.value = camData.proto || "raw";
}

function savePTZCamConfig() {
    const nameInput = document.getElementById("ptz-target-name");
    const ipInput = document.getElementById("ptz-target-ip");
    const portInput = document.getElementById("ptz-target-port");
    if (!nameInput || !ipInput || !portInput) return;

    if (!currentServerConfig.PTZ_CAMERAS) currentServerConfig.PTZ_CAMERAS = {};
    if (!currentServerConfig.PTZ_CAMERAS[String(activePTZCam)]) currentServerConfig.PTZ_CAMERAS[String(activePTZCam)] = {};

    currentServerConfig.PTZ_CAMERAS[String(activePTZCam)].name = nameInput.value.trim();
    currentServerConfig.PTZ_CAMERAS[String(activePTZCam)].ip = ipInput.value.trim();
    currentServerConfig.PTZ_CAMERAS[String(activePTZCam)].port = parseInt(portInput.value) || 52381;
    const protoSel = document.getElementById("ptz-target-proto");
    if (protoSel) currentServerConfig.PTZ_CAMERAS[String(activePTZCam)].proto = protoSel.value;

    renderPTZCamTabs();
    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "apply_config", config: { PTZ_CAMERAS: currentServerConfig.PTZ_CAMERAS } }));
    }
}

// 연결 확인: 읽기 전용 질의로 맞는 포트/전송 방식을 찾아 입력 칸에 채운다 (저장은 사용자가 누름)
let ptzCheckTimer = null;

function _showPTZCheck(text, color) {
    const el = document.getElementById("ptz-check-result");
    if (!el) return;
    el.style.display = text ? "block" : "none";
    el.style.color = color || "var(--text-muted)";
    el.textContent = text;
}

function _endPTZCheck() {
    clearTimeout(ptzCheckTimer);
    const btn = document.getElementById("ptz-check-btn");
    if (btn) btn.disabled = false;
}

function checkPTZCam() {
    const ip = document.getElementById("ptz-target-ip").value.trim();
    if (!ip) return _showPTZCheck("카메라 IP 를 먼저 입력해 주세요.", "var(--accent-orange)");
    if (!ws || ws.readyState !== WebSocket.OPEN) return _showPTZCheck("허브 서버에 연결되어 있지 않아요.", "var(--accent-red)");
    document.getElementById("ptz-check-btn").disabled = true;
    _showPTZCheck(`${ip} 확인 중...`);
    ws.send(JSON.stringify({
        type: "ptz_check", cam: activePTZCam, ip,
        port: document.getElementById("ptz-target-port").value,
        proto: document.getElementById("ptz-target-proto").value
    }));
    clearTimeout(ptzCheckTimer);
    ptzCheckTimer = setTimeout(() => {
        _endPTZCheck();
        _showPTZCheck("허브 서버가 답하지 않아요. 다시 시도해 주세요.", "var(--accent-red)");
    }, 10000);
}

function renderPTZCheckResult(data) {
    _endPTZCheck();
    // 확인하는 사이 다른 카메라로 바꿨거나 IP 를 고쳤으면 엉뚱한 칸에 채우지 않는다
    if (data.cam !== activePTZCam || data.ip !== document.getElementById("ptz-target-ip").value.trim()) {
        return _showPTZCheck("확인하는 동안 카메라나 IP 칸이 바뀌었어요. 다시 눌러 주세요.", "var(--accent-orange)");
    }
    if (!data.ok) return _showPTZCheck(data.message, "var(--accent-orange)");

    const portInput = document.getElementById("ptz-target-port");
    const protoSel = document.getElementById("ptz-target-proto");
    portInput.value = data.port;
    protoSel.value = data.proto;
    const saved = (currentServerConfig.PTZ_CAMERAS || {})[String(activePTZCam)] || {};
    const same = saved.ip === data.ip && Number(saved.port) === data.port && (saved.proto || "raw") === data.proto;
    if (!same) { _flashInput(portInput); _flashInput(protoSel); }
    _showPTZCheck(`✔ ${data.message}${same ? "" : " '카메라 설정 저장'을 눌러 주세요."}`, "var(--accent-green)");
}

function addNewPTZCam() {
    if (!currentServerConfig.PTZ_CAMERAS) currentServerConfig.PTZ_CAMERAS = {};
    const camKeys = Object.keys(currentServerConfig.PTZ_CAMERAS).map(k => parseInt(k));
    const nextNum = camKeys.length > 0 ? Math.max(...camKeys) + 1 : 1;

    currentServerConfig.PTZ_CAMERAS[String(nextNum)] = {
        name: `CAM ${nextNum}`,
        ip: `192.168.219.${130 + nextNum}`,
        port: 52381
    };

    activePTZCam = nextNum;
    renderPTZCamTabs();
    renderPTZPresets();
}

function removeActivePTZCam() {
    if (!currentServerConfig.PTZ_CAMERAS) return;
    const camKeys = Object.keys(currentServerConfig.PTZ_CAMERAS);
    if (camKeys.length <= 1) return alert("최소 1대의 카메라는 유지되어야 합니다.");
    if (!confirm(`CAMERA ${activePTZCam}을(를) 삭제하시겠습니까?`)) return;

    delete currentServerConfig.PTZ_CAMERAS[String(activePTZCam)];
    activePTZCam = parseInt(Object.keys(currentServerConfig.PTZ_CAMERAS)[0]);
    renderPTZCamTabs();
    renderPTZPresets();
}

function renderPTZPresets() {
    const grid = document.getElementById("ptz-preset-grid");
    if (!grid) return;
    grid.innerHTML = "";

    const activePreset = activePTZPresetMap[activePTZCam] || 1;

    for (let i = 1; i <= 16; i++) {
        const btn = document.createElement("button");
        const isActive = (i === activePreset);
        btn.className = "fluent-btn";
        btn.style.cssText = `
            height: 48px; font-size: 13px; font-weight: bold; 
            display: flex; flex-direction: column; align-items: center; justify-content: center;
            background: ${isActive ? "var(--accent-orange)" : "var(--bg-surface)"};
            color: ${isActive ? "#000" : "var(--text-main)"};
            border: 1px solid ${isActive ? "var(--accent-orange)" : "var(--border)"};
            cursor: pointer;
        `;
        btn.innerHTML = `<span>P${i}</span><span style="font-size: 10px; opacity: 0.7;">프리셋 ${i}</span>`;
        const storeMode = document.getElementById("ptz-store-mode")?.checked;
        if (storeMode) btn.classList.add("ptz-preset-store");
        btn.onclick = () => {
            if (storeMode) {
                if (!confirm(`CAM ${activePTZCam}의 현재 위치를 프리셋 ${i}번에 덮어쓸까요?`)) return;
                if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "ptz_store", cam: activePTZCam, preset: i }));
                document.getElementById("ptz-store-mode").checked = false;
                renderPTZPresets();
                return;
            }
            activePTZPresetMap[activePTZCam] = i;
            renderPTZPresets();
            if (ws && ws.readyState === WebSocket.OPEN) {
                ws.send(JSON.stringify({ type: "ptz", cam: activePTZCam, preset: i }));
            }
        };
        grid.appendChild(btn);
    }
}

// =====================================================================
// 8. 비디오 스위처 카탈로그, 동적 채널 렌더링 및 하드웨어 설정
// =====================================================================
function renderSwitcherCatalogSelect(catalog, selectedModel) {
    const sel = document.getElementById("cfg-switcher-model");
    if (!sel) return;
    sel.innerHTML = "";

    const groups = {};
    for (const [key, item] of Object.entries(catalog)) {
        const brand = item.brand || "기타";
        if (!groups[brand]) groups[brand] = [];
        groups[brand].push({ key, ...item });
    }

    for (const [brand, items] of Object.entries(groups)) {
        const optgroup = document.createElement("optgroup");
        optgroup.label = brand;
        items.forEach(it => {
            const opt = document.createElement("option");
            opt.value = it.key;
            opt.textContent = `${it.name} (${it.channels}채널)`;
            if (it.key === selectedModel) opt.selected = true;
            optgroup.appendChild(opt);
        });
        sel.appendChild(optgroup);
    }
}

function renderSwitcherChannels() {
    const grid = document.getElementById("switcherChannelGrid");
    const nameLabel = document.getElementById("current-switcher-name");
    if (!grid) return;

    const modelKey = currentSwitcherConf.model || "atem_mini";
    const info = switcherCatalog[modelKey] || { name: "Blackmagic ATEM Mini", channels: 4 };

    if (nameLabel) {
        nameLabel.textContent = `현재 기종: ${info.name} (${info.channels}채널)`;
    }

    grid.innerHTML = "";
    for (let ch = 1; ch <= info.channels; ch++) {
        const btn = document.createElement("button");
        btn.className = "switcher-btn" + (ch === currentActiveSwitcherChannel ? " active" : "") + (ch === currentPreviewChannel ? " pvw" : "");
        btn.id = `btn-cam-${ch}`;
        btn.innerHTML = `<div>CAM ${ch}</div><span class="badge">${ch === currentActiveSwitcherChannel ? "PGM · " : ch === currentPreviewChannel ? "PVW · " : ""}INPUT ${ch}</span>`;
        btn.onclick = () => triggerSwitcherCut(ch);
        grid.appendChild(btn);
    }
}

function triggerSwitcherCut(ch) {
    currentActiveSwitcherChannel = ch;
    highlightActiveSwitcherButton(ch);

    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "switcher", channel: ch }));
    }
}

function highlightActiveSwitcherButton(ch) {
    document.querySelectorAll(".switcher-btn").forEach(b => b.classList.remove("active"));
    const activeBtn = document.getElementById(`btn-cam-${ch}`);
    if (activeBtn) activeBtn.classList.add("active");
}

function onSwitcherModelChange() {
    const sel = document.getElementById("cfg-switcher-model");
    if (!sel) return;
    currentSwitcherConf.model = sel.value;
    renderSwitcherChannels();
}

function updateSwitcherStatus(isConnected) {
    const ind = document.getElementById("switcherStatusIndicator");
    if (!ind) return;
    if (isConnected) {
        ind.textContent = "● 정상 연결됨";
        ind.style.borderColor = "var(--accent-green)";
        ind.style.color = "var(--accent-green)";
    } else {
        ind.textContent = "● 연결 끊김 / 대기";
        ind.style.borderColor = "var(--accent-red)";
        ind.style.color = "var(--accent-red)";
    }
}

function sendPower(ch, state) {
    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "power", channel: ch, state: state }));
    }
}

function onBrandChange() {
    const brand = document.getElementById("cfg-brand").value;
    const modelSelect = document.getElementById("cfg-model");
    if (!modelSelect) return;
    modelSelect.innerHTML = "";
    (CONSOLE_MODELS[brand] || []).forEach(m => {
        const opt = document.createElement("option");
        opt.value = m.id;
        opt.dataset.port = m.port;
        const ok = m.ok !== false && supportedConsoles.includes(m.id);
        opt.textContent = ok ? `${m.name}  ✓ 지원` : `${m.name}  (드라이버 준비 중)`;
        if (!ok) opt.className = "opt-unsupported";
        modelSelect.appendChild(opt);
    });
    onModelChange();
}

function onModelChange() {
    const modelSelect = document.getElementById("cfg-model");
    if (!modelSelect) return;
    const selectedOpt = modelSelect.options[modelSelect.selectedIndex];
    if (selectedOpt && selectedOpt.dataset.port) {
        const portInput = document.getElementById("cfg-audio-port");
        if (portInput) portInput.value = selectedOpt.dataset.port;
    }
}

function saveConfig() {
    const switcherModel = document.getElementById("cfg-switcher-model") ? document.getElementById("cfg-switcher-model").value : currentSwitcherConf.model;
    const switcherIp = document.getElementById("cfg-switcher-ip") ? document.getElementById("cfg-switcher-ip").value.trim() : currentSwitcherConf.ip;

    currentSwitcherConf.model = switcherModel;
    currentSwitcherConf.ip = switcherIp;

    const conf = {
        AUDIO_BRAND: document.getElementById("cfg-brand").value,
        AUDIO_TYPE: document.getElementById("cfg-model").value,
        AUDIO_IP: document.getElementById("cfg-audio-ip").value,
        AUDIO_PORT: parseInt(document.getElementById("cfg-audio-port").value),
        SWITCHER_MODEL: switcherModel,
        SWITCHER_IP: switcherIp,
        POWER_IP: document.getElementById("cfg-power-ip") ? document.getElementById("cfg-power-ip").value : "",
        LIGHT_IP: document.getElementById("cfg-light-ip") ? document.getElementById("cfg-light-ip").value.trim() : "",
        LIGHT_PORT: parseInt(document.getElementById("cfg-light-port") ? document.getElementById("cfg-light-port").value : "8000") || 8000
    };

    openModal("sync-loading");

    if (ws && ws.readyState === WebSocket.OPEN) {
        // 서버 환경설정 갱신 및 hub_config.json 스위처 저장
        ws.send(JSON.stringify({ type: "apply_config", config: conf }));
        ws.send(JSON.stringify({
            type: "update_hub_data",
            macros: macros,
            deck_pages: deckPages,
            lighting_cues: lightingCues,
            switcher: currentSwitcherConf
        }));
    }
    renderSwitcherChannels();
}

function openModal(name) {
    const el = document.getElementById(`modal-${name}`);
    if (el) el.classList.add("open");
}

function closeModal(name) {
    const el = document.getElementById(`modal-${name}`);
    if (el) el.classList.remove("open");
}

// =====================================================================
// 장비 IP 자동 검색 (서버가 네트워크를 훑어 장비 목록을 돌려줌)
// =====================================================================
let discoveryMode = null;      // "ptz" 이면 PTZ 카메라 화면에서 연 것
let discoveryDevices = [];
let discoveryRunning = false;

const DISC_TARGETS = [
    { id: "audio", label: "음향 콘솔" },
    { id: "switcher", label: "비디오 스위처" },
    { id: "ptz", label: "PTZ 카메라" },
    { id: "light", label: "조명 콘솔" },
    { id: "power", label: "순차전원" }
];

function _escHtml(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function _discDefaultTarget(d) {
    if (discoveryMode === "ptz") return "ptz";
    return { mixer: "audio", switcher: "switcher", ptz: "ptz", lighting: "light", streaming: "switcher", video: "switcher", recorder: "switcher" }[d.kind] || "audio";
}

function openDiscovery(mode) {
    discoveryMode = mode || null;
    openModal("discovery");
    if (!discoveryRunning) startDiscovery();
}

function startDiscovery() {
    const status = document.getElementById("disc-status");
    if (!ws || ws.readyState !== WebSocket.OPEN) {
        if (status) status.textContent = "서버와 연결되어 있지 않아요. 잠시 후 다시 시도해 주세요.";
        return;
    }
    discoveryRunning = true;
    const btn = document.getElementById("disc-rescan");
    if (btn) btn.disabled = true;
    if (status) status.innerHTML = "⏳ 네트워크에서 장비를 찾는 중... (5~10초)";
    document.getElementById("disc-list").innerHTML = "";
    ws.send(JSON.stringify({ type: "discover_devices" }));
}

function renderDiscoveryResult(data) {
    discoveryRunning = false;
    const btn = document.getElementById("disc-rescan");
    if (btn) btn.disabled = false;
    const status = document.getElementById("disc-status");
    const list = document.getElementById("disc-list");
    if (!list) return;

    if (!data.ok) {
        if (status) status.textContent = data.error || "검색에 실패했어요.";
        return;
    }
    discoveryDevices = data.devices || [];
    const nets = (data.networks || []).join(", ");
    if (status) status.innerHTML = `✔ ${discoveryDevices.length}대 발견 <span style="color: var(--text-muted); font-size: 11px;">(허브 주소: ${_escHtml(nets)}, ${data.seconds}초)</span>`;
    addLog(`장비 찾기: ${discoveryDevices.length}대 발견`, "info");

    if (!discoveryDevices.length) {
        list.innerHTML = `<div class="disc-empty">찾은 장비가 없어요.<br>
            · 장비 전원이 켜져 있는지, 허브와 같은 공유기/스위치에 랜선이 꽂혀 있는지 확인해 주세요.<br>
            · 장비 화면의 네트워크 설정 메뉴에서 IP 를 직접 확인할 수도 있어요.</div>`;
        return;
    }

    list.innerHTML = "";
    discoveryDevices.forEach((d, i) => {
        const row = document.createElement("div");
        row.className = "disc-row" + (d.weak ? " weak" : "");
        const title = [d.vendor, d.model].filter(Boolean).join(" ");
        const name = d.name && d.name !== d.model ? ` · ${d.name}` : "";
        const target = _discDefaultTarget(d);
        const opts = DISC_TARGETS.map(t => `<option value="${t.id}"${t.id === target ? " selected" : ""}>${t.label}</option>`).join("");
        row.innerHTML = `
            <div class="disc-kind">${_escHtml(d.kind_label || d.kind)}</div>
            <div class="disc-ip">${_escHtml(d.ip)}</div>
            <div class="disc-info">
                <div>${_escHtml(title || "이름 모름")}${_escHtml(name)}</div>
                <div class="via">찾은 방법: ${_escHtml(d.via)}${d.mac ? " · MAC " + _escHtml(d.mac) : ""}</div>
            </div>
            <select id="disc-target-${i}">${opts}</select>
            <button class="fluent-btn primary" onclick="applyDiscovered(${i})">넣기</button>`;
        list.appendChild(row);
    });
}

function _flashInput(el) {
    if (!el) return;
    el.style.transition = "box-shadow 0.3s";
    el.style.boxShadow = "0 0 0 2px var(--accent-orange)";
    setTimeout(() => { el.style.boxShadow = ""; }, 2000);
}

function applyDiscovered(i) {
    const d = discoveryDevices[i];
    const sel = document.getElementById(`disc-target-${i}`);
    if (!d || !sel) return;
    const target = sel.value;

    if (target === "ptz") {
        closeModal("discovery");
        switchView("ptz");
        const ipInput = document.getElementById("ptz-target-ip");
        const portInput = document.getElementById("ptz-target-port");
        if (ipInput) ipInput.value = d.ip;
        if (portInput && (d.ports || []).includes(52381)) portInput.value = 52381;
        _flashInput(ipInput);
        addLog(`CAM ${activePTZCam} IP 에 ${d.ip} 입력됨 → '카메라 설정 저장'을 눌러 주세요`, "info");
        return;
    }

    const fieldId = { audio: "cfg-audio-ip", switcher: "cfg-switcher-ip", light: "cfg-light-ip", power: "cfg-power-ip" }[target];
    const input = document.getElementById(fieldId);
    if (input) input.value = d.ip;

    // 기종까지 알아낸 믹서는 제조사/기종 선택도 맞춰 준다
    if (target === "audio" && d.brand && d.console_type) {
        const brandSel = document.getElementById("cfg-brand");
        if (brandSel && CONSOLE_MODELS[d.brand]) {
            brandSel.value = d.brand;
            onBrandChange();
            const modelSel = document.getElementById("cfg-model");
            if (modelSel && CONSOLE_MODELS[d.brand].some(m => m.id === d.console_type)) {
                modelSel.value = d.console_type;
                onModelChange();
            }
        }
    }

    closeModal("discovery");
    switchView("settings");
    _flashInput(input);
    const label = (DISC_TARGETS.find(t => t.id === target) || {}).label || "";
    addLog(`${label} IP 에 ${d.ip} 입력됨 → '설정 저장 및 연결 적용'을 눌러 주세요`, "info");
}

// =====================================================================
// 9. WebSocket 연결 및 데이터 동기화
// =====================================================================
// =====================================================================
// 자연어 명령 (미리보기 -> 실행)
// =====================================================================
let currentNLPlanId = null;

function escapeHtml(str) {
    return String(str ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function previewNL() {
    const input = document.getElementById("nl-input");
    const text = input ? input.value.trim() : "";
    if (!text || !ws || ws.readyState !== WebSocket.OPEN) return;
    currentNLPlanId = null;
    const box = document.getElementById("nl-plan");
    box.style.display = "block";
    box.innerHTML = `<div class="nl-meta">해석 중...</div>`;
    ws.send(JSON.stringify({ type: "nl_preview", text: text }));
}

function renderNLPlan(plan) {
    const box = document.getElementById("nl-plan");
    if (!box) return;
    currentNLPlanId = plan.plan_id || null;
    const srcLabel = plan.source === "llm" ? "LLM 해석" : "규칙 해석";
    let html = `<div class="nl-meta">"${escapeHtml(plan.text)}" · ${srcLabel} · 아직 장비에 보내지 않았어요</div>`;
    if (plan.steps && plan.steps.length) {
        html += `<ol>${plan.steps.map(s => `<li>${escapeHtml(s)}</li>`).join("")}</ol>`;
    }
    if (plan.clarify) html += `<div class="nl-clarify">❓ ${escapeHtml(plan.clarify)}</div>`;
    (plan.errors || []).forEach(e => { html += `<div class="nl-err">⚠ ${escapeHtml(e)}</div>`; });
    html += `<div class="nl-actions">`;
    if (currentNLPlanId) html += `<button class="fluent-btn primary" onclick="executeNL()">실행</button>`;
    html += `<button class="fluent-btn" onclick="cancelNL()">${currentNLPlanId ? "취소" : "닫기"}</button></div>`;
    box.innerHTML = html;
}

function executeNL() {
    if (!currentNLPlanId || !ws || ws.readyState !== WebSocket.OPEN) return;
    ws.send(JSON.stringify({ type: "nl_execute", plan_id: currentNLPlanId }));
    currentNLPlanId = null;
    const btns = document.querySelector("#nl-plan .nl-actions");
    if (btns) btns.innerHTML = `<span class="nl-meta">실행 중...</span>`;
}

function renderNLResult(res) {
    const btns = document.querySelector("#nl-plan .nl-actions");
    if (!btns) return;
    if (res.ok) {
        btns.innerHTML = `<span class="nl-done">✔ ${res.executed.length}개 동작 실행 완료</span>
            <button class="fluent-btn" onclick="cancelNL()">닫기</button>`;
        const input = document.getElementById("nl-input");
        if (input) input.value = "";
    } else {
        btns.innerHTML = `<span class="nl-err">⚠ ${escapeHtml(res.error)}</span>
            <button class="fluent-btn" onclick="cancelNL()">닫기</button>`;
    }
}

function cancelNL() {
    currentNLPlanId = null;
    const box = document.getElementById("nl-plan");
    if (box) { box.style.display = "none"; box.innerHTML = ""; }
}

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

function connectWS() {
    if (ws && ws.readyState <= WebSocket.OPEN) return;   // 이미 연결 중
    const wsHost = window.location.hostname || '127.0.0.1';
    ws = new WebSocket(buildWsUrl(wsHost));

    ws.onopen = () => {
        const act = document.getElementById("active-info");
        if (act) { act.textContent = "ACTIVE: CONNECTED"; act.style.color = "var(--accent-green)"; }
        setHubLink(true);
        addLog("서버 연결됨", "info");
    };

    ws.onmessage = (e) => {
        try {
            const data = JSON.parse(e.data);

            if (data.type === "hub_sync" || data.type === "macro_list") {
                if (data.macros && data.macros.length > 0) macros = data.macros;
                if (data.deck_pages && Array.isArray(data.deck_pages)) deckPages = data.deck_pages;
                if (data.schedules) schedules = data.schedules;
                if (Array.isArray(data.lighting_cues)) { lightingCues = data.lighting_cues; renderLightingCues(); }

                // 스위처 카탈로그 정보 수신
                if (data.switcher_catalog) {
                    switcherCatalog = data.switcher_catalog;
                }

                // 현재 저장된 스위처 설정 수신
                if (data.switcher) {
                    currentSwitcherConf = data.switcher;
                    const swIpInput = document.getElementById("cfg-switcher-ip");
                    if (swIpInput) swIpInput.value = currentSwitcherConf.ip || "";
                }

                renderSwitcherCatalogSelect(switcherCatalog, currentSwitcherConf.model || "atem_mini");
                renderSwitcherChannels();
                renderMacros();
                renderSchedules();
                renderDeckEditor();
            }
            else if (data.type === "sys_config") {
                currentServerConfig = data.config || {};
                if (Array.isArray(currentServerConfig.SUPPORTED_CONSOLES)) supportedConsoles = currentServerConfig.SUPPORTED_CONSOLES;
                applyConfigToSettingsForm(currentServerConfig);
                renderPTZCamTabs();

                if (currentServerConfig.SWITCHER_MODEL) {
                    currentSwitcherConf.model = currentServerConfig.SWITCHER_MODEL;
                }
                if (currentServerConfig.SWITCHER_IP) {
                    currentSwitcherConf.ip = currentServerConfig.SWITCHER_IP;
                    const swIpInput = document.getElementById("cfg-switcher-ip");
                    if (swIpInput) swIpInput.value = currentServerConfig.SWITCHER_IP;
                }

                updateSwitcherStatus(Boolean(currentServerConfig.SWITCHER_CONNECTED));
                renderSwitcherCatalogSelect(switcherCatalog, currentSwitcherConf.model);
                renderSwitcherChannels();
            }
            else if (data.type === "metadata") {
                if (Array.isArray(data.snapshots)) {
                    consoleSnapshots = data.snapshots;
                    renderSnapshotSelect(data.current_idx);
                }
                if (data.banks && data.banks.length > 0) {
                    const bankIds = data.banks.map(b => b.id).join(",");
                    const prevIds = (currentConsoleBanks || []).map(b => b.id).join(",");
                    currentConsoleBanks = data.banks;
                    // 같은 콘솔의 재전송이면 보고 있던 뱅크 유지
                    if (bankIds !== prevIds || !data.banks.find(b => b.id === currentBank)) currentBank = data.banks[0].id;
                    renderBankTabs();
                    renderFaders();
                    applyMixerState();
                }
                if (typeof data.connected === "boolean") updateConsoleStatus(data.connected, data.model);
            }
            else if (data.type === "fader" || data.type === "mute") {
                // 콘솔 쪽에서 바뀐 값 (피드백)
                mixerState[`${data.type}:${data.target}`] = data.value;
                applyMixerState(data.type, data.target);
            }
            else if (data.type === "status_update") {
                if (data.current_idx != null) renderSnapshotSelect(data.current_idx);
                if (data.current_name) addLog(`🎚 콘솔 스냅샷: ${data.current_name}`, "info");
            }
            else if (data.type === "console_status") {
                updateConsoleStatus(data.connected, data.model);
            }
            else if (data.type === "nl_plan") {
                renderNLPlan(data);
            }
            else if (data.type === "nl_result") {
                renderNLResult(data);
            }
            else if (data.type === "discovery_result") {
                renderDiscoveryResult(data);
            }
            else if (data.type === "ptz_check_result") {
                renderPTZCheckResult(data);
            }
            else if (data.type === "sync_complete") {
                closeModal("sync-loading");
            }
            else if (data.type === "device_status") {
                onDeviceStatus(data);
            }
            else if (data.type === "macro_state") {
                if (data.state === "running") addLog(`▶ 실행: ${data.name}`, "info");
            }
            else if (data.type === "system" && data.log) {
                addLog(data.log, data.level || "info");
            }
        } catch (err) {
            console.error("WS Parse Error:", err);
        }
    };

    ws.onclose = (e) => {
        const act = document.getElementById("active-info");
        if (act) { act.textContent = "ACTIVE: RECONNECTING..."; act.style.color = "var(--accent-red)"; }
        setHubLink(false);
        updateSwitcherStatus(false);
        // 로그아웃됐거나 계정이 지워졌으면 다시 로그인 창으로
        if (e.code === 4401) checkLoginStatus();
        else setTimeout(connectWS, 2000);
    };
}

window.addEventListener("DOMContentLoaded", () => {
    onBrandChange();
    renderMacros();
    renderPTZCamTabs();
    renderPTZPresets();
    renderDeckEditor();
    checkLoginStatus();
});

// =====================================================================
// 10. 공통 상태바 / 실행 로그 (server.py device_status, system 메시지)
// =====================================================================
let hubStatus = {};
const LOG_MAX = 80;

function escHtml(v) {
    return String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function setHubLink(isOnline) {
    const el = document.getElementById("hub-link");
    if (!el) return;
    el.className = "hub-chip " + (isOnline ? "ok" : "bad");
    el.innerHTML = `<span class="dot"></span>${isOnline ? "서버 연결됨" : "서버 재연결 중"}`;
    if (!isOnline) {
        const chips = document.getElementById("hub-devices");
        if (chips) chips.innerHTML = "";
    }
}

function onDeviceStatus(st) {
    const prevActive = hubStatus.active_macro_idx;
    hubStatus = st;
    const devs = st.devices || {};
    const order = [["console", "음향"], ["switcher", "영상"], ["ptz", "카메라"], ["light", "조명"], ["power", "전원"]];
    const chips = document.getElementById("hub-devices");
    if (chips) {
        chips.innerHTML = order.map(([k, label]) => {
            const d = devs[k];
            if (!d) return "";
            const cls = d.ok === true ? "ok" : d.ok === false ? "bad" : "";
            let extra = ["console", "switcher", "ptz"].includes(k) && d.label ? ` <b>${escHtml(d.label)}</b>` : "";
            if (k === "switcher" && d.pgm) extra += ` <b class="pgm">PGM ${escHtml(d.pgm)}</b>`;
            const title = d.ip ? `${label} ${d.ip} : ${d.ok === true ? "정상" : d.ok === false ? "응답 없음" : "확인 불가"}` : label;
            return `<span class="hub-chip ${cls}" title="${escHtml(title)}"><span class="dot"></span>${label}${extra}</span>`;
        }).join("");
    }
    const scene = document.getElementById("hub-scene");
    if (scene) scene.innerHTML = `현재 씬 <b>${escHtml(st.active_macro_name || "-")}</b>`;

    const sw = devs.switcher || {};
    let swChanged = false;
    if (sw.pgm && sw.pgm !== currentActiveSwitcherChannel) { currentActiveSwitcherChannel = sw.pgm; swChanged = true; }
    if ((sw.pvw || null) !== currentPreviewChannel) { currentPreviewChannel = sw.pvw || null; swChanged = true; }
    if (swChanged) renderSwitcherChannels();
    updateSwitcherStatus(Boolean(sw.ok));

    if (prevActive !== st.active_macro_idx) renderMacros();

    const light = devs.light || {};
    if (light.cue !== undefined && light.cue !== currentLightCue) {
        currentLightCue = light.cue;
        renderLightingCues();
    }
}

function addLog(text, level = "info") {
    const list = document.getElementById("hub-log-list");
    if (!list) return;
    const d = new Date();
    const t = [d.getHours(), d.getMinutes(), d.getSeconds()].map(n => String(n).padStart(2, "0")).join(":");
    const row = document.createElement("div");
    row.className = `log-row ${level}`;
    row.innerHTML = `<span class="log-time">${t}</span><span>${escHtml(text)}</span>`;
    list.prepend(row);
    while (list.children.length > LOG_MAX) list.lastChild.remove();

    const last = document.getElementById("hub-log-last");
    if (last) { last.textContent = text; last.className = level; }
}

function toggleLog() {
    document.getElementById("hub-log")?.classList.toggle("open");
}


// =====================================================================
// 11. 매크로 편집기 v2 (채널 칩 / 드롭다운) · 스냅샷 · 설정 폼 동기화
// =====================================================================
let consoleSnapshots = [];
let supportedConsoles = ["WING", "X32", "XR18", "DM3"];
let chipBankId = null;

function fillMacroEditorSelects() {
    const camSel = document.getElementById("m-edit-ptz-cam");
    if (camSel) {
        const cams = (currentServerConfig && currentServerConfig.PTZ_CAMERAS) || { "1": {} };
        camSel.innerHTML = Object.keys(cams).sort((a, b) => a - b).map(k =>
            `<option value="${k}">${escHtml(cams[k].name ? `${k}. ${cams[k].name}` : `CAM ${k}`)}${cams[k].ip ? ` (${escHtml(cams[k].ip)})` : ""}</option>`).join("");
    }
    const swSel = document.getElementById("m-edit-switcher");
    if (swSel) {
        const info = switcherCatalog[currentSwitcherConf.model] || { channels: 4 };
        let html = `<option value="">(변경 안 함)</option>`;
        for (let ch = 1; ch <= info.channels; ch++) html += `<option value="${ch}">INPUT ${ch}</option>`;
        swSel.innerHTML = html;
    }
    const dl = document.getElementById("m-snap-list");
    if (dl) dl.innerHTML = consoleSnapshots.map(sn => `<option value="${sn.id}">${escHtml(sn.name)}</option>`).join("");
}

function chipBanks() {
    if (currentConsoleBanks && currentConsoleBanks.length) return currentConsoleBanks;
    return [
        { id: "ch", name: "CH 1-16", channels: Array.from({ length: 16 }, (_, i) => ({ id: `ch/${i + 1}`, name: `CH ${i + 1}` })) },
        { id: "aux", name: "AUX", channels: Array.from({ length: 8 }, (_, i) => ({ id: `aux/${i + 1}`, name: `AUX ${i + 1}` })) }
    ];
}

function parseList(id) {
    return document.getElementById(id).value.split(",").map(v => v.trim()).filter(Boolean);
}

function renderChannelChips() {
    const banks = chipBanks();
    if (!banks.find(b => b.id === chipBankId)) chipBankId = banks[0].id;
    const unm = parseList("m-edit-unmute"), mut = parseList("m-edit-mute");

    const tabs = document.getElementById("m-chip-banks");
    tabs.innerHTML = "";
    banks.forEach(b => {
        const count = (b.channels || []).filter(c => unm.includes(c.id) || mut.includes(c.id)).length;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "bank-btn" + (b.id === chipBankId ? " active" : "");
        btn.textContent = count ? `${b.name} (${count})` : b.name;
        btn.onclick = () => { chipBankId = b.id; renderChannelChips(); };
        tabs.appendChild(btn);
    });

    const grid = document.getElementById("m-chip-grid");
    grid.innerHTML = "";
    const bank = banks.find(b => b.id === chipBankId);
    (bank.channels || []).forEach(c => {
        const st = unm.includes(c.id) ? "on" : mut.includes(c.id) ? "mute" : "";
        const chip = document.createElement("div");
        chip.className = `ch-chip ${st}`;
        chip.textContent = st === "on" ? `${c.name} ON` : st === "mute" ? `${c.name} MUTE` : c.name;
        chip.onclick = () => cycleChannel(c.id);
        grid.appendChild(chip);
    });
}

function cycleChannel(id) {
    let unm = parseList("m-edit-unmute"), mut = parseList("m-edit-mute");
    if (unm.includes(id)) { unm = unm.filter(x => x !== id); mut.push(id); }
    else if (mut.includes(id)) { mut = mut.filter(x => x !== id); }
    else unm.push(id);
    document.getElementById("m-edit-unmute").value = unm.join(",");
    document.getElementById("m-edit-mute").value = mut.join(",");
    renderChannelChips();
}

function renderSnapshotSelect(currentIdx) {
    const sel = document.getElementById("snap-select");
    if (!sel || !consoleSnapshots.length) return;
    const keep = sel.value;
    sel.innerHTML = consoleSnapshots.map(sn =>
        `<option value="${sn.id}">${sn.id === currentIdx ? "● " : ""}${sn.id}. ${escHtml(sn.name)}</option>`).join("");
    sel.value = currentIdx ? String(currentIdx) : keep;
}

function applyConfigToSettingsForm(conf) {
    const type = conf.AUDIO_TYPE;
    if (type) {
        const brand = Object.keys(CONSOLE_MODELS).find(b => CONSOLE_MODELS[b].some(m => m.id === type));
        const brandSel = document.getElementById("cfg-brand");
        if (brand && brandSel) { brandSel.value = brand; onBrandChange(); }
        const modelSel = document.getElementById("cfg-model");
        if (modelSel) modelSel.value = type;
    } else {
        onBrandChange();
    }
    const set = (id, v) => { const el = document.getElementById(id); if (el && v !== undefined && v !== null && document.activeElement !== el) el.value = v; };
    set("cfg-audio-ip", conf.AUDIO_IP);
    set("cfg-audio-port", conf.AUDIO_PORT);
    set("cfg-power-ip", conf.POWER_IP);
    set("cfg-light-ip", conf.LIGHT_IP);
    set("cfg-light-port", conf.LIGHT_PORT);
}


// =====================================================================
// 12. PTZ 실시간 조작 (누르고 있는 동안 이동, 떼면 정지)
// =====================================================================
function ptzSend(msg) {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(Object.assign({ cam: activePTZCam }, msg)));
}

function ptzSpeed() {
    return parseInt(document.getElementById("ptz-speed")?.value || "8");
}

function ptzFocus(mode) {
    ptzSend({ type: "ptz_focus", mode });
}

let ptzHeld = null;

function ptzStopHeld() {
    if (!ptzHeld) return;
    const el = ptzHeld;
    ptzHeld = null;
    el.classList.remove("held");
    if (el.dataset.dir) ptzSend({ type: "ptz_move", dir: "stop" });
    if (el.dataset.zoom) ptzSend({ type: "ptz_zoom", dir: "stop" });
    if (el.dataset.focus) ptzSend({ type: "ptz_focus", mode: "stop" });
}

document.addEventListener("pointerdown", (e) => {
    const el = e.target.closest("#view-ptz [data-dir], #view-ptz [data-zoom], #view-ptz [data-focus], #view-ptz [data-home]");
    if (!el) return;
    e.preventDefault();
    if (el.dataset.home) { ptzSend({ type: "ptz_home" }); return; }
    ptzStopHeld();
    ptzHeld = el;
    el.classList.add("held");
    try { el.setPointerCapture(e.pointerId); } catch (_) { }
    if (el.dataset.dir) ptzSend({ type: "ptz_move", dir: el.dataset.dir, speed: ptzSpeed() });
    if (el.dataset.zoom) ptzSend({ type: "ptz_zoom", dir: el.dataset.zoom, speed: Math.max(1, Math.round(ptzSpeed() / 18 * 7)) });
    if (el.dataset.focus) { ptzSend({ type: "ptz_focus", mode: "manual" }); ptzSend({ type: "ptz_focus", mode: el.dataset.focus }); }
});
["pointerup", "pointercancel"].forEach(t => document.addEventListener(t, ptzStopHeld));
window.addEventListener("blur", ptzStopHeld);

// =====================================================================
// 13. 조명 큐
// =====================================================================
let lightingCues = [];
let currentLightCue = null;

function renderLightingCues() {
    const grid = document.getElementById("light-cue-grid");
    if (!grid) return;
    const cur = document.getElementById("light-current-cue");
    if (cur) cur.textContent = currentLightCue !== null && currentLightCue !== undefined ? currentLightCue : "-";
    const lbl = document.getElementById("light-target-label");
    if (lbl && currentServerConfig.LIGHT_IP) lbl.textContent = `OSC /cmd "Goto Cue N" → ${currentServerConfig.LIGHT_IP}:${currentServerConfig.LIGHT_PORT || 8000}`;

    grid.innerHTML = "";
    if (!lightingCues.length) {
        grid.innerHTML = `<div style="grid-column: 1/-1; color: var(--text-muted); font-size: 13px; padding: 20px 0;">등록된 큐 버튼이 없습니다. 위에서 이름과 큐 번호를 넣고 추가하세요.</div>`;
        return;
    }
    lightingCues.forEach((c, i) => {
        const btn = document.createElement("button");
        btn.className = "switcher-btn light-cue-btn" + (Number(c.cue) === Number(currentLightCue) ? " current" : "");
        btn.style.position = "relative";
        btn.innerHTML = `<span class="del" title="삭제">✕</span><div>${escHtml(c.name || "큐")}</div><span class="badge">CUE ${escHtml(c.cue)}</span>`;
        btn.onclick = (e) => {
            if (e.target.classList.contains("del")) {
                if (confirm(`'${c.name}' 큐 버튼을 삭제할까요?`)) { lightingCues.splice(i, 1); syncHubData(); renderLightingCues(); }
                return;
            }
            fireLightCue(c.cue);
        };
        grid.appendChild(btn);
    });
}

function fireLightCue(cue) {
    if (cue === "" || cue === null || isNaN(Number(cue))) return;
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "lighting", cue: Number(cue) }));
    currentLightCue = Number(cue);
    renderLightingCues();
}

function fireManualCue() {
    fireLightCue(document.getElementById("light-manual-cue").value);
}

function addLightingCue() {
    const name = document.getElementById("light-new-name").value.trim();
    const cue = document.getElementById("light-new-cue").value;
    if (!name || cue === "") return alert("버튼 이름과 큐 번호를 입력해 주세요.");
    lightingCues.push({ name, cue: Number(cue) });
    lightingCues.sort((a, b) => a.cue - b.cue);
    document.getElementById("light-new-name").value = "";
    document.getElementById("light-new-cue").value = "";
    syncHubData();
    renderLightingCues();
}
