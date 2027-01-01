// =====================================================================
// 카메라 / 비디오 스위처 세부 설정 (app.js 다음에 불러온다)
//   카메라  : ptz_detail_read / ptz_detail_set  -> 값은 카메라에 저장, 바꾼 뒤 실제 값을 다시 받는다
//   스위처  : switcher_watch / switcher_set      -> 값은 ATEM 에 저장, 바뀌면 서버가 밀어 준다
// =====================================================================
const avDetail = (() => {
    const $ = id => document.getElementById(id);
    const isOpen = () => ws && ws.readyState === WebSocket.OPEN;
    const send = msg => { if (isOpen()) ws.send(JSON.stringify(msg)); return isOpen(); };

    function el(tag, cls, text) {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text !== undefined) e.textContent = text;
        return e;
    }

    // 슬라이더를 끄는 동안 명령이 밀리지 않게: 답이 올 때까지 기다렸다가 항목별로 마지막 값만 보낸다
    class SendQueue {
        constructor(post) { this.post = post; this.waiting = new Map(); this.busy = null; }
        push(id, msg) { this.waiting.set(id, msg); this.next(); }
        next() {
            if (this.busy || !this.waiting.size) return;
            const [id, msg] = this.waiting.entries().next().value;
            this.waiting.delete(id);
            if (!this.post(msg)) return this.reset();
            this.busy = setTimeout(() => this.done(), 3000);
        }
        done() { clearTimeout(this.busy); this.busy = null; this.next(); }
        reset() { clearTimeout(this.busy); this.busy = null; this.waiting.clear(); }
    }

    // ---- 공통 입력 부품: {row, set(value), disable(이유)} 를 돌려준다 ----
    function makeRow(label) {
        const row = el("div", "avd-row");
        row.append(el("span", "avd-label", label));
        return row;
    }

    function withDisable(row, body, set) {
        const note = el("span", "avd-note");
        row.append(body, note);
        return {
            row, set,
            disable(reason) {
                row.classList.toggle("off", Boolean(reason));
                row.querySelectorAll("button, input, select").forEach(c => { c.disabled = Boolean(reason); });
                note.textContent = reason || "";
            }
        };
    }

    function slider(label, { min, max, step = 1, fmt = v => v }, onInput) {
        const row = makeRow(label), body = el("div", "avd-slider");
        const input = el("input"), out = el("output", "", "–");
        Object.assign(input, { type: "range", min, max, step });
        input.setAttribute("aria-label", label);
        let touched = 0;
        input.addEventListener("input", () => {
            touched = Date.now();
            out.textContent = fmt(Number(input.value));
            onInput(Number(input.value));
        });
        body.append(input, out);
        return withDisable(row, body, v => {
            // 손이 움직이는 중에는 조금 늦게 온 값으로 되돌리지 않는다
            if (Date.now() - touched < 700) return;
            if (v === undefined || v === null) { out.textContent = "–"; return; }
            input.value = v;
            out.textContent = fmt(v);
        });
    }

    function segment(label, options, onPick) {
        const row = makeRow(label), body = el("div", "avd-seg");
        const btns = options.map(([value, text]) => {
            const b = el("button", "", text);
            b.type = "button";
            b.onclick = () => onPick(value);
            body.append(b);
            return [value, b];
        });
        return withDisable(row, body, v => btns.forEach(([value, b]) => {
            b.classList.toggle("on", value === v);
            b.setAttribute("aria-pressed", String(value === v));
        }));
    }

    function select(label, options, onPick) {
        const row = makeRow(label), sel = el("select", "avd-select");
        sel.setAttribute("aria-label", label);
        options.forEach(([value, text]) => sel.append(new Option(text, value)));
        sel.onchange = () => { if (sel.value !== "") onPick(Number(sel.value)); sel.blur(); };
        return withDisable(row, sel, v => {
            if (document.activeElement === sel) return;  // 목록을 펼쳐 둔 동안은 그대로
            const known = [...sel.options].some(o => o.value === String(v));
            sel.value = known ? String(v) : "";
        });
    }

    function textInput(label, value, maxLength, onSave) {
        const input = el("input", "avd-text");
        Object.assign(input, { type: "text", value, maxLength });
        input.setAttribute("aria-label", label);
        input.onchange = () => onSave(input.value.trim());
        input.onkeydown = e => { if (e.key === "Enter") input.blur(); };
        return input;
    }

    // =================================================================
    // 1. 카메라
    // =================================================================
    const ON_OFF = [[2, "켬"], [3, "끔"]];
    const level = v => v === 0 ? "끔" : v;
    const signed = v => v - 7 > 0 ? `+${v - 7}` : String(v - 7);

    // need: 이 값을 바꿀 수 있는 모드. 카메라가 모드를 알려준 경우에만 잠근다
    const CAM_ITEMS = {
        exposure: [
            ["ae_mode", "노출 방식", "seg", [[0, "자동"], [3, "수동"], [10, "셔터 우선"], [11, "조리개 우선"], [13, "밝기 우선"]]],
            ["iris", "조리개", "range", { min: 0, max: 17 }, { ae_mode: [3, 11] }, "수동이나 조리개 우선에서"],
            ["shutter", "셔터", "range", { min: 0, max: 21 }, { ae_mode: [3, 10] }, "수동이나 셔터 우선에서"],
            ["gain", "게인", "range", { min: 0, max: 15 }, { ae_mode: [3] }, "수동에서"],
            ["bright", "밝기 (노출)", "range", { min: 0, max: 31 }, { ae_mode: [13] }, "밝기 우선에서"],
            ["ev_on", "노출 보정", "seg", ON_OFF, { ae_mode: [0, 10, 11] }, "자동 노출에서"],
            ["ev", "보정량", "range", { min: 0, max: 14, fmt: signed }, { ae_mode: [0, 10, 11], ev_on: [2] }, "자동 노출에서 보정을 켜면"],
            ["gain_limit", "게인 상한", "range", { min: 0, max: 15 }],
            ["backlight", "역광 보정", "seg", ON_OFF],
            ["wdr", "WDR", "range", { min: 0, max: 8, fmt: level }],
            ["flicker", "깜빡임 방지", "seg", [[0, "끔"], [1, "50Hz"], [2, "60Hz"]]],
        ],
        color: [
            ["wb_mode", "화이트밸런스", "select", [[0, "자동"], [3, "원푸시"], [5, "수동 (R/B 게인)"], [32, "색온도 직접"], [1, "실내 (약 3000K)"], [2, "실외 (약 4000K)"],
                [7, "3500K (AVMatrix)"], [8, "4500K (AVMatrix)"], [4, "5000K (AVMatrix)"], [9, "5500K (AVMatrix)"], [10, "6000K (AVMatrix)"], [6, "6500K (AVMatrix)"], [11, "7000K (AVMatrix)"]]],
            ["wb_onepush", "원푸시 맞추기", "action", "흰 종이를 비추고 누르기", { wb_mode: [3] }, "원푸시에서"],
            ["r_gain", "R 게인", "range", { min: 0, max: 255 }, { wb_mode: [5] }, "수동에서"],
            ["b_gain", "B 게인", "range", { min: 0, max: 255 }, { wb_mode: [5] }, "수동에서"],
            ["color_temp", "색온도", "range", { min: 0, max: 55, fmt: v => `${2500 + v * 100}K` }, { wb_mode: [32] }, "색온도 직접에서"],
            ["saturation", "채도", "range", { min: 0, max: 14 }],
            ["hue", "색조", "range", { min: 0, max: 14, fmt: signed }],
        ],
        image: [
            ["brightness", "밝기 (화면)", "range", { min: 0, max: 14 }],
            ["contrast", "대비", "range", { min: 0, max: 14 }],
            ["sharpness", "선명도", "range", { min: 0, max: 15 }],
            ["nr2d", "2D 노이즈 제거", "range", { min: 0, max: 7, fmt: level }],
            ["nr3d", "3D 노이즈 제거", "range", { min: 0, max: 8, fmt: level }],
            ["flip_h", "좌우 반전", "seg", ON_OFF],
            ["flip_v", "상하 반전", "seg", ON_OFF],
        ],
        focus: [
            ["af_mode", "포커스", "seg", [[2, "자동"], [3, "수동"]]],
            ["af_zone", "자동 초점 영역", "seg", [[0, "위"], [1, "가운데"], [2, "아래"]], { af_mode: [2] }, "자동에서"],
            ["af_sens", "자동 초점 감도", "seg", [[1, "높음"], [2, "보통"], [3, "낮음"]], { af_mode: [2] }, "자동에서"],
        ],
    };
    const CAM_TABS = [["exposure", "노출"], ["color", "색"], ["image", "화질"], ["focus", "포커스"], ["move", "조작"], ["names", "프리셋 이름"]];
    // 바꾸면 다른 값까지 같이 바뀌는 항목
    const REREAD = new Set(["ae_mode", "wb_mode", "ev_on", "af_mode"]);

    const cam = { tab: "exposure", shown: null, values: {}, unsupported: new Set(), rows: {} };
    const camQueue = new SendQueue(msg => send({ type: "ptz_detail_set", cam: activePTZCam, ...msg }));

    const camTarget = () => { const c = camConf(); return [activePTZCam, c.ip, c.port, c.proto].join("|"); };
    const camConf = () => ((currentServerConfig.PTZ_CAMERAS || {})[String(activePTZCam)]) || {};

    function camStatus(text, level = "") {
        const s = $("cam-detail-status");
        if (s) { s.textContent = text; s.className = `avd-status ${level}`; }
    }

    function renderCamTabs() {
        const tabs = $("cam-detail-tabs");
        tabs.innerHTML = "";
        CAM_TABS.forEach(([id, label]) => {
            const b = el("button", `bank-btn${id === cam.tab ? " active" : ""}`, label);
            b.onclick = () => { cam.tab = id; openCamTab(); };
            tabs.append(b);
        });
        $("cam-detail-reload").style.display = CAM_ITEMS[cam.tab] ? "" : "none";
    }

    function openCamTab() {
        camQueue.reset();
        cam.shown = camTarget();
        cam.values = {};
        cam.unsupported = new Set();
        cam.rows = {};
        renderCamTabs();
        const body = $("cam-detail-body");
        body.innerHTML = "";
        camStatus("");
        if (cam.tab === "move") return renderCamMove(body);
        if (cam.tab === "names") return renderPresetNames(body);
        CAM_ITEMS[cam.tab].forEach(([key, label, type, opt]) => {
            const change = value => {
                if (type !== "range") { cam.values[key] = value; updateCamRows(); }
                camQueue.push(key, { key, value });
            };
            let ctl;
            if (type === "range") ctl = slider(label, opt, change);
            else if (type === "select") ctl = select(label, opt, change);
            else if (type === "action") {
                const b = el("button", "fluent-btn", opt);
                b.onclick = () => camQueue.push(key, { key, value: 0 });
                ctl = withDisable(makeRow(label), b, () => {});
            } else ctl = segment(label, opt, change);
            cam.rows[key] = ctl;
            body.append(ctl.row);
        });
        updateCamRows();
        readCam();
    }

    function readCam() {
        if (!CAM_ITEMS[cam.tab]) return;
        if (send({ type: "ptz_detail_read", cam: activePTZCam, group: cam.tab })) camStatus("카메라에서 현재 값을 읽는 중...");
        else camStatus("허브 서버에 연결되어 있지 않아요.", "bad");
    }

    function updateCamRows() {
        (CAM_ITEMS[cam.tab] || []).forEach(([key, , , , need, when]) => {
            const ctl = cam.rows[key];
            if (!ctl) return;
            ctl.set(cam.values[key]);
            const blocked = need && Object.entries(need).some(([k, ok]) => cam.values[k] !== undefined && !ok.includes(cam.values[k]));
            ctl.disable(cam.unsupported.has(key) ? "카메라 미지원" : blocked ? `${when} 바꿀 수 있어요` : "");
        });
    }

    function onCamRead(d) {
        if (d.cam !== activePTZCam || d.group !== cam.tab) return;
        cam.values = d.values || {};
        cam.unsupported = new Set(d.unsupported || []);
        updateCamRows();
        camStatus(d.ok ? "" : d.message || "", d.ok ? "" : "warn");
    }

    function onCamSet(d) {
        camQueue.done();
        if (d.cam !== activePTZCam || !(d.key in cam.rows)) return;
        const pending = camQueue.waiting.has(d.key);
        if (d.value !== null && d.value !== undefined && !pending) {
            cam.values[d.key] = d.value;
            updateCamRows();
        }
        const label = (CAM_ITEMS[cam.tab].find(i => i[0] === d.key) || [])[1];
        camStatus(d.message ? `${label}: ${d.message}` : d.key === "wb_onepush" ? "화이트밸런스를 맞췄어요." : "", d.ok ? "" : "warn");
        if (REREAD.has(d.key) && !pending && d.value !== null) readCam();
    }

    // 허브에 저장하는 카메라별 설정 (조작 방향, 기본 속도, 프리셋 이름)
    function saveCamOption(key, value) {
        if (!send({ type: "ptz_cam_option", cam: activePTZCam, key, value })) camStatus("허브 서버에 연결되어 있지 않아요.", "bad");
    }

    function renderCamMove(body) {
        const c = camConf();
        const yesNo = [[true, "반대로"], [false, "그대로"]];
        const pan = segment("좌우 조작", yesNo, v => saveCamOption("inv_pan", v));
        const tilt = segment("상하 조작", yesNo, v => saveCamOption("inv_tilt", v));
        const speed = slider("기본 속도", { min: 1, max: 18 }, () => {});
        speed.row.querySelector("input").onchange = e => saveCamOption("speed", Number(e.target.value));
        pan.set(Boolean(c.inv_pan)); tilt.set(Boolean(c.inv_tilt)); speed.set(c.speed || 8);
        body.append(pan.row, tilt.row, speed.row,
            el("div", "avd-help", "천장에 거꾸로 단 카메라처럼 방향 버튼과 화면이 반대로 움직일 때 쓰세요. 이 카메라를 고르면 기본 속도로 시작합니다."));
    }

    function renderPresetNames(body) {
        const names = camConf().preset_names || {};
        const grid = el("div", "avd-names");
        for (let i = 1; i <= 16; i++) {
            const cell = el("label", "avd-name");
            cell.append(el("span", "", `P${i}`), textInput(`프리셋 ${i} 이름`, names[i] || "", 20, v => saveCamOption("preset_name", { n: i, name: v })));
            grid.append(cell);
        }
        body.append(grid, el("div", "avd-help", "예: 강단 타이트, 찬양팀 풀샷. 비워 두면 번호만 표시합니다."));
    }

    function onCamOption(d) {
        const cams = currentServerConfig.PTZ_CAMERAS || {};
        if (!cams[d.cam]) return;
        Object.assign(cams[d.cam], d.options);
        if (Number(d.cam) !== activePTZCam) return;
        renderPTZPresets();
        applyCamSpeed();
        if (cam.tab === "move" && $("view-ptz").classList.contains("active")) openCamTab();
    }

    function applyCamSpeed() {
        const s = camConf().speed, input = $("ptz-speed");
        if (!s || !input) return;
        input.value = s;
        $("ptz-speed-val").textContent = s;
    }

    function showCam(force) {
        if (!$("view-ptz").classList.contains("active")) return;
        if (!force && cam.shown === camTarget()) return;
        renderPTZPresets();
        applyCamSpeed();
        openCamTab();
    }

    // =================================================================
    // 2. 비디오 스위처 (ATEM)
    // =================================================================
    const WIPES = ["왼쪽 → 오른쪽", "위 → 아래", "가로로 열기", "세로로 열기", "네 모서리", "사각형", "마름모", "원", "왼쪽 위 모서리", "오른쪽 위 모서리",
        "오른쪽 아래 모서리", "왼쪽 아래 모서리", "위 가운데", "오른쪽 가운데", "아래 가운데", "왼쪽 가운데", "왼쪽 위 대각선", "오른쪽 위 대각선"];
    const STYLE_KEYS = ["mix", "dip", "wipe", "dve"];
    const KEY_TYPES = [[0, "루마"], [1, "크로마"], [2, "패턴"], [3, "DVE (PIP)"]];
    const sw = { data: null, signature: "", controls: [] };
    const swQueue = new SendQueue(msg => send({ type: "switcher_set", ...msg }));
    const swSet = (key, value, n = 0) => swQueue.push(`${key}:${n}`, { key, value, n });

    function swStatus(text, level = "") {
        const s = $("sw-detail-status");
        if (s) { s.textContent = text; s.className = `avd-status ${level}`; }
    }

    const inputName = i => i.long || i.short || `입력 ${i.id}`;

    /** PGM 버튼 이름. ATEM 은 본체에 저장된 이름, 그 외 기종은 허브에 저장한 이름 */
    function switcherInputName(ch) {
        const st = sw.data && sw.data.state;
        if (st) {
            const found = st.inputs.find(i => i.id === ch);
            if (found) return inputName(found);
        }
        return (currentSwitcherConf.input_names || {})[ch] || "";
    }

    function card(title) {
        const c = el("section", "avd-card");
        c.append(el("h4", "", title));
        return c;
    }

    function bind(parent, ctl, get) {
        parent.append(ctl.row);
        sw.controls.push(st => ctl.set(get(st)));
        return ctl;
    }

    function rateSlider(key, fps, n) {
        return slider("시간", { min: 1, max: 250, fmt: v => `${v}f · ${(v / fps).toFixed(1)}초` }, v => swSet(key, v, n));
    }

    function liveButton(text, onClick, isOn) {
        const b = el("button", "avd-live", text);
        b.type = "button";
        b.onclick = onClick;
        sw.controls.push(st => { const on = isOn(st); b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); });
        return b;
    }

    function buildSwitcher(st) {
        const root = $("sw-detail-body");
        root.innerHTML = "";
        sw.controls = [];
        const meInputs = st.inputs.filter(i => i.me).map(i => [i.id, inputName(i)]);
        const keyInputs = st.inputs.filter(i => i.me || i.key).map(i => [i.id, inputName(i)]);

        // 미리보기 줄 + CUT / AUTO / FTB
        const bus = card("미리보기 (PVW) 와 전환 실행");
        const row = el("div", "avd-bus");
        meInputs.forEach(([id, name]) => {
            const b = el("button", "avd-src", name);
            b.onclick = () => swSet("pvw", id);
            sw.controls.push(s => { b.classList.toggle("pvw", s.pvw === id); b.classList.toggle("pgm", s.pgm === id); });
            row.append(b);
        });
        const go = el("div", "avd-go");
        const cut = el("button", "avd-big", "CUT"), auto = el("button", "avd-big", "AUTO"), ftb = el("button", "avd-big ftb", "FTB");
        cut.onclick = () => swSet("cut");
        auto.onclick = () => swSet("auto");
        ftb.title = "화면 전체를 검게 (Fade to Black)";
        ftb.onclick = () => {
            const f = sw.data.state.ftb;
            if (!f.black && !f.moving && !confirm("송출 화면 전체를 검게 만들까요?")) return;
            swSet("ftb");
        };
        sw.controls.push(s => { auto.classList.toggle("on", Boolean(s.trans.moving)); ftb.classList.toggle("on", Boolean(s.ftb.black || s.ftb.moving)); });
        go.append(cut, auto, ftb);
        bus.classList.add("wide");
        bus.append(row, go);
        root.append(bus);

        // 전환
        const tr = card("전환 효과");
        const styles = [[0, "믹스"], [1, "딥"], [2, "와이프"], ...(st.has_dve ? [[3, "DVE"]] : [])];
        bind(tr, segment("종류", styles, v => swSet("style", v)), s => s.trans.style);
        const styleKey = STYLE_KEYS[st.trans.style];
        if (styleKey) bind(tr, rateSlider(`${styleKey}_rate`, st.fps), s => s.trans[`${styleKey}_rate`]);
        else tr.append(el("div", "avd-help", "스팅어 전환은 ATEM Software Control 에서 설정해 주세요."));
        if (styleKey === "dip") bind(tr, select("거치는 화면", meInputs, v => swSet("dip_input", v)), s => s.trans.dip_input);
        if (styleKey === "wipe") {
            bind(tr, select("모양", WIPES.map((w, i) => [i, w]), v => swSet("wipe_pattern", v)), s => s.trans.wipe_pattern);
            bind(tr, segment("방향", [[false, "정방향"], [true, "역방향"]], v => swSet("wipe_reverse", v)), s => s.trans.wipe_reverse);
            bind(tr, slider("테두리 두께", { min: 0, max: 50, fmt: v => `${Math.round(v)}%` }, v => swSet("wipe_width", v)), s => s.trans.wipe_width);
            bind(tr, slider("테두리 부드럽게", { min: 0, max: 100, fmt: v => `${Math.round(v)}%` }, v => swSet("wipe_softness", v)), s => s.trans.wipe_softness);
        }
        if (st.usk.length) {
            const r = makeRow("함께 전환"), seg = el("div", "avd-seg");
            ["배경", ...st.usk.map(k => `키 ${k.n + 1}`)].forEach((name, bit) => {
                const b = el("button", "", name);
                b.onclick = () => {
                    const next = sw.data.state.trans.next ^ (1 << bit);
                    if (next) swSet("next", next);
                    else swStatus("전환에 포함할 레이어를 하나 이상 남겨 주세요.", "warn");
                };
                sw.controls.push(s => b.classList.toggle("on", Boolean(s.trans.next & (1 << bit))));
                seg.append(b);
            });
            r.append(seg);
            tr.append(r);
        }
        const ftbRate = rateSlider("ftb_rate", st.fps);
        ftbRate.row.firstChild.textContent = "FTB 시간";
        bind(tr, ftbRate, s => s.ftb.rate);
        root.append(tr);

        st.usk.forEach((k, i) => root.append(buildUsk(k, i, meInputs, keyInputs, st)));
        st.dsk.forEach((k, i) => root.append(buildDsk(k, i, meInputs, keyInputs, st)));

        if (st.aux.length) {
            const aux = card("출력 (AUX)");
            const options = st.inputs.filter(i => i.aux).map(i => [i.id, inputName(i)]);
            st.aux.forEach((a, i) => bind(aux, select(`출력 ${a.n + 1}`, options, v => swSet("aux", v, a.n)), s => (s.aux[i] || {}).source));
            root.append(aux);
        }
        root.append(buildNames(st.inputs.filter(i => i.external).map(i => ({ n: i.id, long: i.long, short: i.short })), true));
    }

    function lumaControls(parent, prefix, n, get) {
        bind(parent, segment("미리 곱한 키", [[true, "켬"], [false, "끔"]], v => swSet(`${prefix}_premult`, v, n)), s => get(s).premult);
        const pct = { min: 0, max: 100, step: 0.5, fmt: v => `${Number(v).toFixed(1)}%` };
        const clip = bind(parent, slider("클립", pct, v => swSet(`${prefix}_clip`, v, n)), s => get(s).clip);
        const gain = bind(parent, slider("게인", pct, v => swSet(`${prefix}_gain`, v, n)), s => get(s).gain);
        sw.controls.push(s => [clip, gain].forEach(c => c.disable(get(s).premult ? "미리 곱한 키를 끄면 바꿀 수 있어요" : "")));
        bind(parent, segment("반전", [[true, "켬"], [false, "끔"]], v => swSet(`${prefix}_invert`, v, n)), s => get(s).invert);
    }

    function buildUsk(k, i, meInputs, keyInputs, st) {
        const c = card(`키 ${k.n + 1} (업스트림)`);
        const get = s => s.usk[i] || {};
        c.firstChild.append(liveButton("ON AIR", () => swSet("usk_onair", !get(sw.data.state).onair, k.n), s => Boolean(get(s).onair)));
        bind(c, segment("종류", KEY_TYPES.filter(([t]) => t !== 3 || st.has_dve), v => swSet("usk_type", v, k.n)), s => get(s).type);
        bind(c, select("채울 화면", meInputs, v => swSet("usk_fill", v, k.n)), s => get(s).fill);
        if (k.type === 0) {
            bind(c, select("키 신호", keyInputs, v => swSet("usk_key", v, k.n)), s => get(s).key);
            lumaControls(c, "usk", k.n, get);
        } else if (k.type === 3) {
            const pip = patch => {
                const g = get(sw.data.state);
                Object.assign(g, patch);  // 세 값을 한 번에 보내므로 직전에 만진 값을 기억해 둔다
                swSet("usk_pip", { size: g.size, x: g.x, y: g.y }, k.n);
            };
            const r = makeRow("위치"), seg = el("div", "avd-seg");
            [["왼쪽 위", -1, 1], ["오른쪽 위", 1, 1], ["왼쪽 아래", -1, -1], ["오른쪽 아래", 1, -1], ["가운데", 0, 0]].forEach(([name, dx, dy]) => {
                const b = el("button", "", name);
                b.onclick = () => {
                    const size = Math.min(get(sw.data.state).size || 0.3, 0.9);  // 화면 안쪽 여백 5%
                    const room = full => Math.max(0, full * (0.95 - size));
                    pip({ size, x: dx * room(16), y: dy * room(9) });
                };
                seg.append(b);
            });
            r.append(seg);
            c.append(r);
            bind(c, slider("크기", { min: 0.05, max: 1, step: 0.01, fmt: v => `${Math.round(v * 100)}%` }, v => pip({ size: v })), s => get(s).size);
            bind(c, slider("가로", { min: -16, max: 16, step: 0.1, fmt: v => Number(v).toFixed(1) }, v => pip({ x: v })), s => get(s).x);
            bind(c, slider("세로", { min: -9, max: 9, step: 0.1, fmt: v => Number(v).toFixed(1) }, v => pip({ y: v })), s => get(s).y);
            bind(c, segment("테두리", [[true, "켬"], [false, "끔"]], v => swSet("usk_border", v, k.n)), s => get(s).border);
        } else {
            c.append(el("div", "avd-help", "크로마와 패턴의 세부 값은 ATEM Software Control 에서 맞춰 주세요. 여기서는 켜고 끄기와 화면 선택만 됩니다."));
        }
        return c;
    }

    function buildDsk(k, i, meInputs, keyInputs, st) {
        const c = card(`자막 키 ${k.n + 1} (다운스트림)`);
        const get = s => s.dsk[i] || {};
        const auto = el("button", "avd-live auto", "AUTO");
        auto.title = "정해 둔 시간 동안 서서히 켜고 끄기";
        auto.onclick = () => swSet("dsk_auto", null, k.n);
        sw.controls.push(s => auto.classList.toggle("on", Boolean(get(s).moving)));
        c.firstChild.append(auto, liveButton("ON AIR", () => swSet("dsk_onair", !get(sw.data.state).onair, k.n), s => Boolean(get(s).onair)));
        bind(c, rateSlider("dsk_rate", st.fps, k.n), s => get(s).rate);
        bind(c, segment("전환과 함께", [[true, "켬"], [false, "끔"]], v => swSet("dsk_tie", v, k.n)), s => get(s).tie);
        bind(c, select("채울 화면", meInputs, v => swSet("dsk_fill", v, k.n)), s => get(s).fill);
        bind(c, select("키 신호", keyInputs, v => swSet("dsk_key", v, k.n)), s => get(s).key);
        lumaControls(c, "dsk", k.n, get);
        return c;
    }

    function buildNames(list, isAtem) {
        const c = card("입력 이름");
        list.forEach(({ n, long, short }) => {
            const r = makeRow(`입력 ${n}`), box = el("div", "avd-nameset");
            const save = key => v => isAtem ? swSet(key, v, n) : send({ type: "switcher_input_name", n, name: v });
            box.append(textInput(`입력 ${n} 이름`, long || "", 20, save("name_long")));
            if (isAtem) {
                const s = textInput(`입력 ${n} 짧은 이름`, short || "", 4, save("name_short"));
                s.classList.add("short");
                box.append(s);
            }
            r.append(box);
            c.append(r);
        });
        c.append(el("div", "avd-help", isAtem
            ? "ATEM 본체에 저장되고 멀티뷰에도 표시됩니다. 긴 이름은 한글 6자(영문 20자), 짧은 이름은 한글 1자(영문 4자)까지예요."
            : "허브 화면에만 표시되는 이름입니다."));
        return c;
    }

    function renderSwitcher() {
        const d = sw.data, root = $("sw-detail-body");
        if (!root || !d) return;
        if (!d.state) {
            sw.signature = "";
            sw.controls = [];
            root.innerHTML = "";
            if (d.atem) return swStatus("ATEM 과 연결되면 세부 설정이 여기에 나타납니다.", "warn");
            swStatus("이 기종은 허브에서 입력 선택만 할 수 있어요. 전환 효과와 키어는 ATEM 에서만 바꿀 수 있습니다.");
            const names = currentSwitcherConf.input_names || {};
            const count = (switcherCatalog[currentSwitcherConf.model] || { channels: 4 }).channels;
            root.append(buildNames(Array.from({ length: count }, (_, i) => ({ n: i + 1, long: names[i + 1] })), false));
            return;
        }
        const st = d.state;
        // 화면 구성이 달라질 때만 새로 그리고, 평소에는 값만 바꾼다 (조작 중인 슬라이더를 지키려고)
        const signature = JSON.stringify([st.inputs, st.fps, st.has_dve, st.trans.style, st.usk.map(k => [k.n, k.type]), st.dsk.map(k => k.n), st.aux.map(a => a.n)]);
        if (signature !== sw.signature) {
            sw.signature = signature;
            buildSwitcher(st);
            renderSwitcherChannels();
        }
        sw.controls.forEach(update => update(st));
        if ((st.pgm !== null && st.pgm !== currentActiveSwitcherChannel) || st.pvw !== currentPreviewChannel) {
            if (st.pgm !== null) currentActiveSwitcherChannel = st.pgm;
            currentPreviewChannel = st.pvw;
            renderSwitcherChannels();
        }
    }

    let watching = false;
    function watchSwitcher(on) {
        if (on === watching && !on) return;
        watching = on;
        send({ type: "switcher_watch", on });
    }

    // =================================================================
    // 3. app.js 와 연결되는 지점
    // =================================================================
    return {
        switcherInputName,
        reloadCam: readCam,
        onView(view) {
            watchSwitcher(view === "switcher");
            if (view === "ptz") showCam(true);
        },
        onCamShown: () => showCam(false),
        onOpen() {
            camQueue.reset();
            swQueue.reset();
            watching = false;
            if ($("view-switcher").classList.contains("active")) watchSwitcher(true);
            cam.shown = null;  // 설정(sys_config)이 도착하면 다시 읽는다
        },
        /** 처리한 메시지면 true */
        onMessage(d) {
            if (d.type === "ptz_detail") onCamRead(d);
            else if (d.type === "ptz_detail_result") onCamSet(d);
            else if (d.type === "ptz_cam_option") onCamOption(d);
            else if (d.type === "switcher_detail") { sw.data = d; if (d.state) swStatus(""); renderSwitcher(); }
            else if (d.type === "switcher_set_result") { swQueue.done(); swStatus(d.message || "", d.ok ? "" : "warn"); }
            else return false;
            return true;
        },
    };
})();
