/* MedTech Dashboard – WebSocket + Chart.js real-time display */

const API_BASE = '/api/v1';
const WS_PROTO = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
const WS_URL = `${WS_PROTO}//${window.location.host}/api/v1/stream`;

let wsConnection = null;
let hrChart = null;
let o2Chart = null;
let reconnectTimer = null;

// Three missed samples at the 10 s publisher interval.
const STALE_AFTER_MS = 30_000;
const MAX_LIVE_ALERTS = 50;

// Latest reading of each kind: { data, receivedAt } or null.
let shownVital = null;
let shownPrediction = null;
let clockOffsetMs = 0;       // server clock minus browser clock
let liveAlerts = [];         // from the stream, not yet seen in the stored list
let storedAlerts = [];
let alertListFailed = false;

// ── Chart initialisation ──────────────────────────────────────────
function initCharts() {
    const baseOptions = {
        responsive: true,
        animation: { duration: 300 },
        scales: {
            x: { ticks: { color: '#6b7280', maxTicksLimit: 8 }, grid: { color: '#1f2937' } },
            y: { ticks: { color: '#6b7280' }, grid: { color: '#1f2937' } }
        },
        plugins: { legend: { display: false } }
    };

    hrChart = new Chart(document.getElementById('hrChart'), {
        type: 'line',
        data: {
            labels: [],
            datasets: [{
                label: 'HR (BPM)', data: [],
                borderColor: '#7eb8f7', backgroundColor: 'rgba(126,184,247,0.1)',
                tension: 0.3, pointRadius: 2
            }]
        },
        options: {
            ...baseOptions,
            scales: { ...baseOptions.scales, y: { ...baseOptions.scales.y, suggestedMin: 40, suggestedMax: 160 } }
        }
    });

    o2Chart = new Chart(document.getElementById('o2Chart'), {
        type: 'line',
        data: {
            labels: [],
            datasets: [{
                label: 'SpO2 (%)', data: [],
                borderColor: '#4ade80', backgroundColor: 'rgba(74,222,128,0.1)',
                tension: 0.3, pointRadius: 2
            }]
        },
        options: {
            ...baseOptions,
            scales: { ...baseOptions.scales, y: { ...baseOptions.scales.y, suggestedMin: 80, suggestedMax: 100 } }
        }
    });
}

function pushToChart(chart, timestamp, value) {
    if (value == null) return;
    chart.data.labels.push(new Date(timestamp).toLocaleTimeString());
    chart.data.datasets[0].data.push(value);
    if (chart.data.labels.length > 144) {
        chart.data.labels.shift();
        chart.data.datasets[0].data.shift();
    }
    chart.update('none');
}

// ── Data display ──────────────────────────────────────────────────
function setText(id, text) { document.getElementById(id).textContent = text; }

function fixed(value, digits) { return value != null ? value.toFixed(digits) : '---'; }

/** Keep a reading. A repeat of the shown sample must not look like a new one. */
function accept(shown, data) {
    const repeat = shown && shown.data.timestamp === data.timestamp
        && (shown.data.patient_id ?? null) === (data.patient_id ?? null);
    return repeat ? shown : { data, receivedAt: performance.now() };
}

/** Time since the sample was taken, and at least the time since it arrived here. */
function ageMs(shown, sampledAt) {
    const sinceSample = Date.now() + clockOffsetMs - sampledAt;
    return Math.max(sinceSample, performance.now() - shown.receivedAt);
}

function formatAge(ms) {
    const s = Math.floor(ms / 1000);
    if (s < 120) return `${s} s`;
    if (s < 7200) return `${Math.floor(s / 60)} min`;
    return `${Math.floor(s / 3600)} h`;
}

function displayVital(vital) {
    const next = accept(shownVital, vital);
    if (next !== shownVital) {
        shownVital = next;
        setText('hrValue', fixed(vital.hr, 0));
        setText('bpValue', `${fixed(vital.bp_sys, 0)}/${fixed(vital.bp_dia, 0)}`);
        setText('o2Value', fixed(vital.o2_sat, 1));
        setText('tempValue', fixed(vital.temperature, 1));
        setText('patientId', vital.patient_id || 'Unknown');
        pushToChart(hrChart, vital.timestamp, vital.hr);
        pushToChart(o2Chart, vital.timestamp, vital.o2_sat);
    }
    renderFreshness();
}

function displayPrediction(pred) {
    shownPrediction = accept(shownPrediction, pred);
    renderFreshness();
}

