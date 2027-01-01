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
    const ON_OFF = [[2, "On"], [3, "Off"]];
    const level = v => v === 0 ? "Off" : v;
    const signed = v => v - 7 > 0 ? `+${v - 7}` : String(v - 7);

    // need: 이 값을 바꿀 수 있는 모드. 카메라가 모드를 알려준 경우에만 잠근다
    const CAM_ITEMS = {
        exposure: [
            ["ae_mode", "Exposure mode", "seg", [[0, "Auto"], [3, "Manual"], [10, "Shutter priority"], [11, "Iris priority"], [13, "Bright priority"]]],
            ["iris", "Iris", "range", { min: 0, max: 17 }, { ae_mode: [3, 11] }, "in Manual or Iris priority"],
            ["shutter", "Shutter", "range", { min: 0, max: 21 }, { ae_mode: [3, 10] }, "in Manual or Shutter priority"],
            ["gain", "Gain", "range", { min: 0, max: 15 }, { ae_mode: [3] }, "in Manual"],
            ["bright", "Brightness (exposure)", "range", { min: 0, max: 31 }, { ae_mode: [13] }, "in Bright priority"],
            ["ev_on", "Exposure comp.", "seg", ON_OFF, { ae_mode: [0, 10, 11] }, "with auto exposure"],
            ["ev", "Comp. amount", "range", { min: 0, max: 14, fmt: signed }, { ae_mode: [0, 10, 11], ev_on: [2] }, "with auto exposure and comp. on"],
            ["gain_limit", "Gain limit", "range", { min: 0, max: 15 }],
            ["backlight", "Backlight comp.", "seg", ON_OFF],
            ["wdr", "WDR", "range", { min: 0, max: 8, fmt: level }],
            ["flicker", "Anti-flicker", "seg", [[0, "Off"], [1, "50Hz"], [2, "60Hz"]]],
        ],
        color: [
            ["wb_mode", "White balance", "select", [[0, "Auto"], [3, "One push"], [5, "Manual (R/B gain)"], [32, "Color temp."], [1, "Indoor (~3000K)"], [2, "Outdoor (~4000K)"],
                [7, "3500K (AVMatrix)"], [8, "4500K (AVMatrix)"], [4, "5000K (AVMatrix)"], [9, "5500K (AVMatrix)"], [10, "6000K (AVMatrix)"], [6, "6500K (AVMatrix)"], [11, "7000K (AVMatrix)"]]],
            ["wb_onepush", "One push WB", "action", "Point at white paper and press", { wb_mode: [3] }, "in One push"],
            ["r_gain", "R gain", "range", { min: 0, max: 255 }, { wb_mode: [5] }, "in Manual"],
            ["b_gain", "B gain", "range", { min: 0, max: 255 }, { wb_mode: [5] }, "in Manual"],
            ["color_temp", "Color temp.", "range", { min: 0, max: 55, fmt: v => `${2500 + v * 100}K` }, { wb_mode: [32] }, "in Color temp."],
            ["saturation", "Saturation", "range", { min: 0, max: 14 }],
            ["hue", "Hue", "range", { min: 0, max: 14, fmt: signed }],
        ],
        image: [
            ["brightness", "Brightness (picture)", "range", { min: 0, max: 14 }],
            ["contrast", "Contrast", "range", { min: 0, max: 14 }],
            ["sharpness", "Sharpness", "range", { min: 0, max: 15 }],
            ["nr2d", "2D noise reduction", "range", { min: 0, max: 7, fmt: level }],
            ["nr3d", "3D noise reduction", "range", { min: 0, max: 8, fmt: level }],
            ["flip_h", "Flip horizontal", "seg", ON_OFF],
            ["flip_v", "Flip vertical", "seg", ON_OFF],
        ],
        focus: [
            ["af_mode", "Focus", "seg", [[2, "Auto"], [3, "Manual"]]],
            ["af_zone", "AF zone", "seg", [[0, "Top"], [1, "Center"], [2, "Bottom"]], { af_mode: [2] }, "in Auto"],
            ["af_sens", "AF sensitivity", "seg", [[1, "High"], [2, "Normal"], [3, "Low"]], { af_mode: [2] }, "in Auto"],
        ],
    };
    const CAM_TABS = [["exposure", "Exposure"], ["color", "Color"], ["image", "Picture"], ["focus", "Focus"], ["move", "Control"], ["names", "Preset names"]];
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
        if (send({ type: "ptz_detail_read", cam: activePTZCam, group: cam.tab })) camStatus("Reading current values from the camera…");
        else camStatus("Not connected to the hub.", "bad");
    }

    function updateCamRows() {
        (CAM_ITEMS[cam.tab] || []).forEach(([key, , , , need, when]) => {
            const ctl = cam.rows[key];
            if (!ctl) return;
            ctl.set(cam.values[key]);
            const blocked = need && Object.entries(need).some(([k, ok]) => cam.values[k] !== undefined && !ok.includes(cam.values[k]));
            ctl.disable(cam.unsupported.has(key) ? "Not supported by camera" : blocked ? `Adjustable ${when}` : "");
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
        camStatus(d.message ? `${label}: ${d.message}` : d.key === "wb_onepush" ? "White balance set." : "", d.ok ? "" : "warn");
        if (REREAD.has(d.key) && !pending && d.value !== null) readCam();
    }

    // 허브에 저장하는 카메라별 설정 (조작 방향, 기본 속도, 프리셋 이름)
    function saveCamOption(key, value) {
        if (!send({ type: "ptz_cam_option", cam: activePTZCam, key, value })) camStatus("Not connected to the hub.", "bad");
    }

    function renderCamMove(body) {
        const c = camConf();
        const yesNo = [[true, "Reversed"], [false, "Normal"]];
        const pan = segment("Pan direction", yesNo, v => saveCamOption("inv_pan", v));
        const tilt = segment("Tilt direction", yesNo, v => saveCamOption("inv_tilt", v));
        const speed = slider("Default speed", { min: 1, max: 18 }, () => {});
        speed.row.querySelector("input").onchange = e => saveCamOption("speed", Number(e.target.value));
        pan.set(Boolean(c.inv_pan)); tilt.set(Boolean(c.inv_tilt)); speed.set(c.speed || 8);
        body.append(pan.row, tilt.row, speed.row,
            el("div", "avd-help", "Use Reversed when the picture moves opposite to the buttons, for example a ceiling-mounted camera. The default speed is used when you select this camera."));
    }

    function renderPresetNames(body) {
        const names = camConf().preset_names || {};
        const grid = el("div", "avd-names");
        for (let i = 1; i <= 16; i++) {
            const cell = el("label", "avd-name");
            cell.append(el("span", "", `P${i}`), textInput(`Preset ${i} name`, names[i] || "", 20, v => saveCamOption("preset_name", { n: i, name: v })));
            grid.append(cell);
        }
        body.append(grid, el("div", "avd-help", "e.g. Pulpit tight, Band wide. Leave empty to show only the number."));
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
    const WIPES = ["Left → right", "Top → bottom", "Horizontal open", "Vertical open", "Four corners", "Box", "Diamond", "Circle", "Top-left corner", "Top-right corner",
        "Bottom-right corner", "Bottom-left corner", "Top center", "Right center", "Bottom center", "Left center", "Top-left diagonal", "Top-right diagonal"];
    const STYLE_KEYS = ["mix", "dip", "wipe", "dve"];
    const KEY_TYPES = [[0, "Luma"], [1, "Chroma"], [2, "Pattern"], [3, "DVE (PIP)"]];
    const sw = { data: null, signature: "", controls: [] };
    const swQueue = new SendQueue(msg => send({ type: "switcher_set", ...msg }));
    const swSet = (key, value, n = 0) => swQueue.push(`${key}:${n}`, { key, value, n });

    function swStatus(text, level = "") {
        const s = $("sw-detail-status");
        if (s) { s.textContent = text; s.className = `avd-status ${level}`; }
    }

    const inputName = i => i.long || i.short || `Input ${i.id}`;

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
        return slider("Rate", { min: 1, max: 250, fmt: v => `${v}f · ${(v / fps).toFixed(1)}s` }, v => swSet(key, v, n));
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
        const bus = card("Preview (PVW) and transition");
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
        ftb.title = "Fade the program output to black";
        ftb.onclick = async () => {
            const f = sw.data.state.ftb;
            if (!f.black && !f.moving && !(await askConfirm("Fade the program output to black?", "Fade to black", true))) return;
            swSet("ftb");
        };
        sw.controls.push(s => { auto.classList.toggle("on", Boolean(s.trans.moving)); ftb.classList.toggle("on", Boolean(s.ftb.black || s.ftb.moving)); });
        go.append(cut, auto, ftb);
        bus.classList.add("wide");
        bus.append(row, go);
        root.append(bus);

        // 전환
        const tr = card("Transition");
        const styles = [[0, "Mix"], [1, "Dip"], [2, "Wipe"], ...(st.has_dve ? [[3, "DVE"]] : [])];
        bind(tr, segment("Type", styles, v => swSet("style", v)), s => s.trans.style);
        const styleKey = STYLE_KEYS[st.trans.style];
        if (styleKey) bind(tr, rateSlider(`${styleKey}_rate`, st.fps), s => s.trans[`${styleKey}_rate`]);
        else tr.append(el("div", "avd-help", "Set up stinger transitions in ATEM Software Control."));
        if (styleKey === "dip") bind(tr, select("Dip source", meInputs, v => swSet("dip_input", v)), s => s.trans.dip_input);
        if (styleKey === "wipe") {
            bind(tr, select("Pattern", WIPES.map((w, i) => [i, w]), v => swSet("wipe_pattern", v)), s => s.trans.wipe_pattern);
            bind(tr, segment("Direction", [[false, "Normal"], [true, "Reverse"]], v => swSet("wipe_reverse", v)), s => s.trans.wipe_reverse);
            bind(tr, slider("Border width", { min: 0, max: 50, fmt: v => `${Math.round(v)}%` }, v => swSet("wipe_width", v)), s => s.trans.wipe_width);
            bind(tr, slider("Border softness", { min: 0, max: 100, fmt: v => `${Math.round(v)}%` }, v => swSet("wipe_softness", v)), s => s.trans.wipe_softness);
        }
        if (st.usk.length) {
            const r = makeRow("Next transition"), seg = el("div", "avd-seg");
            ["Background", ...st.usk.map(k => `Key ${k.n + 1}`)].forEach((name, bit) => {
                const b = el("button", "", name);
                b.onclick = () => {
                    const next = sw.data.state.trans.next ^ (1 << bit);
                    if (next) swSet("next", next);
                    else swStatus("Keep at least one layer in the transition.", "warn");
                };
                sw.controls.push(s => b.classList.toggle("on", Boolean(s.trans.next & (1 << bit))));
                seg.append(b);
            });
            r.append(seg);
            tr.append(r);
        }
        const ftbRate = rateSlider("ftb_rate", st.fps);
        ftbRate.row.firstChild.textContent = "FTB rate";
        bind(tr, ftbRate, s => s.ftb.rate);
        root.append(tr);

        st.usk.forEach((k, i) => root.append(buildUsk(k, i, meInputs, keyInputs, st)));
        st.dsk.forEach((k, i) => root.append(buildDsk(k, i, meInputs, keyInputs, st)));

        if (st.aux.length) {
            const aux = card("Outputs (AUX)");
            const options = st.inputs.filter(i => i.aux).map(i => [i.id, inputName(i)]);
            st.aux.forEach((a, i) => bind(aux, select(`Output ${a.n + 1}`, options, v => swSet("aux", v, a.n)), s => (s.aux[i] || {}).source));
            root.append(aux);
        }
        root.append(buildNames(st.inputs.filter(i => i.external).map(i => ({ n: i.id, long: i.long, short: i.short })), true));
    }

    function lumaControls(parent, prefix, n, get) {
        bind(parent, segment("Pre-multiplied", [[true, "On"], [false, "Off"]], v => swSet(`${prefix}_premult`, v, n)), s => get(s).premult);
        const pct = { min: 0, max: 100, step: 0.5, fmt: v => `${Number(v).toFixed(1)}%` };
        const clip = bind(parent, slider("Clip", pct, v => swSet(`${prefix}_clip`, v, n)), s => get(s).clip);
        const gain = bind(parent, slider("Gain", pct, v => swSet(`${prefix}_gain`, v, n)), s => get(s).gain);
        sw.controls.push(s => [clip, gain].forEach(c => c.disable(get(s).premult ? "Adjustable when Pre-multiplied is off" : "")));
        bind(parent, segment("Invert", [[true, "On"], [false, "Off"]], v => swSet(`${prefix}_invert`, v, n)), s => get(s).invert);
    }

    function buildUsk(k, i, meInputs, keyInputs, st) {
        const c = card(`Key ${k.n + 1} (upstream)`);
        const get = s => s.usk[i] || {};
        c.firstChild.append(liveButton("ON AIR", () => swSet("usk_onair", !get(sw.data.state).onair, k.n), s => Boolean(get(s).onair)));
        bind(c, segment("Type", KEY_TYPES.filter(([t]) => t !== 3 || st.has_dve), v => swSet("usk_type", v, k.n)), s => get(s).type);
        bind(c, select("Fill source", meInputs, v => swSet("usk_fill", v, k.n)), s => get(s).fill);
        if (k.type === 0) {
            bind(c, select("Key source", keyInputs, v => swSet("usk_key", v, k.n)), s => get(s).key);
            lumaControls(c, "usk", k.n, get);
        } else if (k.type === 3) {
            const pip = patch => {
                const g = get(sw.data.state);
                Object.assign(g, patch);  // 세 값을 한 번에 보내므로 직전에 만진 값을 기억해 둔다
                swSet("usk_pip", { size: g.size, x: g.x, y: g.y }, k.n);
            };
            const r = makeRow("Position"), seg = el("div", "avd-seg");
            [["Top left", -1, 1], ["Top right", 1, 1], ["Bottom left", -1, -1], ["Bottom right", 1, -1], ["Center", 0, 0]].forEach(([name, dx, dy]) => {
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
            bind(c, slider("Size", { min: 0.05, max: 1, step: 0.01, fmt: v => `${Math.round(v * 100)}%` }, v => pip({ size: v })), s => get(s).size);
            bind(c, slider("X", { min: -16, max: 16, step: 0.1, fmt: v => Number(v).toFixed(1) }, v => pip({ x: v })), s => get(s).x);
            bind(c, slider("Y", { min: -9, max: 9, step: 0.1, fmt: v => Number(v).toFixed(1) }, v => pip({ y: v })), s => get(s).y);
            bind(c, segment("Border", [[true, "On"], [false, "Off"]], v => swSet("usk_border", v, k.n)), s => get(s).border);
        } else {
            c.append(el("div", "avd-help", "Fine-tune chroma and pattern keys in ATEM Software Control. Here you can turn keys on/off and pick sources."));
        }
        return c;
    }

    function buildDsk(k, i, meInputs, keyInputs, st) {
        const c = card(`Downstream key ${k.n + 1}`);
        const get = s => s.dsk[i] || {};
        const auto = el("button", "avd-live auto", "AUTO");
        auto.title = "Fade on/off over the set rate";
        auto.onclick = () => swSet("dsk_auto", null, k.n);
        sw.controls.push(s => auto.classList.toggle("on", Boolean(get(s).moving)));
        c.firstChild.append(auto, liveButton("ON AIR", () => swSet("dsk_onair", !get(sw.data.state).onair, k.n), s => Boolean(get(s).onair)));
        bind(c, rateSlider("dsk_rate", st.fps, k.n), s => get(s).rate);
        bind(c, segment("Tie", [[true, "On"], [false, "Off"]], v => swSet("dsk_tie", v, k.n)), s => get(s).tie);
        bind(c, select("Fill source", meInputs, v => swSet("dsk_fill", v, k.n)), s => get(s).fill);
        bind(c, select("Key source", keyInputs, v => swSet("dsk_key", v, k.n)), s => get(s).key);
        lumaControls(c, "dsk", k.n, get);
        return c;
    }

    function buildNames(list, isAtem) {
        const c = card("Input names");
        list.forEach(({ n, long, short }) => {
            const r = makeRow(`Input ${n}`), box = el("div", "avd-nameset");
            const save = key => v => isAtem ? swSet(key, v, n) : send({ type: "switcher_input_name", n, name: v });
            box.append(textInput(`Input ${n} name`, long || "", 20, save("name_long")));
            if (isAtem) {
                const s = textInput(`Input ${n} short name`, short || "", 4, save("name_short"));
                s.classList.add("short");
                box.append(s);
            }
            r.append(box);
            c.append(r);
        });
        c.append(el("div", "avd-help", isAtem
            ? "Saved on the ATEM and shown on the multiview. Long names up to 20 characters, short names up to 4."
            : "These names are shown only in the hub."));
        return c;
    }

    function renderSwitcher() {
        const d = sw.data, root = $("sw-detail-body");
        if (!root || !d) return;
        if (!d.state) {
            sw.signature = "";
            sw.controls = [];
            root.innerHTML = "";
            if (d.atem) return swStatus("Settings appear here once the ATEM is connected.", "warn");
            swStatus("For this model the hub can only select inputs. Change transitions and keys on the switcher itself.");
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