/** Runs every second: data turns stale without any message saying so. */
function renderFreshness() {
    let stale = true;
    if (shownVital) {
        const age = ageMs(shownVital, shownVital.data.timestamp);
        stale = age > STALE_AFTER_MS;
        const time = new Date(shownVital.data.timestamp).toLocaleTimeString();
        setText('lastUpdate', `${stale ? '⚠ Stale data. ' : ''}Sampled ${time}, ${formatAge(age)} ago`);
    }
    document.body.classList.toggle('stale', stale);
    renderPrediction();
}

/** Why the latest prediction must not be shown, or '' if it may be. */
function predictionHiddenReason() {
    if (!shownPrediction) return 'No prediction';
    const pred = shownPrediction.data;
    if (ageMs(shownPrediction, pred.vitals_timestamp ?? pred.timestamp) > STALE_AFTER_MS) {
        return 'Prediction is stale';
    }
    if (!shownVital || (pred.patient_id ?? null) !== (shownVital.data.patient_id ?? null)) {
        return 'No prediction for this patient';
    }
    return '';
}

function renderPrediction() {
    const hidden = predictionHiddenReason();
    const card = document.getElementById('riskCard');
    if (hidden) {
        card.className = 'card risk-card';
        setText('riskLevel', '---');
        setText('riskScore', hidden);
        setText('riskConfidence', '');
        return;
    }
    const pred = shownPrediction.data;
    const level = pred.risk_level || 'UNKNOWN';
    card.className = `card risk-card risk-${level}`;
    setText('riskLevel', level);
    setText('riskScore', `Score: ${fixed(pred.risk_score, 1)}`);
    setText('riskConfidence',
        `Confidence: ${pred.confidence != null ? (pred.confidence * 100).toFixed(0) + '%' : '---'}`);
}

// ── WebSocket ─────────────────────────────────────────────────────
function connectWebSocket() {
    if (wsConnection) { wsConnection.close(); }
    try {
        wsConnection = new WebSocket(WS_URL);
    } catch (e) {
        scheduleReconnect();
        return;
    }

    wsConnection.onopen = () => {
        document.getElementById('wsStatus').className = 'status-indicator status-connected';
        document.getElementById('wsStatus').textContent = '🟢 WebSocket: Connected';
        document.getElementById('wsStatusText').textContent = 'Connected';
        document.getElementById('wsStatusText').style.color = '#4ade80';
        if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null; }
    };

    wsConnection.onmessage = (event) => {
        try {
            const msg = JSON.parse(event.data);
            if (msg.type === 'vital') displayVital(msg.data);
            else if (msg.type === 'prediction') displayPrediction(msg.data);
            else if (msg.type === 'alert') addLiveAlert(msg.data);
        } catch (e) { console.error('WS parse error:', e); }
    };

    wsConnection.onclose = () => {
        document.getElementById('wsStatus').className = 'status-indicator status-disconnected';
        document.getElementById('wsStatus').textContent = '⚪ WebSocket: Disconnected';
        document.getElementById('wsStatusText').textContent = 'Disconnected';
        document.getElementById('wsStatusText').style.color = '#f87171';
        scheduleReconnect();
    };

    wsConnection.onerror = () => { wsConnection.close(); };
}

function scheduleReconnect() {
    if (!reconnectTimer) {
        reconnectTimer = setTimeout(() => { reconnectTimer = null; connectWebSocket(); }, 5000);
    }
}

// ── REST API calls ────────────────────────────────────────────────
/** fetch() that also learns the server clock, so a wrong browser clock cannot hide old data. */
async function apiFetch(url, options) {
    const res = await fetch(url, options);
    const serverTime = Date.parse(res.headers.get('Date'));
    if (!Number.isNaN(serverTime)) clockOffsetMs = serverTime - Date.now();
    return res;
}

async function loadLatestData() {
    try {
        const [vRes, pRes] = await Promise.all([
            apiFetch(`${API_BASE}/vitals/latest`),
            apiFetch(`${API_BASE}/predictions/latest`)
        ]);
        // The stream is authoritative while it is open; this only fills the gaps.
        const streaming = wsConnection && wsConnection.readyState === WebSocket.OPEN;
        if (vRes.ok && !(streaming && shownVital)) displayVital(await vRes.json());
        if (pRes.ok && !(streaming && shownPrediction)) displayPrediction(await pRes.json());
    } catch (e) { /* ignore – WebSocket is primary */ }
}

function sameAlert(a, b) {
    return a.alert_type === b.alert_type && a.patient_id === b.patient_id
        && a.sample_timestamp === b.sample_timestamp;
}

/** Show an alert as soon as it is raised; the stored list may lag or be unavailable. */
function addLiveAlert(alert) {
    if (liveAlerts.concat(storedAlerts).some(a => sameAlert(a, alert))) return;
    liveAlerts = [alert, ...liveAlerts].slice(0, MAX_LIVE_ALERTS);
    renderAlerts();
    setTimeout(loadAlerts, 1_500);  // normally stored by then
}

async function loadAlerts() {
    try {
        const res = await apiFetch(`${API_BASE}/alerts?acknowledged=false&limit=10`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        storedAlerts = await res.json();
        liveAlerts = liveAlerts.filter(live => !storedAlerts.some(a => sameAlert(a, live)));
        alertListFailed = false;
    } catch (e) {
        alertListFailed = true;
    }
    renderAlerts();
}

function alertItem(alert, note, buttonText, onClick) {
    const div = document.createElement('div');
    div.className = `alert-item severity-${alert.severity}`;

    const span = document.createElement('span');
    const patient = alert.patient_id ? `${alert.patient_id}: ` : '';
    span.textContent = `${patient}${alert.message}${note}`;  // textContent prevents XSS

    const btn = document.createElement('button');
    btn.className = 'btn-ack';
    btn.textContent = buttonText;
    btn.addEventListener('click', onClick);

    div.appendChild(span);
    div.appendChild(btn);
    return div;
}

function renderAlerts() {
    setText('alertCount', liveAlerts.length + storedAlerts.length);
    const container = document.getElementById('alertsList');
    container.textContent = '';
    if (alertListFailed) {
        const warning = document.createElement('div');
        warning.textContent = '⚠ Stored alerts are unavailable';
        container.appendChild(warning);
    } else if (liveAlerts.length + storedAlerts.length === 0) {
        container.textContent = 'No active alerts';
    }
    liveAlerts.forEach(a => container.appendChild(alertItem(a, ' (not stored yet)', 'Dismiss', () => {
        liveAlerts = liveAlerts.filter(other => other !== a);
        renderAlerts();
    })));
    storedAlerts.forEach(a => container.appendChild(
        alertItem(a, '', 'Ack', () => acknowledgeAlert(a.id))));
}

async function acknowledgeAlert(id) {
    await fetch(`${API_BASE}/alerts/${id}/acknowledge`, { method: 'POST' });
    loadAlerts();
}

function showDependency(id, state) {
    const element = document.getElementById(id);
    element.textContent = state === 'connected' ? '✓ Connected' : state ? '✗ Disconnected' : 'Unknown';
    element.style.color = state === 'connected' ? '#4ade80' : state ? '#f87171' : 'gray';
}

async function loadSystemStatus() {
    let health = {};
    let ok = false;
    try {
        const res = await apiFetch('/health');
        ok = res.ok;
        if (ok) health = await res.json();
    } catch (e) {
        ok = false;
    }
    const api = document.getElementById('apiStatus');
    api.textContent = ok ? '✓ Running' : '✗ Offline';
    api.style.color = ok ? '#4ade80' : '#f87171';
    showDependency('mqttStatus', health.mqtt);
    showDependency('dbStatus', health.database);
}

async function refreshCharts() {
    try {
        const [hrRes, o2Res] = await Promise.all([
            fetch(`${API_BASE}/analytics/trends?metric=hr&hours=24`),
            fetch(`${API_BASE}/analytics/trends?metric=o2_sat&hours=24`)
        ]);
        if (hrRes.ok) {
            const pts = await hrRes.json();
            hrChart.data.labels = pts.map(p => new Date(p.timestamp).toLocaleTimeString());
            hrChart.data.datasets[0].data = pts.map(p => p.value);
            hrChart.update();
        }
        if (o2Res.ok) {
            const pts = await o2Res.json();
            o2Chart.data.labels = pts.map(p => new Date(p.timestamp).toLocaleTimeString());
            o2Chart.data.datasets[0].data = pts.map(p => p.value);
            o2Chart.update();
        }
    } catch (e) { console.error('Chart refresh error:', e); }
}

// ── Bootstrap ─────────────────────────────────────────────────────
const _intervals = [];

window.addEventListener('load', () => {
    initCharts();
    connectWebSocket();
    loadLatestData();
    loadAlerts();
    loadSystemStatus();
    refreshCharts();

    // Periodic REST fallback & alert polling
    _intervals.push(setInterval(renderFreshness, 1_000));
    _intervals.push(setInterval(loadLatestData, 30_000));
    _intervals.push(setInterval(loadAlerts, 15_000));
    _intervals.push(setInterval(loadSystemStatus, 30_000));
    _intervals.push(setInterval(refreshCharts, 300_000));  // Every 5 min
});

window.addEventListener('unload', () => {
    _intervals.forEach(clearInterval);
    if (wsConnection) wsConnection.close();
});
