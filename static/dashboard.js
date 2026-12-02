// =====================================================
// CLEAN DASHBOARD PHASE 2 
// =====================================================

let map;
let allTraps = [];
let allGroups = [];
let allTrapGroups = [];
let allTrapTypes = [];
let selectedGroups = new Set();
let sortColumn = 'name';
let sortAsc = true;
let baseLayers = {};
let currentLayer = null;
let topo50;
let topo250;
let currentBase = 'topo'; // or 'street' if you want default street
let heatmapLayer = null;
let heatmapVisible = false;
let trapTimeframeDays = 0; // 0 = all time
window.eventTimeRange = 'all';
let customStart = null;
let customEnd = null;
let currentPage = 1; // used for Events on Dashboard page
let pageSize = 25; // used for Events on Dashboard page
let lastTotalEvents = 0; // used for Events on Dashboard page
let currentTrapPage = 1;
let lastTrapTotal = 0;
const trapsPerPage = 25;
let currentUser = null;
let currentRole = null;
let selectedGPXFile = null;
const markers = {};
let selectedEventTypes = [];
let selectedDashboardEventTypes = [];
const debouncedTrapSearch = (() => {
    let timer;
    return (val) => {
        clearTimeout(timer);
        timer = setTimeout(() => onTrapSearch(val), 300);
    };
})();

// -----------------------------
// MODALS 
// -----------------------------

async function showModal(modalId) {
    const el = document.getElementById(modalId);
    if (!el) return;

    el.classList.add('active');

    // 🔥 Attach handlers WHEN modal opens
    if (modalId === 'importModal') {
        setupGPXUpload();
        loadGroupsForGPXDropdown();
    }

    if (modalId === 'addTrapModal' || modalId === 'assignGroupModal') {
        await loadGroupsForDropdown?.();
    }
}


function closeModal(modalId) {
    const el = document.getElementById(modalId);
    if (!el) return;

    el.classList.remove('active');
}


async function loadGroupsForDropdown() {
    const selects = [
        document.getElementById('newTrapGroup'),
        document.getElementById('assignToGroup')
    ];
    const trapTypeSelect = document.getElementById('newTrapType');

    try {
        const [groupsRes, typesRes] = await Promise.all([
            fetch('/api/trap_groups'),
            fetch('/api/trap_types')
        ]);

        allTrapGroups = await groupsRes.json();
        allTrapTypes = await typesRes.json();
    } catch (e) {
        console.error('Failed to load trap lookup options', e);
        allTrapGroups = ['Ungrouped'];
        allTrapTypes = ['Good Nature A24'];
    }

    selects.forEach(select => {
        if (!select) return;

        select.innerHTML = '';
        const options = allTrapGroups.length ? allTrapGroups : ['Ungrouped'];
        options.forEach(group => {
            const opt = document.createElement('option');
            opt.value = group;
            opt.textContent = group;
            select.appendChild(opt);
        });
    });

    if (trapTypeSelect) {
        trapTypeSelect.innerHTML = '';
        const options = allTrapTypes.length ? allTrapTypes : ['Good Nature A24'];
        options.forEach(type => {
            const opt = document.createElement('option');
            opt.value = type;
            opt.textContent = type;
            trapTypeSelect.appendChild(opt);
        });
    }
}

// -----------------------------
// SAFE NORMALISATION
// -----------------------------
function safeTrap(t) {
    return {
        id: t.node_id,   // ensure always present
        node_id: t.node_id, // keep raw too (important fix)
        name: t.name || t.node_id,
        group: t.group_name || 'Ungrouped',
        lat: t.latitude,
        lon: t.longitude,
        battery: t.battery_level,
        lastSeen: t.last_seen,
        source: t.source,
        state: t.current_state,
        total_strikes: t.total_strikes,
        last_synced: t.last_synced,
        last_strike: t.last_strike
    };
}

function getTrapSyncColor(stateValue, lastSynced) {
    switch (stateValue) {
        case 'Active':         return '#28a745';  // green
        case 'No Recent Sync': return '#e67e22';  // orange
        case 'Failed':         return '#e74c3c';  // red
        case 'Abandoned':
        case 'Misnamed':
        case 'Never Synced':
        case 'UNKNOWN':
        default:
            // Fallback: compute from last_synced for nodes not yet migrated
            if (!lastSynced) return '#95a5a6';
            const nowSeconds = Date.now() / 1000;
            const age = nowSeconds - lastSynced;
            if (age <= 6 * 30 * 86400)  return '#28a745';
            if (age <= 12 * 30 * 86400) return '#e67e22';
            return '#e74c3c';
    }
}
// -----------------------------
// MAP
// -----------------------------

function initMap() {
    if (map) return;
    const el = document.getElementById('map');
    if (!el) return;

    // -----------------------------
    // CREATE MAP
    // -----------------------------

    map = L.map('map').setView([-45.39, 167.47], 13);

    streetLayer = L.tileLayer(
        '/tile_proxy/osm/{z}/{x}/{y}.png',
        { attribution: '© OpenStreetMap contributors' }
    );
    satelliteLayer = L.tileLayer(
        'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
        { attribution: 'Tiles © Esri' }
    );
    topo50 = L.tileLayer(
        '/tile_proxy/linz50/{z}/{x}/{y}.png',
        { attribution: '© LINZ Topo50', maxZoom: 18 }
    );
    topo250 = L.tileLayer(
        '/tile_proxy/linz250/{z}/{x}/{y}.png',
        { attribution: '© LINZ Topo250', maxZoom: 16 }
    );

    currentBase = 'topo';
    currentLayer = null;
    updateTopoLayer();
    map.on('zoom', updateTopoLayer);
    updateTopoLayer();
}
 function getTopoLayer() {
    if (!map) return null;

    return map.getZoom() >= 12 ? topo50 : topo250;
}

function updateTopoLayer() {
    if (!map || currentBase !== 'topo') return;

    const newLayer = getTopoLayer();
    if (!newLayer) return;

    // ✅ CRITICAL FIX: do nothing if same layer
    if (currentLayer === newLayer) return;

    if (currentLayer) {
        map.removeLayer(currentLayer);
    }

    currentLayer = newLayer;
    map.addLayer(currentLayer);
}

function toggleMapMaximise() {
    const panel = document.getElementById('mapPanel');
    const controls = document.getElementById('trapTimelineControls');
    const maxBtn = document.getElementById('mapMaximiseBtn');
    const minBtn = document.getElementById('mapMinimiseBtn');
    const isMaximised = panel.classList.toggle('map-maximised');
    if (controls) controls.classList.toggle('controls-maximised', isMaximised);
    maxBtn.style.display = isMaximised ? 'none' : '';
    minBtn.style.display = isMaximised ? '' : 'none';
    // Invalidate Leaflet size so tiles redraw correctly
    setTimeout(() => map.invalidateSize(), 100);
}

// Close maximised map on Escape key
document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
        const panel = document.getElementById('mapPanel');
        if (panel.classList.contains('map-maximised')) {
            toggleMapMaximise();
        }
    }
});

function setMapView(view) {
    if (!map) return;
    if (currentLayer) {
        map.removeLayer(currentLayer);
        currentLayer = null;
    }
    currentBase = view;

    // const bgColors = { street: '#f2efe9', satellite: '#1a1a2e', topo: '#aad3df' };
    //    map.getContainer().style.backgroundColor = bgColors[view] || '#aad3df';

    // Toggle satellite class for tile gap CSS fix
    const mapEl = document.getElementById('map');
    if (mapEl) {
        mapEl.classList.toggle('satellite-active', view === 'satellite');
    }

    if (view === 'street') {
        currentLayer = streetLayer;
    } else if (view === 'satellite') {
        currentLayer = satelliteLayer;
    } else if (view === 'topo') {
        updateTopoLayer();
        return;
    }
    if (currentLayer) {
        map.addLayer(currentLayer);
    }
}

// -----------------------------
// PAGE NAV
// -----------------------------
async function showPage(pageId, el) {
    document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
    document.querySelectorAll('.menu-item').forEach(m => m.classList.remove('active'));

    const page = document.getElementById(pageId);

    if (!page) return;

    page.classList.add('active');

    if (el) el.closest('.menu-item')?.classList.add('active');

    if (pageId === 'traps') {
        initMap();
        loadTraps(currentTrapPage);
        loadMapTraps();
        initTrapTimeline();
        setTimeout(() => map?.invalidateSize(), 150);
    }

    if (pageId === 'dashboard') loadDashboard();
    if (pageId === 'groups') loadGroups();
    if (pageId === 'analytics') {
        buildTimeframeOptions();
        await loadEventTypes();
        loadAnalytics();
    }
    if (pageId === 'settings') {
    populateExportEventTypes();
    loadSettings();
    setupCSVUpload();
    loadUsers();
    }
}

// -----------------------------
// DASHBOARD
// -----------------------------
async function loadDashboard() {
    console.log("LOAD DASHBOARD TRIGGERED");

    const eventTimeRange = document.getElementById('eventTimeRange')?.value || '24h';

    const eventTypes =
        selectedDashboardEventTypes.join(',');

    const res = await fetch(
        `/api/dashboard_stats?range=${eventTimeRange}&event_types=${encodeURIComponent(eventTypes)}&page=${currentPage}&page_size=${pageSize}`
    );

    const data = await res.json();

    lastTotalEvents = data.total_events || 0;
    // currentUser = data.current_user;
    // currentRole = data.current_role;

    const _set = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
    _set('totalTraps', data.total_traps || 0);
    _set('activeTraps', data.active_traps || 0);
    _set('triggeredTraps', data.triggered_traps || 0);
    _set('eventsToday', data.events_today || 0);
    _set('eventTotalCount', `(${data.total_events || 0} events)`);

    const tbody = document.getElementById('recentEventsBody');
    tbody.innerHTML = '';

    (data.recent_events || []).forEach(e => {
        const tr = tbody.insertRow();
        tr.innerHTML = `
            <td>${e.trap_name || '-'}</td>
            <td>${e.group_name || '-'}</td>
            <td>${new Date(e.event_time * 1000).toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' }).replace(/ /g, '-') }</td>
            <td>${e.event_type || '-'}</td>
            <td>${e.chirp_status || '-'}</td>
            <td>${e.gas_status || '-'}</td>
            <td>${e.lure_status || '-'}</td>
        `;
    });
    document.getElementById('pageInfo').textContent =
    `Page ${data.page} of ${Math.ceil(data.total_events / data.page_size)}`;
}

// Event Pagination

function nextPage() {
    const totalPages = Math.ceil(lastTotalEvents / pageSize);
    if (currentPage < totalPages) {
        currentPage++;
        loadDashboard();
    }
}

function prevPage() {
    if (currentPage > 1) {
        currentPage--;
        loadDashboard();
    }
}

// -----------------------------
// TRAPS
// -----------------------------

async function loadTraps(page = 1) {
    // Build URL with optional group filter
    // Map JS sort column names to DB column names
    const sortColMap = {
        'name': 'name',
        'group': 'group_name',
        'state': 'current_state',
        'lastSynced': 'last_synced',
        'lastStrike': 'last_strike',
        'totalStrikes': 'total_strikes'
    };
    const dbSortCol = sortColMap[sortColumn] || 'name';
    const dbSortDir = sortAsc ? 'asc' : 'desc';
    let url = `/api/nodes?page=${page}&page_size=25&sort_column=${dbSortCol}&sort_dir=${dbSortDir}`;

    if (selectedGroups && selectedGroups.size > 0) {
        const groupList = [...selectedGroups].join(',');
        url += `&group=${encodeURIComponent(groupList)}`;
    }
    const search = document.getElementById('trapSearch')?.value?.trim();
    if (search) url += `&search=${encodeURIComponent(search)}`;
    const res = await fetch(url);
    const data = await res.json();
    allTraps = data.nodes;
    lastTrapTotal = data.total_nodes;
    currentTrapPage = data.page;
    if (!map) initMap();
    renderTraps();
    document.getElementById('trapCount').textContent = lastTrapTotal;
}

async function loadMapTraps() {
    // Always fetch ALL traps for the map — independent of table pagination
    const res = await fetch('/api/nodes_map');
    const traps = await res.json();
    window._allMapTraps = traps; // store for marker colour updates
    // Clear existing markers
    Object.values(markers).forEach(m => map?.removeLayer(m));
    Object.keys(markers).forEach(k => delete markers[k]);

    // Detect exact-duplicate coordinates and nudge each into a small circle
    // around the true point so every marker stays independently visible/clickable.
    const coordGroups = {};
    traps.forEach(t => {
        if (t.latitude == null || t.longitude == null) return;
        const key = `${t.latitude.toFixed(6)},${t.longitude.toFixed(6)}`;
        (coordGroups[key] = coordGroups[key] || []).push(t);
    });
    const offsetMeters = 3; // spacing between co-located markers
    Object.values(coordGroups).forEach(group => {
        if (group.length < 2) return;
        const metersPerDegLat = 111320;
        group.forEach((t, idx) => {
            const angle = (2 * Math.PI * idx) / group.length;
            const dLat = (offsetMeters * Math.cos(angle)) / metersPerDegLat;
            const metersPerDegLon = metersPerDegLat * Math.cos(t.latitude * Math.PI / 180);
            const dLon = (offsetMeters * Math.sin(angle)) / metersPerDegLon;
            t._mapLat = t.latitude + dLat;
            t._mapLon = t.longitude + dLon;
        });
    });

    traps.forEach(t => {
        const trap = safeTrap(t);
        if (!map || !trap.lat || !trap.lon) return;
        const plotLat = t._mapLat ?? trap.lat;
        const plotLon = t._mapLon ?? trap.lon;
        const color = getTrapSyncColor(trap.state, trap.last_synced);
        const isOffline = (color === '#95a5a6'); // grey — Offline/Abandoned/Misnamed/never-synced
        const icon = L.divIcon({
            className: '',
            html: `<div style="width:14px;height:14px;background:${color};border-radius:50%;border:2px solid #fff;box-shadow:0 1px 3px rgba(0,0,0,0.4)"></div>`
        });
        const m = L.marker([plotLat, plotLon], {icon, zIndexOffset: isOffline ? -1000 : 0}).addTo(map);
        const lastSync = trap.last_synced
            ? new Date(trap.last_synced * 1000).toLocaleDateString('en-NZ', {day:'2-digit', month:'short', year:'numeric'})
            : 'Unknown';
        const strikes = (trap.total_strikes !== null && trap.total_strikes !== undefined)
            ? trap.total_strikes : '—';
        m.bindPopup(`
            <b>${trap.name}</b><br>
            All Time Strikes: ${strikes}<br>
            <span style="color:${color};">●</span> Last Sync: ${lastSync}<br>
            <a href="#" onclick="event.preventDefault(); openTrapEvents('${trap.id}');" style="color:#2980b9;">View History</a>
        `);
        markers[trap.id] = m;
    }); // closes traps.forEach

    if (map && Object.keys(markers).length) {
        try {
            map.fitBounds(L.featureGroup(Object.values(markers)).getBounds().pad(0.2));
        } catch(e) {}
    }

    // Refresh heatmap if visible
    if (heatmapVisible) {
        await refreshHeatmap();
    }
}

function highlightSearchMarkers(matchedIds) {
    // Build a quick lookup from node_id -> raw trap data
    const trapLookup = {};
    (window._allMapTraps || []).forEach(t => {
        trapLookup[t.node_id] = t;
    });

    Object.entries(markers).forEach(([nodeId, marker]) => {
        const trap = trapLookup[nodeId];
        if (!trap) return;

        let color, size, border;

        if (matchedIds === null) {
            // Restore original sync-health colour
            color = getTrapSyncColor(trap.current_state, trap.last_synced);
            size = '14px';
            border = '2px';

        } else if (matchedIds.has(nodeId)) {
            // Matched — blue and slightly larger
            color = '#3498db';
            size = '18px';
            border = '3px';
        } else {
            // Not matched — grey and smaller
            color = '#ccc';
            size = '10px';
            border = '2px';
        }

        marker.setIcon(L.divIcon({
            className: '',
            html: `<div style="
                width:${size};
                height:${size};
                background:${color};
                border-radius:50%;
                border:${border} solid #fff;
                box-shadow:0 1px 3px rgba(0,0,0,0.4);
                transition:all 0.2s ease;
            "></div>`
        }));
    });
}

// Trap timeline slider state
let trapTimelineMin = 0;      // Unix ts — earliest event in DB
let trapTimelineMax = 0;      // Unix ts — latest event in DB
let trapSliderAllTime = true; // true = no filter applied
const TRAP_WINDOW_SECONDS = 365 * 24 * 3600; // 12-month rolling window

async function initTrapTimeline() {
    try {
        const res = await fetch('/api/analytics/range_limits');
        const range = await res.json();
        if (!range.min || !range.max) return;

        trapTimelineMin = range.min;
        trapTimelineMax = range.max;

        // Set slider labels
        const fmt = ts => new Date(ts * 1000).toLocaleDateString('en-NZ', { month: 'short', year: 'numeric' });
        document.getElementById('trapSliderMinLabel').textContent = fmt(trapTimelineMin);
        document.getElementById('trapSliderMaxLabel').textContent = fmt(trapTimelineMax);

        // Default: all time, slider at start
        setTrapAllTime();
        // Keep hidden until heatmap is activated
        const timeline = document.getElementById('trapTimelineControls');
        if (timeline) timeline.style.display = 'none';
    } catch(e) {
        console.warn('Could not load trap timeline range:', e);
    }
}

function setTrapAllTime() {
    trapSliderAllTime = true;
    trapTimeframeDays = 0;

    const slider = document.getElementById('trapTimelineSlider');
    if (slider) slider.value = 0;

    document.getElementById('trapTimelineLabel').textContent = 'All Time';
    document.getElementById('trapWindowLabel').textContent = '';

    const btn = document.getElementById('trapAllTimeBtn');
    if (btn) { btn.classList.remove('btn-secondary'); btn.classList.add('btn-success'); }

    if (heatmapVisible) refreshHeatmap();
}

function onTrapSliderInput(val) {
    // Called on every drag movement — update labels only, no fetch
    trapSliderAllTime = false;

    const btn = document.getElementById('trapAllTimeBtn');
    if (btn) { btn.classList.remove('btn-success'); btn.classList.add('btn-secondary'); }

    const { windowStart, windowEnd } = getTrapWindow(parseInt(val));
    const fmt = ts => new Date(ts * 1000).toLocaleDateString('en-NZ', { month: 'short', year: 'numeric' });

    document.getElementById('trapTimelineLabel').textContent =
        `${fmt(windowStart)} – ${fmt(windowEnd)}`;
    document.getElementById('trapWindowLabel').textContent = '12-month window';
}

async function onTrapSliderChange(val) {
    // Called on release (or by play loop) — refresh heatmap
    trapSliderAllTime = false;
    const { windowStart } = getTrapWindow(parseInt(val));
    const nowSeconds = Math.floor(Date.now() / 1000);
    trapTimeframeDays = Math.ceil((nowSeconds - windowStart) / 86400);
    if (heatmapVisible) await refreshHeatmap();
}

function getTrapWindow(sliderVal) {
    // sliderVal 0-100 maps to trapTimelineMin..trapTimelineMax
    // Returns the start and end of the 12-month window ending at the slider position
    const range = trapTimelineMax - trapTimelineMin;
    const windowEnd = trapTimelineMin + Math.round((sliderVal / 100) * range);
    const windowStart = windowEnd - TRAP_WINDOW_SECONDS;
    return { windowStart, windowEnd };
}

let trapPlayInterval = null;
let trapPlaying = false;
const TRAP_PLAY_STEP = 3;       // slider units to advance per step (0-100 range)
const TRAP_PLAY_INTERVAL = 500; // ms between steps

function toggleTrapPlay() {
    if (trapPlaying) {
        stopTrapPlay();
    } else {
        startTrapPlay();
    }
}

function startTrapPlay() {
    const slider = document.getElementById('trapTimelineSlider');
    if (!slider) return;

    // If at all-time or slider is at max, start from the beginning
    if (trapSliderAllTime || parseInt(slider.value) >= 100) {
        slider.value = 0;
        onTrapSliderInput(0);
        onTrapSliderChange(0);
    }

    trapPlaying = true;
    const btn = document.getElementById('trapPlayBtn');
    if (btn) btn.textContent = '⏸';

    trapPlayInterval = setInterval(async () => {
        const slider = document.getElementById('trapTimelineSlider');
        if (!slider) { stopTrapPlay(); return; }

        const current = parseInt(slider.value);
        const next = current + TRAP_PLAY_STEP;

        if (next > 100) {
            // Reached the end — stop
            slider.value = 100;
            onTrapSliderInput(100);
            await onTrapSliderChange(100);
            stopTrapPlay();
            return;
        }

        slider.value = next;
        onTrapSliderInput(next);
        await onTrapSliderChange(next);

    }, TRAP_PLAY_INTERVAL);
}

function stopTrapPlay() {
    if (trapPlayInterval) {
        clearInterval(trapPlayInterval);
        trapPlayInterval = null;
    }
    trapPlaying = false;
    const btn = document.getElementById('trapPlayBtn');
    if (btn) btn.textContent = '▶';
}

async function toggleHeatmap() {
    const btn = document.getElementById('heatmapToggleBtn');
    
    const controls = document.getElementById('heatmapControls');
    const timeline = document.getElementById('trapTimelineControls');
    if (heatmapVisible) {
        // Turning off — stop playback, hide controls
        stopTrapPlay();
        if (heatmapLayer) {
            map.removeLayer(heatmapLayer);
            heatmapLayer = null;
        }
        heatmapVisible = false;
        if (btn) { btn.classList.remove('btn-warning'); btn.classList.add('btn-secondary'); }
        if (controls) controls.style.display = 'none';
        if (timeline) timeline.style.display = 'none';
    } else {
        heatmapVisible = true;
        if (btn) { btn.classList.remove('btn-secondary'); btn.classList.add('btn-warning'); }
        if (controls) controls.style.display = 'flex';
        if (timeline) timeline.style.display = 'flex';
        await refreshHeatmap();
    }
}

async function refreshHeatmap() {
    if (!map) return;
    let url;
    if (trapSliderAllTime || trapTimeframeDays === 0) {
        url = '/api/nodes_heatmap';
    } else {
        const slider = document.getElementById('trapTimelineSlider');
        const sliderVal = slider ? parseInt(slider.value) : 100;
        if (sliderVal === 100) {
            // Slider at far right = most recent 12 months
            url = `/api/nodes_heatmap?days=${trapTimeframeDays}`;
        } else {
            const { windowStart, windowEnd } = getTrapWindow(sliderVal);
            url = `/api/nodes_heatmap?from_ts=${windowStart}&to_ts=${windowEnd}`;
        }
    }

    let points;
    try {
        const res = await fetch(url);
        points = await res.json();
    } catch(e) {
        console.error('Heatmap fetch failed:', e);
        return;
    }

    if (heatmapLayer) {
        map.removeLayer(heatmapLayer);
        heatmapLayer = null;
    }

    if (!points || !points.length) {
        console.warn('Heatmap: no data points returned');
        return;
    }

    const intensityVal = parseInt(document.getElementById('heatmapIntensity')?.value || 7);
    // const radius     = 25 + (intensityVal * 7);      // 32-95
    // const blur       = 20 + (intensityVal * 5);      // 25-70
    // const minOpacity = 0.5 + (intensityVal * 0.04);  // 0.54-0.9
    // const leafletMax = 1.1 - (intensityVal * 0.08);  // 1.02 down to 0.30
    const radius     = Math.min(18 + (intensityVal * 3), 40);  // 21-40, capped at 40
    const blur       = Math.min(12 + (intensityVal * 2), 30);  // 14-30, capped at 30
    const minOpacity = 0.3 + (intensityVal * 0.03);            // 0.33-0.60
    const leafletMax = 1.3 - (intensityVal * 0.08);            // 1.22 down to 0.50

    const maxCount = Math.max(...points.map(p => p.count));

    const heatData = points.map(p => {
        const normalized = p.count / maxCount;
        const boosted = 0.4 + (normalized * 0.6);    // 0.4..1.0
        return [p.lat, p.lon, boosted];
    });

    heatmapLayer = L.heatLayer(heatData, {
        radius,
        blur,
        minOpacity,
        max: leafletMax,
        gradient: {
            0.0:  '#0000ff',
            0.4:  '#00ff00',
            0.65: '#ffff00',
            0.85: '#ff6600',
            1.0:  '#ff0000'
        }
    }).addTo(map);

    console.log(`Heatmap: ${points.length} pts, maxCount=${maxCount}, leafletMax=${leafletMax.toFixed(2)}, radius=${radius}, intensity=${intensityVal}`);
}

function onHeatmapIntensityChange(val) {
    document.getElementById('heatmapIntensityVal').textContent = val;
    if (heatmapVisible) refreshHeatmap();
}


function renderTraps(traps = allTraps) {

    const deleteBtn = document.getElementById('bulkEditBtn');
    if (deleteBtn) deleteBtn.style.display = 'none';
    closeBulkEditMenu();

    const tbody = document.getElementById('trapsBody');
    if (!tbody) return;

    tbody.innerHTML = '';

    // Group filter is applied server-side in loadTraps — no client-side filter needed
    // APPLY GROUP FILTER
    // if (selectedGroups && selectedGroups.size > 0) {
    //    traps = traps.filter(t => selectedGroups.has(t.group));
    // }

    // SORT

    traps.sort((a, b) => {
        let av, bv;
        if (sortColumn === 'lastSeen') {
            av = a.last_seen || 0;
            bv = b.last_seen || 0;
            return sortAsc ? av - bv : bv - av;
        }
        if (sortColumn === 'group') {
            av = (a.group || '').toLowerCase();
            bv = (b.group || '').toLowerCase();
        } else if (sortColumn === 'state') {
            av = (a.state || '').toLowerCase();
            bv = (b.state || '').toLowerCase();
        } else {
            av = (a[sortColumn] || '').toString().toLowerCase();
            bv = (b[sortColumn] || '').toString().toLowerCase();
        }
        if (av < bv) return sortAsc ? -1 : 1;
        if (av > bv) return sortAsc ? 1 : -1;
        return 0;
    });

    const totalPages = Math.ceil(lastTrapTotal / trapsPerPage);

    // PAGINATION CONTROLS
    let pager = document.getElementById('trapsPager');
    if (!pager) {
        pager = document.createElement('div');
        pager.id = 'trapsPager';
        pager.style = `
            display:flex;
            gap:10px;
            justify-content:center;
            align-items:center;
            margin:10px 0;
        `;
        document.getElementById('trapsTable').after(pager);
    }

    pager.innerHTML = `
        <button class="btn btn-secondary"
            onclick="prevTrapsPage()"
            ${currentTrapPage === 1 ? 'disabled' : ''}>
            Prev
        </button>
        <button class="btn btn-secondary"
            onclick="nextTrapsPage()"
            ${currentTrapPage >= totalPages ? 'disabled' : ''}>
            Next
        </button>
        <span style="margin-left:10px;">
            Page ${currentTrapPage} of ${totalPages || 1}
        </span>
    `;

    // COUNT — show filtered note if group filter active, else leave total set by loadTraps
    if (selectedGroups && selectedGroups.size > 0) {
        document.getElementById('trapCount').textContent = `${traps.length} (filtered)`;
    }

    traps.forEach(t => {

        const trap = safeTrap(t);
        const tr = tbody.insertRow();
        tr.style.cursor = 'pointer';

        const statusClass = trap.state === 'TRIGGERED'
            ? 'status-triggered'
            : trap.source === 'gpx'
                ? 'status-gpx'
                : 'status-armed';

        const batteryDisplay =
            trap.battery !== null && trap.battery !== undefined && trap.battery !== ''
                ? `${trap.battery}%`
                : '?%';

        const strikesDisplay =
            trap.total_strikes !== null && trap.total_strikes !== undefined
                ? trap.total_strikes
                : '—';

        const lastStrikeDisplay =
            trap.last_strike !== null && trap.last_strike !== undefined
                ? formatDate(trap.last_strike)
                : 'Never';        

        const groupColorRaw = (allGroups.find(g => g.name === trap.group)?.color) || '#95a5a6';
        // Convert hex to pastel background (mix with white at 75%) and dark text
        function hexToRgb(hex) {
            const r = parseInt(hex.slice(1,3),16);
            const g = parseInt(hex.slice(3,5),16);
            const b = parseInt(hex.slice(5,7),16);
            return [r,g,b];
        }
        const [r,g,b] = hexToRgb(groupColorRaw);
        const pastelBg = `rgb(${Math.round(r*0.35+255*0.65)},${Math.round(g*0.35+255*0.65)},${Math.round(b*0.35+255*0.65)})`;
        const darkText = `rgb(${Math.round(r*0.4)},${Math.round(g*0.4)},${Math.round(b*0.4)})`;

        tr.innerHTML = `
            <td><input type="checkbox" class="trap-checkbox" value="${trap.id}" onchange="updateDeleteButton()"></td>
            <td><a href="#" onclick="event.preventDefault(); openTrapEvents('${trap.id}');" style="color:#2c3e50; text-decoration:underline; cursor:pointer;">${trap.name}</a></td>
            <td><span class="group-badge" style="background:${pastelBg}; color:${darkText};">${trap.group}</span></td>
            <td><span class="status-badge ${statusClass}">${trap.state || 'Unknown'}</span></td>
            <td>${lastStrikeDisplay}</td>
            <td>${strikesDisplay}</td>
            <td>${trap.last_synced ? formatDate(trap.last_synced) : 'Never'}</td>
            <td>
                <button onclick="openTrapEvents('${trap.id}')">
                    <i class="fas fa-search"></i>
                </button>
                ${['superuser','project_admin','admin'].includes(currentRole) ? `
                <button onclick="openEditTrap('${trap.id}')">
                    <i class="fas fa-edit"></i>
                </button>
                <button onclick="deleteTrap('${trap.id}')">
                    <i class="fas fa-trash"></i>
                </button>` : ''}
            </td>
        `;
    });
}

async function onTrapSearch(query) {
    const clearBtn = document.getElementById('trapSearchClearBtn');
    query = query.trim();

    if (!query) {
        clearTrapSearch();
        return;
    }

   if (clearBtn) clearBtn.style.display = 'inline-flex';

    // Load the first page of paginated, sorted search results — loadTraps reads
    // the search input value directly and includes it in the request
    currentTrapPage = 1;
    await loadTraps(1);
    document.getElementById('trapCount').textContent = `${lastTrapTotal} (filtered)`;

    // For map highlighting/zoom, match against ALL map traps, not just the current table page
    const queryLower = query.toLowerCase();
    const allMapMatches = (window._allMapTraps || []).filter(t =>
        (t.name || '').toLowerCase().includes(queryLower) ||
        (t.node_id || '').toLowerCase().includes(queryLower)
    );
    const matchedIds = new Set(allMapMatches.map(t => t.node_id));

    // Fit map to show all matched traps that have coordinates (across the full network, not just this page)
    const withCoords = allMapMatches.filter(t => t.latitude && t.longitude);
    if (withCoords.length && map) {
        if (withCoords.length === 1) {
            map.setView([withCoords[0].latitude, withCoords[0].longitude], 16);
        } else {
            const bounds = L.latLngBounds(withCoords.map(t => [t.latitude, t.longitude]));
            map.fitBounds(bounds.pad(0.2));
        }
    }

    // Highlight matched traps on map in blue, dim others
    highlightSearchMarkers(matchedIds);
}

async function clearTrapSearch() {
    const input = document.getElementById('trapSearch');
    const clearBtn = document.getElementById('trapSearchClearBtn');
    const pager = document.getElementById('trapsPager');

    if (input) input.value = '';
    if (clearBtn) clearBtn.style.display = 'none';
    if (pager) pager.style.display = 'flex';

    // Reload page 1 of full unfiltered trap list
    currentTrapPage = 1;
    await loadTraps(1);

    // Restore all marker colours to original status colours
    highlightSearchMarkers(null);

    // Zoom map back out to fit all markers
    if (map && Object.keys(markers).length) {
        try {
            map.fitBounds(
                L.featureGroup(Object.values(markers)).getBounds().pad(0.2)
            );
        } catch(e) {}
    }
}

function onTrapTimeframeChange() {
    const sel = document.getElementById('trapTimeframeSelect');
    trapTimeframeDays = sel ? parseInt(sel.value) || 0 : 0;
    if (heatmapVisible) refreshHeatmap();
}

function nextTrapsPage() {
    const totalPages =
        Math.ceil(lastTrapTotal / trapsPerPage);
    if (currentTrapPage < totalPages) {
        currentTrapPage++;
        loadTraps(currentTrapPage);
    }
}

function prevTrapsPage() {
    if (currentTrapPage > 1) {
        currentTrapPage--;
        loadTraps(currentTrapPage);
    }
}


async function openTrapEvents(nodeId) {
    const res = await fetch(`/api/trap_events/${nodeId}`);
    const events = await res.json();
    console.log("RAW API RESPONSE:", events.map(e => e.event_type));
    console.log("Trap event history:", events);
    //showTrapEventModal(nodeId, events);
    showTrapEventModal(nodeId, structuredClone(events));
}
async function showTrapEventModal(nodeId, events) {
    const modal = document.getElementById('trapEventModal');
    const container = document.getElementById('trapEventContent');
    if (!modal || !container) {
        console.error("Trap modal elements missing from DOM");
        return;
    }
    // FORCE VISIBILITY
    modal.style.display = 'block';

    // Latest chirp_status / serviced_by / wildlife_observations — events sorted DESC,
    // so take the first occurrence of each that isn't the '-' placeholder
    const latestChirp = events.find(e => e.chirp_status && e.chirp_status !== '-')?.chirp_status || '-';
    const latestServicedBy = events.find(e => e.serviced_by && e.serviced_by !== '-')?.serviced_by || '-';
    const latestWildlife = events.find(e => e.wildlife_observations && e.wildlife_observations !== '-')?.wildlife_observations || '-';

    // Node-level details (trap type, source, last_synced) — fetch separately since events don't carry them
    let trapType = '-';
    let source = '-';
    let lastSyncedDisplay = '-';
    let trapDescription = '-';
    try {
        const nodeRes = await fetch(`/api/node_details/${nodeId}`);
        if (nodeRes.ok) {
            const nodeData = await nodeRes.json();
            trapType = nodeData.trap_type || '-';
            source = nodeData.source || '-';
            trapDescription = nodeData.description || '-';
            if (nodeData.last_synced) {
                const d = new Date(nodeData.last_synced * 1000);
                lastSyncedDisplay = d.toLocaleDateString('en-NZ', {
                    day: '2-digit', month: 'short', year: 'numeric'
                }) + ' ' + d.toLocaleTimeString('en-NZ', {
                    hour: '2-digit', minute: '2-digit'
                });
            }
        }
    } catch (e) {
        console.error('Failed to load node details:', e);
    }

    // build content
    container.innerHTML = `
        <div style="
            display:flex;
            justify-content:space-between;
            align-items:center;
            margin-bottom:10px;
        ">
            <h2 style="margin:0;">Trap Events: ${nodeId}</h2>
            <div style="display:flex; gap:8px;">
                <button class="btn btn-secondary" onclick="expandAllEvents()">
                    Expand All
                </button>
                <button class="btn btn-secondary" onclick="collapseAllEvents()">
                    Collapse All
                </button>
            </div>
        </div>
        <div style="display:flex; gap:18px; flex-wrap:wrap; margin-bottom:12px; font-size:13px; color:#444;">
            <span><strong>Trap Type:</strong> ${trapType}</span>
            <span><strong>Source:</strong> ${source}</span>
            <span><strong>Last Synced:</strong> ${lastSyncedDisplay}</span>
            <span><strong>Description:</strong> ${trapDescription}</span>
            <span><strong>Latest Chirp Status:</strong> ${latestChirp}</span>
            <span><strong>Latest Serviced By:</strong> ${latestServicedBy}</span>
            <span><strong>Latest Wildlife:</strong> ${latestWildlife}</span>
        </div>
        <div style="margin-bottom:16px;">
            <canvas id="trapStrikesChart" height="100"></canvas>
        </div>
        <div style="max-height:60vh; overflow:auto;">
            ${events.map((e, i) => `
                <div class="event-card">
    
                    <div class="event-header" onclick="toggleEventCard(${i})">
                        <span style="font-weight:600;">
                            ${formatDate(e.event_time)}
                        </span>
                        <span style="margin-left:10px;">
                            ${e.event_type || '-'}
                        </span>
                      <span id="arrow-${i}" style="float:right;">▶</span>  
                    </div>
    
                    <div class="event-body" id="event-body-${i}" style="display:none;padding-top:8px;color:#444;">
                        ${e.event_type === 'strike' ? `
                        Time: ${new Date(e.event_time * 1000).toLocaleTimeString('en-NZ', {hour:'2-digit', minute:'2-digit'})} |
                        Temperature: ${e.temperature !== null && e.temperature !== undefined ? e.temperature + '\u00b0C' : '-'}
                        ` : `
                        Chirp: ${e.chirp_status ?? '-'} |
                        Gas: ${e.gas_status ?? '-'} |
                        Lure: ${e.lure_status ?? '-'}
                        `}
                    </div>
                </div>
            `).join('')}
        </div>
    `;

    // Render strikes-by-month chart
    try {
        const res = await fetch(`/api/trap_strikes_monthly/${nodeId}`);
        const monthly = await res.json();
        const ctx = document.getElementById('trapStrikesChart')?.getContext('2d');
        if (ctx) {
            if (window.trapStrikesChart && typeof window.trapStrikesChart.destroy === 'function') {
                window.trapStrikesChart.destroy();
            }
            window.trapStrikesChart = new Chart(ctx, {
                type: 'bar',
                data: {
                    labels: monthly.labels,
                    datasets: [{
                        label: 'Strikes',
                        data: monthly.data
                    }]
                },
                options: {
                    plugins: { legend: { display: false } },
                    scales: { y: { beginAtZero: true, ticks: { stepSize: 1 } } }
                }
            });
        }
    } catch (e) {
        console.error('Failed to load trap strike chart:', e);
    }
}

function closeTrapModal() {
    document.getElementById('trapEventModal').style.display = 'none';
}

function toggleEventCard(i) {

    const body = document.getElementById(`event-body-${i}`);
    const arrow = document.getElementById(`arrow-${i}`);

    if (!body) return;

    const isOpen = body.style.display === 'block';

    body.style.display = isOpen ? 'none' : 'block';

    if (arrow) {
        arrow.innerHTML = isOpen ? '▶' : '▼';
    }
}

function expandAllEvents() {

    document.querySelectorAll('.event-body').forEach(el => {
        el.style.display = 'block';
    });

    document.querySelectorAll('[id^="arrow-"]').forEach(el => {
        el.innerHTML = '▼';
    });
}

function collapseAllEvents() {

    document.querySelectorAll('.event-body').forEach(el => {
        el.style.display = 'none';
    });

    document.querySelectorAll('[id^="arrow-"]').forEach(el => {
        el.innerHTML = '▶';
    });
}

function openEditTrap(nodeId) {
    const trap = allTraps.find(t => t.node_id === nodeId);
    if (!trap) return;

    document.getElementById('editTrapId').value = nodeId;
    document.getElementById('editTrapName').value = trap.name || '';

    const select = document.getElementById('editTrapGroup');
    if (!select) return;

    select.innerHTML = '';

    allGroups.forEach(g => {
        const opt = document.createElement('option');
        opt.value = g.name;
        opt.textContent = g.name;
        if (g.name === trap.group_name) opt.selected = true;
        select.appendChild(opt);
    });

    showModal('editTrapModal');
}

async function saveTrapEdit() {
    const nodeId = document.getElementById('editTrapId').value;
    const name = document.getElementById('editTrapName').value.trim();
    const group = document.getElementById('editTrapGroup').value;

    if (!nodeId) return;

    const res = await fetch(`/api/nodes/${encodeURIComponent(nodeId)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            name: name,
            group_name: group
        })
    });

    if (!res.ok) {
        alert('Failed to update trap');
        return;
    }
    // Preserve search value across modal close
    const searchInput = document.getElementById('trapSearch');
    const currentSearch = searchInput?.value || '';
    closeModal('editTrapModal');
    // Restore search in case modal close affected it
    if (searchInput && currentSearch) searchInput.value = currentSearch;
    await loadGroups();
    renderGroupFilterOptions();
    await loadTraps(currentTrapPage);
}

function updateGroupFilterIcon() {
    const icon = document.getElementById('groupFilterIcon');
    if (!icon) return;
    icon.style.color = (selectedGroups && selectedGroups.size > 0)
        ? '#27ae60'
        : '';
}

// -----------------------------
// SORTING
// -----------------------------
function sortTable(column) {
    if (sortColumn === column) {
        sortAsc = !sortAsc;
    } else {
        sortColumn = column;
        sortAsc = true;
    }

    console.log(`sortTable called: column=${column}, sortAsc=${sortAsc}`);
    loadTraps(currentTrapPage);

}

async function addTrap() {
    const name = document.getElementById('newTrapName').value;
    const group = document.getElementById('newTrapGroup').value;
    const trapType = document.getElementById('newTrapType').value;
    const lat = parseFloat(document.getElementById('newTrapLat').value);
    const lon = parseFloat(document.getElementById('newTrapLon').value);

    if (!name || isNaN(lat) || isNaN(lon)) {
        alert('Name, latitude, and longitude required');
        return;
    }

    const nodeId = name.replace(/\s+/g, '_').toUpperCase();

    const res = await fetch(`/api/nodes/${encodeURIComponent(nodeId)}`, {
        method: 'PUT',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
            name,
            latitude: lat,
            longitude: lon,
            group_name: group,
            trap_type: trapType
        })
    });

    if (res.ok) {
        closeModal('addTrapModal');
        loadTraps();
    } else {
        alert('Failed to add trap');
    }
}

async function deleteTrap(nodeId) {
    if (!confirm('Delete this trap?')) return;

    await fetch('/api/delete_nodes', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ node_ids: [nodeId] })
    });

    await loadMapTraps();
    loadTraps();
}

// -----------------------------
// BULK SELECT / DELETE
// -----------------------------

function toggleSelectAll() {
    const selectAll = document.getElementById('selectAll');
    const checkboxes = document.querySelectorAll('.trap-checkbox');

    checkboxes.forEach(cb => {
        cb.checked = selectAll.checked;
    });

    updateDeleteButton();
}

function updateDeleteButton() {
    const checked = document.querySelectorAll('.trap-checkbox:checked').length;
    const btn = document.getElementById('bulkEditBtn');
    if (!btn) return;
    const isAdmin = ['superuser', 'project_admin', 'admin'].includes(currentRole);
    btn.style.display = (checked > 0 && isAdmin) ? 'inline-block' : 'none';
    if (checked === 0) closeBulkEditMenu();
}

async function deleteSelected() {
    const checkedBoxes = document.querySelectorAll('.trap-checkbox:checked');

    if (checkedBoxes.length === 0) return;

    if (!confirm(`Delete ${checkedBoxes.length} trap(s)?`)) return;

    const nodeIds = Array.from(checkedBoxes).map(cb => cb.value);

    await fetch('/api/delete_nodes', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ node_ids: nodeIds })
    });

    // Reset select-all checkbox
    const selectAll = document.getElementById('selectAll');
    if (selectAll) selectAll.checked = false;
    await loadMapTraps();
    loadTraps();
}

function toggleBulkEditMenu() {
    const menu = document.getElementById('bulkEditMenu');
    if (!menu) return;
    menu.style.display = menu.style.display === 'none' ? 'block' : 'none';
}

function closeBulkEditMenu() {
    const menu = document.getElementById('bulkEditMenu');
    if (menu) menu.style.display = 'none';
}

// Close menu if user clicks outside it
document.addEventListener('click', (e) => {
    if (!e.target.closest('#bulkEditBtn')) {
        closeBulkEditMenu();
    }
});

async function bulkDelete() {
    closeBulkEditMenu();
    const checkedBoxes = document.querySelectorAll('.trap-checkbox:checked');
    if (checkedBoxes.length === 0) return;
    if (!confirm(`Delete ${checkedBoxes.length} trap(s)? This cannot be undone.`)) return;
    const nodeIds = Array.from(checkedBoxes).map(cb => cb.value);
    await fetch('/api/delete_nodes', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ node_ids: nodeIds })
    });
    const selectAll = document.getElementById('selectAll');
    if (selectAll) selectAll.checked = false;
    await loadMapTraps();
    await loadTraps(currentTrapPage);
}

function bulkChangeGroup() {
    closeBulkEditMenu();
    const checkedBoxes = document.querySelectorAll('.trap-checkbox:checked');
    if (checkedBoxes.length === 0) return;

    // Populate group select
    const select = document.getElementById('bulkGroupSelect');
    if (select) {
        select.innerHTML = '';
        const sortedGroups = [...allGroups].sort((a, b) => a.name.localeCompare(b.name));
        sortedGroups.forEach(g => {
            const opt = document.createElement('option');
            opt.value = g.name;
            opt.textContent = g.name;
            select.appendChild(opt);
        });
    }

    // Update count label
    const countEl = document.getElementById('bulkChangeGroupCount');
    if (countEl) countEl.textContent = `${checkedBoxes.length} trap(s) selected`;

    showModal('bulkChangeGroupModal');
}

async function saveBulkGroupChange() {
    const checkedBoxes = document.querySelectorAll('.trap-checkbox:checked');
    const newGroup = document.getElementById('bulkGroupSelect')?.value;
    if (!newGroup || checkedBoxes.length === 0) return;

    const nodeIds = Array.from(checkedBoxes).map(cb => cb.value);

    // Update each trap sequentially
    let failed = 0;
    for (const nodeId of nodeIds) {
        const res = await fetch(`/api/nodes/${encodeURIComponent(nodeId)}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ group_name: newGroup })
        });
        if (!res.ok) failed++;
    }

    closeModal('bulkChangeGroupModal');

    const selectAll = document.getElementById('selectAll');
    if (selectAll) selectAll.checked = false;

    if (failed > 0) alert(`${failed} trap(s) failed to update.`);

    await loadGroups();
    renderGroupFilterOptions();
    await loadTraps(currentTrapPage);
}

// -----------------------
// Event Range
// -----------------------

function setEventRange(range) {

    if (range === 'custom') {
        // you’d show date picker modal here
        return;
    }

    loadDashboard();
    loadAnalytics();
}

function setupGPXUpload() {
    const input = document.getElementById('gpxFileInput');
    const area  = document.getElementById('gpxUploadArea');
    if (!input || !area) return;
    if (area.dataset.bound) return;
    area.dataset.bound = 'true';
    area.addEventListener('click', (e) => {
        if (e.target.tagName === 'BUTTON') return;
        input.click();
    });
    input.addEventListener('change', (e) => {
        if (e.target.files.length === 0) return;
        selectedGPXFile = e.target.files[0];
        document.getElementById('importStatus').textContent =
            `Selected: ${selectedGPXFile.name}`;
        const btn = document.getElementById('gpxAnalyseBtn');
        if (btn) btn.disabled = false;
    });
    area.addEventListener('dragover', (e) => {
        e.preventDefault();
        area.classList.add('dragging');
    });
    area.addEventListener('dragleave', () => area.classList.remove('dragging'));
    area.addEventListener('drop', (e) => {
        e.preventDefault();
        area.classList.remove('dragging');
        if (e.dataTransfer.files.length === 0) return;
        selectedGPXFile = e.dataTransfer.files[0];
        document.getElementById('importStatus').textContent =
            `Selected: ${selectedGPXFile.name}`;
        const btn = document.getElementById('gpxAnalyseBtn');
        if (btn) btn.disabled = false;
    });
}

// -----------------------------
// SEED COLLECTION IMPORT (two-phase: analyse -> choose place -> import)
// -----------------------------
let selectedSeedFile = null;

function setupSeedUpload() {
    const input = document.getElementById('seedCsvInput');
    const area  = document.getElementById('seedUploadArea');
    if (!input || !area) return;
    if (area.dataset.bound) return;
    area.dataset.bound = 'true';
    function selectFile(file) {
        selectedSeedFile = file;
        document.getElementById('seedAnalyseStatus').textContent = `Selected: ${file.name}`;
        const btn = document.getElementById('seedAnalyseBtn');
        if (btn) btn.disabled = false;
    }
    area.addEventListener('click', () => input.click());
    input.addEventListener('change', (e) => {
        if (e.target.files.length === 0) return;
        selectFile(e.target.files[0]);
        e.target.value = '';
    });
    area.addEventListener('dragover', (e) => {
        e.preventDefault();
        area.classList.add('dragging');
    });
    area.addEventListener('dragleave', () => area.classList.remove('dragging'));
    area.addEventListener('drop', (e) => {
        e.preventDefault();
        area.classList.remove('dragging');
        if (e.dataTransfer.files.length === 0) return;
        selectFile(e.dataTransfer.files[0]);
    });
}

async function submitSeedAnalyse() {
    if (!selectedSeedFile) { alert('Please select a Seed Collection CSV first'); return; }
    const btn = document.getElementById('seedAnalyseBtn');
    if (btn) { btn.disabled = true; btn.innerHTML = '<i class="fas fa-search"></i> Analysing…'; }
    const formData = new FormData();
    formData.append('file', selectedSeedFile);
    try {
        const res = await fetch('/api/analyse_seed_csv', { method: 'POST', body: formData });
        const data = await res.json();
        if (data.error) { alert('Error: ' + data.error); return; }
        const select = document.getElementById('seedPlaceSelect');
        select.innerHTML = data.places.map(p =>
            `<option value="${p.name}">${p.name} (${p.row_count} rows)</option>`
        ).join('');
        document.getElementById('seedStep1').style.display = 'none';
        document.getElementById('seedStep2').style.display = 'block';
    } catch (e) {
        alert('Analysis failed: ' + e.message);
    } finally {
        if (btn) { btn.disabled = false; btn.innerHTML = '<i class="fas fa-search"></i> Analyse File'; }
    }
}

async function submitSeedImport() {
    if (!selectedSeedFile) { alert('No file selected'); return; }
    const place = document.getElementById('seedPlaceSelect').value;
    if (!place) { alert('Please select a monitoring place'); return; }
    const statusEl = document.getElementById('seedImportStatus');
    statusEl.style.display = 'block';
    statusEl.style.color = '#7f8c8d';
    statusEl.textContent = 'Importing…';
    const formData = new FormData();
    formData.append('file', selectedSeedFile);
    formData.append('monitoring_place', place);
    try {
        const res = await fetch('/api/import_seed_csv', { method: 'POST', body: formData });
        const data = await res.json();
        if (!res.ok || data.error) {
            statusEl.style.color = '#e74c3c';
            statusEl.textContent = 'Error: ' + (data.error || 'Import failed');
        } else {
            statusEl.style.color = '#27ae60';
            statusEl.textContent = data.message || 'Import complete.';
            resetSeedImport();
        }
    } catch (e) {
        statusEl.style.color = '#e74c3c';
        statusEl.textContent = 'Network error: ' + e.message;
    }
}

function resetSeedImport() {
    selectedSeedFile = null;
    document.getElementById('seedAnalyseStatus').textContent = '';
    const btn = document.getElementById('seedAnalyseBtn');
    if (btn) btn.disabled = true;
    document.getElementById('seedStep1').style.display = 'block';
    document.getElementById('seedStep2').style.display = 'none';
}

const TRAP_TYPES = ['Good Nature A24', 'DOC 150', 'Trapinator', 'Other'];

function trapTypeSelect(id) {
    return `<select id="${id}" style="font-size:12px; padding:2px 4px;">
        ${TRAP_TYPES.map(t => `<option value="${t}">${t}</option>`).join('')}
    </select>`;
}

function groupSelect(id) {
    const options = allGroups
        .slice()
        .sort((a, b) => a.name.localeCompare(b.name))
        .map(g => `<option value="${g.name}">${g.name}</option>`)
        .join('');
    return `<select id="${id}" style="font-size:12px; padding:2px 4px;">
        ${options}
    </select>`;
}

async function submitGPXAnalyse() {
    if (!selectedGPXFile) { alert('Please select a GPX file first'); return; }

    const btn = document.getElementById('gpxAnalyseBtn');
    if (btn) { btn.disabled = true; btn.textContent = 'Analysing…'; }

    const formData = new FormData();
    formData.append('file', selectedGPXFile);

    try {
        const res = await fetch('/api/analyse_gpx', { method: 'POST', body: formData });
        const data = await res.json();
        if (data.error) { alert('Error: ' + data.error); return; }

        // Store report for later commit
        window._gpxReport = data;

        // Render report
        renderGPXReport(data);

        document.getElementById('gpxStep1').style.display = 'none';
        document.getElementById('gpxStep2').style.display = 'block';

    } catch(e) {
        alert('Analysis failed: ' + e.message);
    } finally {
        if (btn) { btn.disabled = false; btn.innerHTML = '<i class="fas fa-search"></i> Analyse File'; }
    }
}

function renderGPXReport(data) {
    const { updated, new_traps, collocated, skipped, not_in_gpx } = data;
    let html = '';

    // Updated locations
    if (updated.length > 0) {
        html += `<div style="margin-bottom:16px;">
            <h4 style="color:#27ae60;">✅ Location Updates (${updated.length})</h4>
            <p style="font-size:12px; color:#7f8c8d; margin-bottom:8px;">
                These traps matched by name. Their GPS coordinates will be updated.
                Uncheck any you want to skip.
            </p>
            <table style="width:100%; font-size:12px; border-collapse:collapse;">
                <tr style="background:#f8f9fa;">
                    <th style="padding:6px; text-align:left;">Include</th>
                    <th style="padding:6px; text-align:left;">Trap</th>
                    <th style="padding:6px; text-align:left;">Distance moved</th>
                    <th style="padding:6px; text-align:left;">New position</th>
                </tr>`;
        updated.forEach((item, i) => {
            html += `<tr style="border-bottom:1px solid #eee;">
                <td style="padding:6px;">
                    <input type="checkbox" id="upd_${i}" checked data-index="${i}">
                </td>
                <td style="padding:6px;"><b>${item.matched_name}</b>
                    ${item.gpx_name !== item.matched_name
                        ? `<span style="color:#95a5a6;"> (GPX: ${item.gpx_name})</span>` : ''}
                </td>
                <td style="padding:6px;">${item.distance_m}m</td>
                <td style="padding:6px;">${item.new_lat.toFixed(6)}, ${item.new_lon.toFixed(6)}</td>
            </tr>`;
        });
        html += `</table></div>`;
    }

    // New traps
    if (new_traps.length > 0) {
        html += `<div style="margin-bottom:16px;">
            <h4 style="color:#3498db;">➕ New Traps (${new_traps.length})</h4>
            <p style="font-size:12px; color:#7f8c8d; margin-bottom:8px;">
                These waypoints have no matching trap. Check to add them.
            </p>
            <table style="width:100%; font-size:12px; border-collapse:collapse;">
                <tr style="background:#f8f9fa;">
                    <th style="padding:6px;">Add</th>
                    <th style="padding:6px; text-align:left;">Name</th>
                    <th style="padding:6px; text-align:left;">Trap Type</th>
                    <th style="padding:6px; text-align:left;">Group</th>
                    <th style="padding:6px; text-align:left;">Position</th>
                </tr>`;
        new_traps.forEach((item, i) => {
            html += `<tr style="border-bottom:1px solid #eee;">
                <td style="padding:6px;">
                    <input type="checkbox" id="new_${i}" checked data-index="${i}">
                </td>
                <td style="padding:6px;"><b>${item.gpx_name}</b></td>
                <td style="padding:6px;">${trapTypeSelect(`newtype_${i}`)}</td>
                <td style="padding:6px;">${groupSelect(`newgroup_${i}`)}</td>
                <td style="padding:6px;">${item.lat.toFixed(6)}, ${item.lon.toFixed(6)}</td>
            </tr>`;
        });
        html += `</table></div>`;
    }

    // Co-located
    if (collocated.length > 0) {
        html += `<div style="margin-bottom:16px;">
            <h4 style="color:#e67e22;">📍 Co-located (${collocated.length})</h4>
            <p style="font-size:12px; color:#7f8c8d; margin-bottom:8px;">
                These GPX waypoints are within 10m of an existing trap but have
                a different name. Choose action for each.
            </p>
            <table style="width:100%; font-size:12px; border-collapse:collapse;">
                <tr style="background:#f8f9fa;">
                    <th style="padding:6px; text-align:left;">GPX Name</th>
                    <th style="padding:6px; text-align:left;">Nearby Trap</th>
                    <th style="padding:6px; text-align:left;">Dist</th>
                    <th style="padding:6px; text-align:left;">Action</th>
                    <th style="padding:6px; text-align:left;">Trap Type</th>
                    <th style="padding:6px; text-align:left;">Group</th>
                </tr>`;
        collocated.forEach((item, i) => {
            html += `<tr style="border-bottom:1px solid #eee;">
                <td style="padding:6px;"><b>${item.gpx_name}</b></td>
                <td style="padding:6px;">${item.matched_name}</td>
                <td style="padding:6px;">${item.distance_m}m</td>
                <td style="padding:6px;">
                    <select id="col_action_${i}" style="font-size:12px;">
                        <option value="skip">Skip</option>
                        <option value="add">Add as new trap</option>
                        <option value="update_loc">Update existing location</option>
                    </select>
                </td>
                <td style="padding:6px;">${trapTypeSelect(`coltype_${i}`)}</td>
                <td style="padding:6px;">${groupSelect(`colgroup_${i}`)}</td>
            </tr>`;
        });
        html += `</table></div>`;
    }

    // Not in GPX
    if (not_in_gpx.length > 0) {
        html += `<div style="margin-bottom:16px;">
            <h4 style="color:#e74c3c;">⚠️ Not in GPX (${not_in_gpx.length})</h4>
            <p style="font-size:12px; color:#7f8c8d; margin-bottom:8px;">
                These traps exist in the database but have no corresponding GPX waypoint.
                No action taken — listed for information only.
            </p>
            <div style="max-height:150px; overflow-y:auto; background:#fef9f0;
                border:1px solid #f0e0c0; border-radius:4px; padding:8px;">`;
        not_in_gpx.forEach(item => {
            html += `<div style="font-size:12px; padding:2px 0;">
                ${item.name}
                <span style="color:#95a5a6;">(${item.trap_type || 'unknown type'}
                — ${item.group_name || 'no group'})</span>
            </div>`;
        });
        html += `</div></div>`;
    }

    // Skipped
    if (skipped.length > 0) {
        html += `<div style="margin-bottom:16px;">
            <h4 style="color:#95a5a6;">🚫 Skipped (${skipped.length})</h4>
            <p style="font-size:12px; color:#7f8c8d; margin-bottom:4px;">
                These waypoints failed the trap name filter (camps, notes etc).
            </p>
            <div style="font-size:12px; color:#95a5a6;">
                ${skipped.map(s => s.name).join(', ')}
            </div>
        </div>`;
    }

    document.getElementById('gpxReport').innerHTML = html;
}

async function submitGPXConfirmed() {
    const report   = window._gpxReport;
    if (!report) return;

    // Collect approved updates
    const to_update = report.updated
        .filter((item, i) => document.getElementById(`upd_${i}`)?.checked)
        .map(item => ({
            node_id:     item.node_id,
            new_lat:     item.new_lat,
            new_lon:     item.new_lon,
            description: item.description || null
        }));
    // Collect approved new traps
    const to_add = report.new_traps
        .filter((item, i) => document.getElementById(`new_${i}`)?.checked)
        .map((item, i) => ({
            gpx_name:    item.gpx_name,
            lat:         item.lat,
            lon:         item.lon,
            trap_type:   document.getElementById(`newtype_${i}`)?.value || 'Good Nature A24',
            group_name:  document.getElementById(`newgroup_${i}`)?.value || 'Ungrouped',
            description: item.description || null
        }));
    // Collect co-located decisions
    const collocated_add = [];
    const collocated_update = [];
    report.collocated.forEach((item, i) => {
        const action = document.getElementById(`col_action_${i}`)?.value;
        if (action === 'add') {
            collocated_add.push({
                gpx_name:    item.gpx_name,
                lat:         item.lat,
                lon:         item.lon,
                trap_type:   document.getElementById(`coltype_${i}`)?.value || 'Good Nature A24',
                group_name:  document.getElementById(`colgroup_${i}`)?.value || 'Ungrouped',
                description: item.description || null
            });
        } else if (action === 'update_loc') {
            to_update.push({
                node_id:     item.node_id,
                new_lat:     item.lat,
                new_lon:     item.lon,
                description: item.description || null
            });
        }
    });

    const resultEl = document.getElementById('gpxImportResult');
    if (resultEl) resultEl.textContent = 'Saving…';

    try {
        const res = await fetch('/api/import_gpx_confirmed', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ to_update, to_add, collocated_add })
        });
        const data = await res.json();

        if (data.error) {
            if (resultEl) {
                resultEl.style.color = '#e74c3c';
                resultEl.textContent = 'Error: ' + data.error;
            }
            return;
        }

        if (resultEl) {
            resultEl.style.color = '#27ae60';
            resultEl.textContent = data.message;
        }

        setTimeout(async () => {
            closeModal('importModal');
            gpxBackToStep1();
            await loadGroups();
            loadTraps();
        }, 1500);

    } catch(e) {
        if (resultEl) {
            resultEl.style.color = '#e74c3c';
            resultEl.textContent = 'Failed: ' + e.message;
        }
    }
}

function gpxBackToStep1() {
    document.getElementById('gpxStep1').style.display = 'block';
    document.getElementById('gpxStep2').style.display = 'none';
    document.getElementById('gpxReport').innerHTML = '';
    document.getElementById('gpxImportResult').textContent = '';
    selectedGPXFile = null;
    const btn = document.getElementById('gpxAnalyseBtn');
    if (btn) { btn.disabled = true; btn.innerHTML = '<i class="fas fa-search"></i> Analyse File'; }
    const status = document.getElementById('importStatus');
    if (status) status.textContent = '';
    const fileInput = document.getElementById('gpxFileInput');
    if (fileInput) fileInput.value = '';
    window._gpxReport = null;
}

// -----------------------------
// GROUPS
// -----------------------------
async function loadGroups() {
    const res = await fetch('/api/groups');
    allGroups = await res.json();

    const grid = document.getElementById('groupsGrid');
    if (!grid) return;

    grid.innerHTML = '';

    allGroups.forEach(g => {
        const div = document.createElement('div');
        div.className = 'panel';

        div.innerHTML = `
            <h3 style="color:${g.color}">${g.name}</h3>
            <p>${g.description || ''}</p>
            <b>${g.trap_count || 0} traps</b>
        `;

        grid.appendChild(div);
    });
}

function toggleGroupFilter() {
    const el = document.getElementById('groupFilterDropdown');
    if (!el) return;

    el.style.display = el.style.display === 'none' ? 'block' : 'none';

    renderGroupFilterOptions();
}

function renderGroupFilterOptions() {
    const container = document.getElementById('groupFilterList');
    if (!container) return;
    container.innerHTML = '';

    // Default to all selected if nothing explicitly chosen
    const allSelected = selectedGroups.size === 0;

    const sortedGroups = [...allGroups].sort((a, b) => a.name.localeCompare(b.name));
    sortedGroups.forEach(g => {
        const checked = (allSelected || selectedGroups.has(g.name)) ? 'checked' : '';
        const dot = g.color || '#95a5a6';
        const div = document.createElement('div');
        div.style.marginBottom = '4px';
        div.innerHTML = `
            <label style="cursor:pointer; display:flex; align-items:center; gap:6px;">
                <input type="checkbox" value="${g.name}" ${checked}>
                <span style="display:inline-block; width:10px; height:10px; border-radius:50%;
                    background:${dot}; flex-shrink:0;"></span>
                ${g.name} (${g.trap_count || 0})
            </label>
        `;
        container.appendChild(div);
    });

    // Sync Select All checkbox
    const selectAllCb = document.getElementById('groupSelectAll');
    if (selectAllCb) {
        selectAllCb.checked = allSelected ||
            document.querySelectorAll('#groupFilterList input:checked').length === allGroups.length;
    }
}

function toggleGroupSelectAll(checked) {
    document.querySelectorAll('#groupFilterList input')
        .forEach(cb => cb.checked = checked);
}

function applyGroupFilter() {
    selectedGroups.clear();
    document.querySelectorAll('#groupFilterList input:checked')
        .forEach(cb => selectedGroups.add(cb.value));
    // Close dropdown
    const el = document.getElementById('groupFilterDropdown');
    if (el) el.style.display = 'none';
    currentTrapPage = 1;
    loadTraps(1);
    updateGroupFilterIcon();
}

function clearGroupFilter() {
    selectedGroups.clear();
    // Uncheck all checkboxes in the dropdown
    document.querySelectorAll('#groupFilterList input')
        .forEach(cb => cb.checked = false);
    const el = document.getElementById('groupFilterDropdown');
    if (el) el.style.display = 'none';
    currentTrapPage = 1;
    loadTraps(1);
    updateGroupFilterIcon();
}

function loadGroupsForGPXDropdown() {
    const select = document.getElementById('gpxGroupSelect');
    if (!select) return;

    select.innerHTML = '';

    allGroups.forEach(group => {
        const opt = document.createElement('option');
        opt.value = group.name;
        opt.textContent = group.name;
        select.appendChild(opt);
    });
}

// -----------------------------
// SYNC
// -----------------------------
async function syncMeshtastic() {
    const res = await fetch('/api/sync_meshtastic', {method:'POST'});
    const data = await res.json();
    alert(
        `Meshtastic Sync\n\n` +
        `Success: ${data.success ? 'YES' : 'NO'}\n` +
        `Nodes Received: ${data.nodes_received}\n` +
        `Nodes Updated: ${data.nodes_updated}\n\n` +
        `${data.message}`
    );
    loadTraps();
}

// -----------------------------
// USERS
// -----------------------------

async function loadCurrentUser() {
    try {
        const res = await fetch('/api/me');
        const data = await res.json();
        currentUser = data.username;
        currentRole = data.role || 'user';
        const topUserLabel = document.getElementById('topMenuUserLabel');
        if (topUserLabel) topUserLabel.textContent = currentUser || '-';
        // Populate account modal
        const accountUsername = document.getElementById('accountUsername');
        const accountRole = document.getElementById('accountRole');
        if (accountUsername) accountUsername.textContent = currentUser || '-';
        if (accountRole) accountRole.textContent = currentRole || '-';
        // Hide Admin tab for regular users
        const adminTab = document.getElementById('adminTabMenuItem');
        const isAdmin = ['superuser', 'project_admin', 'admin'].includes(currentRole);
        if (adminTab) {
            adminTab.style.display = isAdmin ? '' : 'none';
        }
        // Hide entire checkbox column for regular users
        const trapsTable = document.getElementById('trapsTable');
        if (trapsTable) {
            trapsTable.classList.toggle('hide-checkboxes', !isAdmin);
            // Adjust colspan on loading row to match visible columns
            const loadingCell = trapsTable.querySelector('tbody td[colspan]');
            if (loadingCell) loadingCell.setAttribute('colspan', isAdmin ? '8' : '7');
        }

    } catch (e) {
        console.error("Failed to load Current User from /api/me", e);
        currentUser = null;
        currentRole = 'user';
    }
}

async function loadUsers() {
    try {
        await loadCurrentUser();
        const usersSection = document.getElementById('usersSection');
        if (!['superuser', 'project_admin', 'admin'].includes(currentRole)) {
            if (usersSection) usersSection.style.display = 'none';
            return;
        }
        const res = await fetch('/api/users');
        const users = await res.json();

        // --- Pending approvals table ---
        const pendingUsers = users.filter(u => u.status === 'unverified');
        const pendingSection = document.getElementById('pendingUsersSection');
        const pendingBody = document.getElementById('pendingUsersBody');
        if (pendingSection && pendingBody) {
            pendingSection.style.display = pendingUsers.length > 0 ? 'block' : 'none';
            pendingBody.innerHTML = '';
            pendingUsers.forEach(u => {
                const tr = document.createElement('tr');
                tr.id = `pending-row-${u.id}`;
                tr.innerHTML = `
                    <td style="padding:8px;">${u.username}</td>
                    <td style="padding:8px;">${u.email || '-'}</td>
                    <td style="padding:8px;">${u.created_at ? new Date(u.created_at * 1000).toLocaleDateString('en-NZ', {day:'2-digit', month:'short', year:'numeric'}) : '-'}</td>
                    <td style="padding:8px; display:flex; gap:6px;">
                        <button class="btn btn-success" style="font-size:12px; padding:4px 10px;"
                            onclick="setUserStatus(${u.id}, 'active')">Approve</button>
                        <button class="btn btn-secondary" style="font-size:12px; padding:4px 10px; background:#e74c3c; color:white;"
                            onclick="setUserStatus(${u.id}, 'rejected')">Reject</button>
                    </td>
                `;
                pendingBody.appendChild(tr);
            });
        }

        // --- All users table ---
        const tbody = document.querySelector('#usersTable tbody');
        if (!tbody) return;
        tbody.innerHTML = '';
        const statusColour = {
            active: '#27ae60', pending: '#f39c12', unverified: '#e67e22',
            rejected: '#e74c3c', disabled: '#95a5a6', suspended: '#8e44ad'
        };
        users.forEach(u => {
            const tr = document.createElement('tr');
            const colour = statusColour[u.status] || '#95a5a6';
            tr.innerHTML = `
                <td>${u.username}</td>
                <td style="font-size:13px;">${u.email || '-'}</td>
                <td>
                    <select onchange="changeUserRole('${u.username}', this.value)">
                        <option value="user" ${u.role === 'user' ? 'selected' : ''}>user</option>
                        <option value="project_admin" ${u.role === 'project_admin' ? 'selected' : ''}>project_admin</option>
                        <option value="superuser" ${u.role === 'superuser' ? 'selected' : ''}>superuser</option>
                    </select>
                </td>
                <td><span style="color:${colour}; font-weight:600;">● ${u.status || 'active'}</span></td>
                <td>${u.created_at ? new Date(u.created_at * 1000).toLocaleDateString('en-NZ', {day:'2-digit', month:'short', year:'numeric'}) : '-'}</td>
                <td style="display:flex; gap:4px; flex-wrap:wrap;">
                    ${u.status === 'active' ? `<button class="btn btn-secondary" style="font-size:12px; padding:4px 8px;" onclick="setUserStatus(${u.id}, 'disabled')">Disable</button>` : ''}
                    ${u.status === 'disabled' ? `<button class="btn btn-success" style="font-size:12px; padding:4px 8px;" onclick="setUserStatus(${u.id}, 'active')">Enable</button>` : ''}
                    ${u.status === 'suspended' ? `<button class="btn btn-success" style="font-size:12px; padding:4px 8px;" onclick="setUserStatus(${u.id}, 'active')">Unsuspend</button>` : ''}
                    ${u.status === 'rejected' ? `<button class="btn btn-success" style="font-size:12px; padding:4px 8px;" onclick="setUserStatus(${u.id}, 'active')">Approve</button>` : ''}
                    <button class="btn btn-secondary" style="font-size:12px; padding:4px 8px;" onclick="editUser('${u.username}')">Edit</button>
                    <button class="btn btn-secondary" style="font-size:12px; padding:4px 8px; background:#e74c3c; color:white;" onclick="deleteUser(${u.id})">Delete</button>
                </td>
            `;
            tbody.appendChild(tr);
        });
    } catch (e) {
        console.error('Failed to load users', e);
    }
}

async function setUserStatus(userId, status) {
    const labels = { active: 'approve', disabled: 'disable', rejected: 'reject', suspended: 'suspend' };
    if (!confirm(`Are you sure you want to ${labels[status] || status} this user?`)) return;
    try {
        const res = await fetch(`/api/users/${userId}/status`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ status })
        });
        const data = await res.json();
        if (data.error) { alert('Error: ' + data.error); return; }
        loadUsers();
    } catch (e) {
        alert('Failed to update user status: ' + e.message);
    }
}

async function createUser() {
    const username = document.getElementById('newUsername').value;
    const password = document.getElementById('newUserPassword').value;
    const role = document.getElementById('newUserRole').value;

    if (!username || !password) {
        alert("Username and password required");
        return;
    }

    const res = await fetch('/api/users', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password, role })
    });

    const data = await res.json();

    if (data.success) {
        loadUsers(); // ✅ auto refresh
    } else {
        alert(data.error || "Failed to create user");
    }
}

// edit user - admin only

function editUser(username) {
    // Find user data from the already-loaded table
    const rows = document.querySelectorAll('#usersTable tbody tr');
    let email = '';
    rows.forEach(row => {
        if (row.cells[0]?.textContent?.trim() === username) {
            // email isn't shown in the table — just pre-fill username
        }
    });
    document.getElementById('editUserUsername').value = username;
    document.getElementById('editUserEmail').value = '';
    document.getElementById('editUserPassword').value = '';
    document.getElementById('editUserStatus').textContent = '';
    document.getElementById('editUserModal').dataset.originalUsername = username;

    // Fetch current email from API
    fetch('/api/users')
        .then(r => r.json())
        .then(users => {
            const user = users.find(u => u.username === username);
            if (user) document.getElementById('editUserEmail').value = user.email || '';
        });

    showModal('editUserModal');
}

async function saveEditUser() {
    const originalUsername = document.getElementById('editUserModal').dataset.originalUsername;
    const username = document.getElementById('editUserUsername').value.trim();
    const email = document.getElementById('editUserEmail').value.trim();
    const password = document.getElementById('editUserPassword').value;
    const statusEl = document.getElementById('editUserStatus');

    if (!username) { statusEl.textContent = 'Username is required.'; statusEl.style.color = '#e74c3c'; return; }
    if (password && password.length < 8) { statusEl.textContent = 'Password must be at least 8 characters.'; statusEl.style.color = '#e74c3c'; return; }

    try {
        const res = await fetch(`/api/users/${originalUsername}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username, email, password: password || undefined })
        });
        const data = await res.json();
        if (!res.ok || data.error) {
            statusEl.textContent = data.error || 'Failed to save.';
            statusEl.style.color = '#e74c3c';
            return;
        }
        statusEl.textContent = 'Saved.';
        statusEl.style.color = '#27ae60';
        setTimeout(() => closeModal('editUserModal'), 800);
        loadUsers();
    } catch (e) {
        statusEl.textContent = 'Network error: ' + e.message;
        statusEl.style.color = '#e74c3c';
    }
}

async function changePassword() {
    const current_password = document.getElementById('currentPassword').value;
    const new_password = document.getElementById('newPassword').value;
    if (!current_password || !new_password) {
        alert("Both fields required");
        return;
    }
    const res = await fetch('/api/change_password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ current_password, new_password })
    });
    const data = await res.json();
    if (!res.ok) {
        alert(data.error || 'Failed to update password');
        return;
    }
    alert("Password updated successfully");
    document.getElementById('currentPassword').value = '';
    document.getElementById('newPassword').value = '';
}

async function changePasswordFromModal() {
    const current_password = document.getElementById('accountCurrentPassword').value;
    const new_password = document.getElementById('accountNewPassword').value;
    const statusEl = document.getElementById('accountPasswordStatus');
    if (!current_password || !new_password) {
        statusEl.textContent = 'Both fields are required.';
        statusEl.style.color = '#e74c3c';
        return;
    }
    if (new_password.length < 8) {
        statusEl.textContent = 'New password must be at least 8 characters.';
        statusEl.style.color = '#e74c3c';
        return;
    }
    const res = await fetch('/api/change_password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ current_password, new_password })
    });
    const data = await res.json();
    if (!res.ok) {
        statusEl.textContent = data.error || 'Failed to update password.';
        statusEl.style.color = '#e74c3c';
        return;
    }
    statusEl.textContent = 'Password updated successfully.';
    statusEl.style.color = '#27ae60';
    document.getElementById('accountCurrentPassword').value = '';
    document.getElementById('accountNewPassword').value = '';
}

async function changeUserRole(username, role) {

    const res = await fetch(`/api/users/${username}/role`, {
        method: 'PUT',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ role })
    });

    const data = await res.json();

    if (!res.ok) {
        alert(data.error || 'Failed to update role');
        loadUsers(); // revert UI state
        return;
    }

    loadUsers();
}

async function deleteUser(userId) {
    if (!confirm(`Are you sure you want to delete this user? This cannot be undone.`)) return;
    try {
        const res = await fetch(`/api/users/${userId}`, {
            method: 'DELETE'
        });
        const data = await res.json();
        if (!res.ok || data.error) {
            alert(data.error || 'Failed to delete user');
            return;
        }
        loadUsers();
    } catch (e) {
        console.error('Failed to delete user', e);
    }
}

// -----------------------------
// ANALYTICS 
// -----------------------------

async function buildTimeframeOptions() {
    const res = await fetch('/api/analytics/range_limits');
    const range = await res.json();

    const min = range.min;
    const max = range.max;

    const select = document.getElementById('timeframeSelect');
    if (!select) return;

    select.innerHTML = '';

    // Always include "All"
    const allOption = document.createElement('option');
    allOption.value = 'all';
    allOption.textContent = 'All Time';
    select.appendChild(allOption);

    if (!min || !max) return;

    const diffSeconds = max - min;

    function addOption(value, label) {
        const opt = document.createElement('option');
        opt.value = value;
        opt.textContent = label;
        select.appendChild(opt);
    }

    // ---- MONTH OPTIONS (3, 6, 9 months etc)
    const monthSeconds = 30 * 24 * 3600;
    const totalMonths = Math.floor(diffSeconds / monthSeconds);

    for (let m = 3; m <= totalMonths && m <= 11; m += 3) {
        addOption(`${m}m`, `Last ${m} Months`);
    }

    // ---- YEAR OPTIONS (1,2,3,...N years)
    const yearSeconds = 365 * 24 * 3600;
    const totalYears = Math.floor(diffSeconds / yearSeconds);

    for (let y = 1; y <= totalYears; y++) {
        addOption(`${y}y`, `Last ${y} Year${y > 1 ? 's' : ''}`);
    }
}

async function loadEventTypes() {

    const res = await fetch('/api/event_types');
    const types = await res.json();
    const container = document.getElementById('eventTypeList');

    if (!container) return;
    container.innerHTML = '';
  
    if (selectedEventTypes.length === 0) {
        selectedEventTypes = types
            .map(t => t.event_type)
            .filter(t => t !== 'Field Data');
    }

    types.forEach(t => {
        const checked =
            selectedEventTypes.includes(t.event_type)
                ? 'checked'
                : '';
        const div = document.createElement('div');
        div.innerHTML = `
            <label>
                <input
                    type="checkbox"
                    value="${t.event_type}"
                    ${checked}
                    onchange="updateEventTypeFilter()"
                >
                ${t.event_type}
            </label>
        `;
        container.appendChild(div);
    });
}

function toggleDashboardEventTypeFilter() {

    const el = document.getElementById('dashboardEventTypeDropdown');
    if (!el) return;

    el.style.display =
        el.style.display === 'none'
            ? 'block'
            : 'none';
}

async function loadDashboardEventTypes() {

    const res = await fetch('/api/event_types');
    const types = await res.json();

    const container = document.getElementById('dashboardEventTypeList');

    if (!container) return;

    container.innerHTML = '';

    // Default to all selected if nothing explicitly chosen yet
    if (selectedDashboardEventTypes.length === 0) {
        selectedDashboardEventTypes = types.map(t => t.event_type);
    }
    types.forEach(t => {

        const checked =
            selectedDashboardEventTypes.includes(t.event_type)
                ? 'checked'
                : '';

        const div = document.createElement('div');

        div.innerHTML = `
            <label>
                <input
                    type="checkbox"
                    value="${t.event_type}"
                    ${checked}
                    onchange="updateDashboardEventTypeFilter()"
                >
                ${t.event_type}
            </label>
        `;

        container.appendChild(div);
    });
}

function updateDashboardEventTypeFilter() {

    selectedDashboardEventTypes = [];

    document
        .querySelectorAll('#dashboardEventTypeList input:checked')
        .forEach(cb => {
            selectedDashboardEventTypes.push(cb.value);
        });

    currentPage = 1;

    loadDashboard();
}

function toggleEventTypeDropdown() {
    const el = document.getElementById('eventTypeDropdown');
    if (!el) return;
    el.style.display =
        el.style.display === 'block'
            ? 'none'
            : 'block';
}

function updateEventTypeFilter() {
    selectedEventTypes = [];
    document.querySelectorAll(
        '#eventTypeList input:checked'
    ).forEach(cb => {
        selectedEventTypes.push(cb.value);
    });
    loadAnalytics();
}

function renderGasStatusChart(gas, asPercent) {
    const ctxGas = document.getElementById('gasStatusChart')?.getContext('2d');
    if (!ctxGas) return;
    if (window.gasStatusChart && typeof window.gasStatusChart.destroy === 'function') {
        window.gasStatusChart.destroy();
    }
    const categories = [
        { key: 'full',  label: 'Full',  color: '#27ae60' },
        { key: 'half',  label: 'Half',  color: '#f39c12' },
        { key: 'low',   label: 'Low',   color: '#e67e22' },
        { key: 'empty', label: 'Empty', color: '#e74c3c' },
        { key: 'issue', label: 'Issue', color: '#95a5a6' }
    ];
    let datasets;
    if (asPercent) {
        // Calculate totals per month, convert each category to a percentage
        const totals = gas.labels.map((_, i) =>
            categories.reduce((sum, c) => sum + (gas[c.key][i] || 0), 0)
        );
        datasets = categories.map(c => ({
            label: c.label,
            data: gas[c.key].map((v, i) => totals[i] > 0 ? Math.round((v / totals[i]) * 100) : 0),
            stack: 'gas',
            backgroundColor: c.color
        }));
    } else {
        datasets = categories.map(c => ({
            label: c.label,
            data: gas[c.key],
            stack: 'gas',
            backgroundColor: c.color
        }));
    }
    window.gasStatusChart = new Chart(ctxGas, {
        type: 'bar',
        data: { labels: gas.labels, datasets },
        options: {
            scales: {
                x: { stacked: true },
                y: {
                    stacked: true,
                    beginAtZero: true,
                    max: asPercent ? 100 : undefined,
                    title: { display: true, text: asPercent ? 'Percentage (%)' : 'Trap visits' },
                    ticks: asPercent ? { callback: v => v + '%' } : {}
                }
            },
            plugins: {
                tooltip: {
                    callbacks: {
                        label: ctx => asPercent
                            ? `${ctx.dataset.label}: ${ctx.parsed.y}%`
                            : `${ctx.dataset.label}: ${ctx.parsed.y}`
                    }
                }
            }
        }
    });
}

function toggleGasStatusMode() {
    window._gasStatusPercent = !window._gasStatusPercent;
    const btn = document.getElementById('gasStatusToggleBtn');
    if (btn) btn.textContent = window._gasStatusPercent ? 'Show as Count' : 'Show as Percentage';
    if (window._lastGasData) renderGasStatusChart(window._lastGasData, window._gasStatusPercent);
}

function renderLureStatusChart(lure, asPercent) {
    const ctxLure = document.getElementById('lureStatusChart')?.getContext('2d');
    if (!ctxLure) return;
    if (window.lureStatusChart && typeof window.lureStatusChart.destroy === 'function') {
        window.lureStatusChart.destroy();
    }
    const categories = [
        { key: 'full',    label: 'Full',     color: '#27ae60' },
        { key: 'half',    label: 'Half',     color: '#f39c12' },
        { key: 'low',     label: 'Low',      color: '#e67e22' },
        { key: 'empty',   label: 'Empty',    color: '#e74c3c' },
        { key: 'ten_c',   label: '10c On',   color: '#9b59b6' },
        { key: 'blocked', label: 'Blocked',  color: '#95a5a6' }
    ];
    let datasets;
    if (asPercent) {
        const totals = lure.labels.map((_, i) =>
            categories.reduce((sum, c) => sum + (lure[c.key][i] || 0), 0)
        );
        datasets = categories.map(c => ({
            label: c.label,
            data: lure[c.key].map((v, i) => totals[i] > 0 ? Math.round((v / totals[i]) * 100) : 0),
            stack: 'lure',
            backgroundColor: c.color
        }));
    } else {
        datasets = categories.map(c => ({
            label: c.label,
            data: lure[c.key],
            stack: 'lure',
            backgroundColor: c.color
        }));
    }
    window.lureStatusChart = new Chart(ctxLure, {
        type: 'bar',
        data: { labels: lure.labels, datasets },
        options: {
            scales: {
                x: { stacked: true },
                y: {
                    stacked: true,
                    beginAtZero: true,
                    max: asPercent ? 100 : undefined,
                    title: { display: true, text: asPercent ? 'Percentage (%)' : 'Trap visits' },
                    ticks: asPercent ? { callback: v => v + '%' } : {}
                }
            },
            plugins: {
                tooltip: {
                    callbacks: {
                        label: ctx => asPercent
                            ? `${ctx.dataset.label}: ${ctx.parsed.y}%`
                            : `${ctx.dataset.label}: ${ctx.parsed.y}`
                    }
                }
            }
        }
    });
}

function toggleLureStatusMode() {
    window._lureStatusPercent = !window._lureStatusPercent;
    const btn = document.getElementById('lureStatusToggleBtn');
    if (btn) btn.textContent = window._lureStatusPercent ? 'Show as Count' : 'Show as Percentage';
    if (window._lastLureData) renderLureStatusChart(window._lastLureData, window._lureStatusPercent);
}

function toggleSeedData() {
    window._seedDataVisible = !(window._seedDataVisible ?? true);
    const btn = document.getElementById('seedDataToggleBtn');
    if (btn) btn.textContent = window._seedDataVisible ? 'Hide Seed Data' : 'Show Seed Data';
    loadAnalytics();
}
async function loadAnalytics(overrides = {}) {
    console.log("LOAD ANALYTICS CALLED");

    const range = overrides.from_ts ? 'custom' : (document.getElementById('timeframeSelect')?.value || 'all');
    const eventTypes = encodeURIComponent(selectedEventTypes.join(','));
    const tsParams = overrides.from_ts ? `&from_ts=${overrides.from_ts}&to_ts=${overrides.to_ts}` : '';

    // If not a custom brush call, clear any previous custom range UI
    if (!overrides.from_ts) {
        const customOpt = document.getElementById('customRangeOption');
        if (customOpt) customOpt.remove();
        const indicator = document.getElementById('timeline-range-indicator');
        if (indicator) indicator.style.display = 'none';
        const overlay = document.getElementById('timeline-brush-overlay');
        if (overlay) overlay.style.display = 'none';
    }
// -----------------------------
// EVENTS TIMELINE (+ Seed Collection overlay)
// -----------------------------
const bucket = 'month';
const resTimeline = await fetch(`/api/analytics/events_timeline?bucket=${bucket}&range=${range}&event_types=${eventTypes}${tsParams}`);
const timeline = await resTimeline.json();
const resUnique = await fetch(`/api/analytics/unique_traps_timeline?range=${range}&event_types=${eventTypes}${tsParams}`);
const unique = await resUnique.json();
const resSeed = await fetch(`/api/analytics/seed_data_monthly?range=${range}${tsParams}`);
const seed = await resSeed.json();

// Merge event-timeline labels and seed-data labels into one chronological master list,
// since seed collection dates may fall in months with no trap events.
function monthLabelToSortKey(label) {
    const [mon, yr] = label.split('-');
    const monthIndex = new Date(`${mon} 1 2000`).getMonth();
    return (2000 + parseInt(yr, 10)) * 12 + monthIndex;
}
const labelSet = new Map(); // sortKey -> label
[...timeline.labels, ...seed.labels].forEach(l => labelSet.set(monthLabelToSortKey(l), l));
const masterLabels = [...labelSet.entries()].sort((a, b) => a[0] - b[0]).map(e => e[1]);

function reindex(labels, values) {
    const map = new Map(labels.map((l, i) => [l, values[i]]));
    return masterLabels.map(l => map.get(l) ?? 0);
}
const totalEventsData = reindex(timeline.labels, timeline.data);
const uniqueTrapsData = reindex(unique.labels, unique.data);
// Build dynamic seed series — one per species in the imported dataset
const seedSeriesData = {};
if (seed.species) {
    seed.species.forEach(sp => {
        seedSeriesData[sp] = reindex(seed.labels, seed.series[sp] || []);
    });
}

// Seed data only exists if something has been imported
const hasSeedData = seed.labels && seed.labels.length > 0;
window._lastSeedDataAvailable = hasSeedData;

// Toggle button — only shown when seed data has actually been imported
const seedToggleBtn = document.getElementById('seedDataToggleBtn');
if (seedToggleBtn) {
    seedToggleBtn.style.display = hasSeedData ? 'inline-block' : 'none';
}
if (typeof window._seedDataVisible === 'undefined') window._seedDataVisible = true;
const showSeed = hasSeedData && window._seedDataVisible;

const datasets = [
    {
        type: 'line',
        label: 'Total Events',
        data: totalEventsData,
        fill: false,
        yAxisID: 'y',
        borderColor: '#e74c3c',
        backgroundColor: '#e74c3c'
    },
    {
        type: 'line',
        label: 'Unique Traps',
        data: uniqueTrapsData,
        fill: false,
        tension: 0.3,
        yAxisID: 'y',
        borderColor: '#3498db',
        backgroundColor: '#3498db'
    }
];
if (showSeed && seed.species && seed.species.length > 0) {
    // Colour palette for seed species — cycles if more species than colours
    const seedColours = [
        'rgba(155, 89, 182, 0.7)',
        'rgba(52, 152, 219, 0.7)',
        'rgba(39, 174, 96, 0.7)',
        'rgba(230, 126, 34, 0.7)',
        'rgba(231, 76, 60, 0.7)',
        'rgba(26, 188, 156, 0.7)',
        'rgba(241, 196, 15, 0.7)',
        'rgba(149, 165, 166, 0.7)',
        'rgba(52, 73, 94, 0.7)',
        'rgba(211, 84, 0, 0.7)'
    ];
    const placeLabel = seed.monitoring_place ? ` (${seed.monitoring_place})` : '';
    seed.species.forEach((sp, idx) => {
        datasets.push({
            type: 'bar',
            label: `${sp}${idx === 0 ? placeLabel : ''}`,
            data: seedSeriesData[sp],
            stack: 'seed',
            yAxisID: 'y1',
            backgroundColor: seedColours[idx % seedColours.length]
        });
    });
}

const scalesConfig = {
    y: {
        type: 'linear',
        position: 'left',
        beginAtZero: true,
        title: { display: true, text: 'Trap Events' }
    }
};
if (showSeed) {
    scalesConfig.y1 = {
        type: 'linear',
        position: 'right',
        beginAtZero: true,
        grid: { drawOnChartArea: false },
        title: { display: true, text: 'Seed Count' }
    };
}

const ctxTimeline = document.getElementById('monthlyChart')?.getContext('2d');
if (ctxTimeline) {
    if (window.timelineChart && typeof window.timelineChart.destroy === 'function') {
        window.timelineChart.destroy();
    }
    window.timelineChart = new Chart(ctxTimeline, {
        type: 'bar',
        data: {
            labels: masterLabels,
            datasets: datasets
        },
        options: {
            scales: scalesConfig
        }
    });

    // ---- Drag-to-select range ----
    initTimelineBrush(window.timelineChart, masterLabels, overrides._fromLabel, overrides._toLabel);
}


    // -----------------------------
    // SEASONAL
    // -----------------------------
    const resSeason = await fetch(`/api/analytics/seasonal?range=${range}&event_types=${eventTypes}${tsParams}`);
    const seasonal = await resSeason.json();
    const ctxSeason = document.getElementById('seasonalChart')?.getContext('2d');
    if (ctxSeason) {
        if (window.seasonChart && typeof window.seasonChart.destroy === 'function') {
            window.seasonChart.destroy();
        }
        // Colour palette — one per year, cycles if needed
        const yearColours = [
            'rgba(52,152,219,0.8)',  'rgba(39,174,96,0.8)',   'rgba(231,76,60,0.8)',
            'rgba(155,89,182,0.8)', 'rgba(230,126,34,0.8)',  'rgba(26,188,156,0.8)',
            'rgba(241,196,15,0.8)', 'rgba(149,165,166,0.8)', 'rgba(52,73,94,0.8)',
            'rgba(211,84,0,0.8)'
        ];
        const datasets = (seasonal.series || []).map((s, idx) => ({
            label: s.year,
            data: s.data,
            stack: 'season',
            backgroundColor: yearColours[idx % yearColours.length]
        }));
        window.seasonChart = new Chart(ctxSeason, {
            type: 'bar',
            data: {
                labels: seasonal.labels,
                datasets: datasets
            },
            options: {
                scales: {
                    x: { stacked: true },
                    y: { stacked: true, beginAtZero: true,
                         title: { display: true, text: 'Events' } }
                }
            }
        });
    }

    // -----------------------------
    // TIME OF DAY 
    // -----------------------------
    const resTime = await fetch(`/api/analytics/hourly?range=${range}&event_types=${eventTypes}${tsParams}`);
    const hourly = await resTime.json();

    const ctxTime = document.getElementById('timeChart')?.getContext('2d');
    if (ctxTime) {
        if (window.timeChart && typeof window.timeChart.destroy === 'function') {
            window.timeChart.destroy();
        }
        const yearColours = [
            'rgba(52,152,219,0.8)',  'rgba(39,174,96,0.8)',   'rgba(231,76,60,0.8)',
            'rgba(155,89,182,0.8)', 'rgba(230,126,34,0.8)',  'rgba(26,188,156,0.8)',
            'rgba(241,196,15,0.8)', 'rgba(149,165,166,0.8)', 'rgba(52,73,94,0.8)',
            'rgba(211,84,0,0.8)'
        ];
        const hourDatasets = (hourly.series || []).map((s, idx) => ({
            label: s.year,
            data: s.data,
            stack: 'hour',
            backgroundColor: yearColours[idx % yearColours.length]
        }));
        window.timeChart = new Chart(ctxTime, {
            type: 'bar',
            data: {
                labels: hourly.labels,
                datasets: hourDatasets
            },
            options: {
                scales: {
                    x: { stacked: true, title: { display: true, text: 'Hour of Day' } },
                    y: { stacked: true, beginAtZero: true, title: { display: true, text: 'Events' } }
                }
            }
        });
    }

    // -----------------------------
    // MOST ACTIVE TRAPS
    // -----------------------------
    const resActive = await fetch(`/api/analytics/most_active_traps?range=${range}&event_types=${eventTypes}${tsParams}`);
    const active = await resActive.json();

    const ctxActive = document.getElementById('mostActiveTrapsChart')?.getContext('2d');

    if (ctxActive) {
        if (window.mostActiveTrapsChart && typeof window.mostActiveTrapsChart.destroy === 'function') {
            window.mostActiveTrapsChart.destroy();
        }

        window.mostActiveTrapsChart = new Chart(ctxActive, {
            type: 'bar',
            data: {
                labels: active.labels,
                datasets: [{
                    label: 'Events',
                    data: active.data
                }]
            }
        });
    }


    // -----------------------------
    // GAS STATUS BY MONTH
    // -----------------------------
    const resGas = await fetch(`/api/analytics/gas_status_monthly?range=${range}${tsParams}`);
    const gas = await resGas.json();
    window._lastGasData = gas; // store for toggle rebuild
    if (typeof window._gasStatusPercent === 'undefined') window._gasStatusPercent = false;
    renderGasStatusChart(gas, window._gasStatusPercent);
    // -----------------------------
    // LURE STATUS BY MONTH
    // -----------------------------
    const resLure = await fetch(`/api/analytics/lure_status_monthly?range=${range}${tsParams}`);
    const lure = await resLure.json();
    window._lastLureData = lure; // store for toggle rebuild
    if (typeof window._lureStatusPercent === 'undefined') window._lureStatusPercent = false;
    renderLureStatusChart(lure, window._lureStatusPercent);
    // -----------------------------
    // UPDATE CHART TITLES (AFTER RENDER)
    // -----------------------------

    function updateChartTitle(id, base) {
        const el = document.getElementById(id);
        if (!el) return;
        const sel = document.getElementById('timeframeSelect');
        const label = sel?.options?.[sel.selectedIndex]?.text || '';
        el.textContent = label ? `${base} (${label})` : base;
    }
    updateChartTitle('monthlyChartTitle', 'Strikes by Month');
    updateChartTitle('seasonalChartTitle', 'Strikes by Season');
    updateChartTitle('timeChartTitle', 'Strikes by Time of Day');
    updateChartTitle('mostActiveTrapsTitle', 'Most Active Traps');
    updateChartTitle('gasStatusChartTitle', 'Gas Status by Trip - from Field Notes');
    updateChartTitle('lureStatusChartTitle', 'Lure Status by Trip - from Field Notes');
}

// -----------------------------
// TIMELINE BRUSH (drag to filter)
// -----------------------------

function initTimelineBrush(chart, labels, activeFromLabel, activeToLabel) {
    const canvas = chart.canvas;

    // Remove any previous brush state/listeners by replacing the canvas clone trick
    // We store cleanup on the canvas element itself
    if (canvas._brushCleanup) canvas._brushCleanup();

    let dragStart = null;   // x pixel
    let dragEnd = null;
    let isDragging = false;

    // Overlay div sits on top of canvas for drawing the selection highlight
    let overlay = document.getElementById('timeline-brush-overlay');
    if (!overlay) {
        overlay = document.createElement('div');
        overlay.id = 'timeline-brush-overlay';
        overlay.style.cssText = `
            position: absolute;
            pointer-events: none;
            background: rgba(99, 132, 255, 0.18);
            border: 1.5px solid rgba(99, 132, 255, 0.7);
            top: 0; height: 100%;
            display: none;
            z-index: 10;
        `;
        // Canvas wrapper needs position:relative
        const wrapper = canvas.parentElement;
        wrapper.style.position = 'relative';
        wrapper.appendChild(overlay);
    }

    // Clear range indicator
    let indicator = document.getElementById('timeline-range-indicator');
    if (!indicator) {
        indicator = document.createElement('div');
        indicator.id = 'timeline-range-indicator';
        indicator.style.cssText = `
            display: none;
            margin-top: 6px;
            font-size: 0.85em;
            color: #666;
        `;
        canvas.parentElement.appendChild(indicator);
    }

    function labelIndexFromX(x) {
        // Chart.js v3/v4: use scales to map pixel → data index
        const xScale = chart.scales.x;
        if (!xScale) return null;
        // getValueForPixel returns label index for category scale
        let idx = Math.round(xScale.getValueForPixel(x));
        idx = Math.max(0, Math.min(idx, labels.length - 1));
        return idx;
    }

    function pixelFromLabelIndex(idx) {
        const xScale = chart.scales.x;
        if (!xScale) return null;
        return xScale.getPixelForValue(idx);
    }

    function updateOverlay(x1, x2) {
        const chartArea = chart.chartArea;
        const left = Math.max(chartArea.left, Math.min(x1, x2));
        const right = Math.min(chartArea.right, Math.max(x1, x2));
        const canvasRect = canvas.getBoundingClientRect();
        const wrapperRect = canvas.parentElement.getBoundingClientRect();
        const offsetLeft = canvasRect.left - wrapperRect.left;
        const offsetTop = canvasRect.top - wrapperRect.top;

        overlay.style.left = (offsetLeft + left) + 'px';
        overlay.style.width = (right - left) + 'px';
        overlay.style.top = (offsetTop + chartArea.top) + 'px';
        overlay.style.height = (chartArea.bottom - chartArea.top) + 'px';
        overlay.style.display = 'block';
    }

    function labelToTimestamp(labelStr) {
        // Parses "Oct-23" → UTC Unix timestamp (start of that month in UTC)
        const [mon, yr] = labelStr.split('-');
        const fullYear = 2000 + parseInt(yr, 10);
        const monthIndex = new Date(`${mon} 1 2000`).getMonth();
        return Math.floor(Date.UTC(fullYear, monthIndex, 1) / 1000);
    }

    function labelToTimestampEnd(labelStr) {
        // End of month in UTC: start of next month - 1 second
        const [mon, yr] = labelStr.split('-');
        const fullYear = 2000 + parseInt(yr, 10);
        const monthIndex = new Date(`${mon} 1 2000`).getMonth();
        return Math.floor(Date.UTC(fullYear, monthIndex + 1, 1) / 1000) - 1;
    }

    function getCanvasX(e) {
        const rect = canvas.getBoundingClientRect();
        return (e.clientX - rect.left) * (canvas.width / rect.width);
    }

    const onMouseDown = (e) => {
        const x = getCanvasX(e);
        const chartArea = chart.chartArea;
        if (x < chartArea.left || x > chartArea.right) return;
        isDragging = true;
        dragStart = x;
        dragEnd = x;
        overlay.style.display = 'none';
        e.preventDefault();
    };

    const onMouseMove = (e) => {
        if (!isDragging) return;
        dragEnd = getCanvasX(e);
        updateOverlay(dragStart, dragEnd);
    };

    const onMouseUp = (e) => {
        if (!isDragging) return;
        isDragging = false;
        dragEnd = getCanvasX(e);

        const idxA = labelIndexFromX(Math.min(dragStart, dragEnd));
        const idxB = labelIndexFromX(Math.max(dragStart, dragEnd));

        // Require at least 1 label span — ignore accidental clicks
        //console.log('brush idxA:', idxA, 'idxB:', idxB, 'labels:', labels[idxA], labels[idxB]);
        //if (idxA === null || idxB === null || idxA === idxB) {
        //    overlay.style.display = 'none';
        //    console.log('brush bailed — same index or null');
        //    return;
       //}

        // Allow down to a single month to be selected - Only bail on null or zero-pixel click (dragStart === dragEnd)
        console.log('brush idxA:', idxA, 'idxB:', idxB, 'labels:', labels[idxA], labels[idxB]);
        if (idxA === null || idxB === null || dragStart === dragEnd) {
            overlay.style.display = 'none';
            console.log('brush bailed — null or zero drag');
            return;
        }

        const fromTs = labelToTimestamp(labels[idxA]);
        const toTs = labelToTimestampEnd(labels[idxB]);

        // Show indicator with clear button
        indicator.style.display = 'block';
        indicator.innerHTML = `
            Filtered: <strong>${labels[idxA]}</strong> → <strong>${labels[idxB]}</strong>
            &nbsp;<a href="#" id="clearBrushRange" style="color:#e55; text-decoration:none;">[clear]</a>
        `;

        document.getElementById('clearBrushRange')?.addEventListener('click', (ev) => {
            ev.preventDefault();
            overlay.style.display = 'none';
            indicator.style.display = 'none';
            const customOpt = document.getElementById('customRangeOption');
            if (customOpt) customOpt.remove();
            const sel = document.getElementById('timeframeSelect');
            if (sel) sel.value = 'all';
            loadAnalytics();
        });

        // Fire analytics reload with custom timestamp range
        const sel = document.getElementById('timeframeSelect');
        if (sel && !document.getElementById('customRangeOption')) {
            const opt = document.createElement('option');
            opt.value = 'custom';
            opt.id = 'customRangeOption';
            opt.textContent = 'Custom';
            sel.appendChild(opt);
        }
        if (sel) sel.value = 'custom';
        loadAnalytics({ from_ts: fromTs, to_ts: toTs, _fromLabel: labels[idxA], _toLabel: labels[idxB] });

    };

    canvas.addEventListener('mousedown', onMouseDown);
    window.addEventListener('mousemove', onMouseMove);
    window.addEventListener('mouseup', onMouseUp);

    // Cleanup for next chart rebuild
    canvas._brushCleanup = () => {
        canvas.removeEventListener('mousedown', onMouseDown);
        window.removeEventListener('mousemove', onMouseMove);
        window.removeEventListener('mouseup', onMouseUp);
        overlay.style.display = 'none';
        indicator.style.display = 'none';
    };

    // Restore indicator if a custom range was active before chart rebuild
    if (activeFromLabel && activeToLabel) {
        indicator.style.display = 'block';
        indicator.innerHTML = `
            Filtered: <strong>${activeFromLabel}</strong> → <strong>${activeToLabel}</strong>
            &nbsp;<a href="#" id="clearBrushRange" style="color:#e55; text-decoration:none;">[clear]</a>
        `;
        document.getElementById('clearBrushRange')?.addEventListener('click', (ev) => {
            ev.preventDefault();
            overlay.style.display = 'none';
            indicator.style.display = 'none';
            const customOpt = document.getElementById('customRangeOption');
            if (customOpt) customOpt.remove();
            const sel = document.getElementById('timeframeSelect');
            if (sel) sel.value = 'all';
            loadAnalytics();
        });
    }
}

// -----------------------------
// CSV UPLOAD
// -----------------------------
function setupCSVUpload() {
    const input = document.getElementById('csvFileInput');
    const area = document.getElementById('csvUploadArea');

    if (!input || !area) return;

    if (area.dataset.bound) return;
    area.dataset.bound = "true";

    // click → open file picker
    area.addEventListener('click', () => input.click());

    // file select
    input.addEventListener('change', async (e) => {
        if (e.target.files.length === 0) return;

        const formData = new FormData();
        formData.append('file', e.target.files[0]);

        const res = await fetch('/api/upload_csv_events', { method: 'POST', body: formData });

        if (!res.ok) {
            const text = await res.text();
            console.error(text);
            alert('Upload failed');
            return;
        }

        const data = await res.json();
        alert(data.message || 'CSV uploaded');
    });

    // drag over
    area.addEventListener('dragover', (e) => {
        e.preventDefault();
        area.classList.add('dragging');
    });

    area.addEventListener('dragleave', () => {
        area.classList.remove('dragging');
    });

    // drop
    area.addEventListener('drop', async (e) => {
        e.preventDefault();
        area.classList.remove('dragging');

        if (e.dataTransfer.files.length === 0) return;

        const formData = new FormData();
        formData.append('file', e.dataTransfer.files[0]);

        const res = await fetch('/api/upload_csv', {
            method: 'POST',
            body: formData
        });

        const data = await res.json();
        alert(data.message || 'CSV uploaded');
    });
setupFieldEventsUpload();
setupGNSummaryUpload(); 
setupSeedUpload();
}


function setupFieldEventsUpload() {
    const input = document.getElementById('fieldEventsCsvInput');
    const area  = document.getElementById('fieldEventsUploadArea');
    if (!input || !area) return;
    if (area.dataset.bound) return;
    area.dataset.bound = 'true';

    function showImportStatus(msg, isError) {
        const el = document.getElementById('fieldImportStatus');
        if (!el) return;
        el.style.display = 'block';
        el.style.color = isError ? '#e74c3c' : '#27ae60';
        el.textContent = msg;
    }

    async function doUpload(file, confirmUnmatched = false) {
        showImportStatus('Uploading…', false);
        const formData = new FormData();
        formData.append('file', file);
        if (confirmUnmatched) formData.append('confirm_unmatched', 'true');

        try {
            const res = await fetch('/api/upload_field_events_csv', {
                method: 'POST',
                body: formData
            });
            const data = await res.json();

            if (!res.ok || data.error) {
                showImportStatus('Error: ' + (data.error || 'Upload failed'), true);
                return;
            }

            if (data.status === 'unmatched') {
                const suggestions = data.suggestions || {};
                const lines = data.unmatched_traps.map(name => {
                    const matches = suggestions[name];
                    if (matches && matches.length > 0) {
                        return `  • "${name}" — did you mean: ${matches.join(', ')}?`;
                    }
                    return `  • "${name}" — no close match found`;
                });
                const msg = [
                    data.message,
                    `${data.unmatched_count} rows affected. ${data.matched_count} rows ready to import.`,
                    '',
                    'Unmatched trap names:',
                    ...lines,
                    '',
                    'Click OK to import matched rows only, or Cancel to abort and fix the file.'
                ].join('\n');
                if (window.confirm(msg)) {
                    doUpload(area._lastFile, true);
                } else {
                    showImportStatus('Import cancelled. Please fix the trap names and re-upload.', true);
                }
                return;
            }            

            let msg = data.message || 'Import complete.';
            if (data.errors && data.errors.length > 0) {
                msg += ' Issues: ' + data.errors.join('; ');
            }
            showImportStatus(msg, false);

        } catch (err) {
            showImportStatus('Network error: ' + err.message, true);
        }
    }

    area.addEventListener('click', () => input.click());

    input.addEventListener('change', (e) => {
        if (e.target.files.length === 0) return;
        area._lastFile = e.target.files[0];
        doUpload(e.target.files[0]);
        e.target.value = '';
    });

    area.addEventListener('dragover', (e) => {
        e.preventDefault();
        area.classList.add('dragging');
    });

    area.addEventListener('dragleave', () => {
        area.classList.remove('dragging');
    });

    area.addEventListener('drop', (e) => {
        e.preventDefault();
        area.classList.remove('dragging');
        if (e.dataTransfer.files.length === 0) return;
        area._lastFile = e.dataTransfer.files[0];
        doUpload(e.dataTransfer.files[0]);
    });
}

function setupGNSummaryUpload() {
    const input = document.getElementById('gnSummaryCsvInput');
    const area  = document.getElementById('gnSummaryUploadArea');
    if (!input || !area) return;
    if (area.dataset.bound) return;
    area.dataset.bound = 'true';

    function showStatus(msg, isError) {
        const el = document.getElementById('gnImportStatus');
        if (!el) return;
        el.style.display = 'block';
        el.style.color = isError ? '#e74c3c' : '#27ae60';
        el.textContent = msg;
    }

    async function doUpload(file) {
        showStatus('Uploading…', false);
        const formData = new FormData();
        formData.append('file', file);
        try {
            const res = await fetch('/api/upload_gn_summary_csv', {
                method: 'POST',
                body: formData
            });
            const data = await res.json();
            if (!res.ok || data.error) {
                showStatus('Error: ' + (data.error || 'Upload failed'), true);
            } else {
                showStatus(data.message || 'Import complete.', false);
            }
        } catch (err) {
            showStatus('Network error: ' + err.message, true);
        }
    }

    area.addEventListener('click', () => input.click());

    input.addEventListener('change', (e) => {
        if (e.target.files.length === 0) return;
        doUpload(e.target.files[0]);
        e.target.value = '';
    });

    area.addEventListener('dragover', (e) => {
        e.preventDefault();
        area.classList.add('dragging');
    });

    area.addEventListener('dragleave', () => area.classList.remove('dragging'));

    area.addEventListener('drop', (e) => {
        e.preventDefault();
        area.classList.remove('dragging');
        if (e.dataTransfer.files.length === 0) return;
        doUpload(e.dataTransfer.files[0]);
    });
}

async function populateExportEventTypes() {
    // Called when the settings page is shown.
    // Fetches event types from the DB and populates the export filter dropdown.
    const select = document.getElementById('exportEventType');
    if (!select) return;
    // Keep the "All" option, remove any previously loaded options
    while (select.options.length > 1) select.remove(1);
    try {
        const res = await fetch('/api/event_types');
        if (!res.ok) return;
        const types = await res.json();
        types.forEach(t => {
            const opt = document.createElement('option');
            opt.value = t.event_type;
            opt.textContent = t.event_type + (t.event_description ? ` — ${t.event_description}` : '');
            select.appendChild(opt);
        });
    } catch (err) {
        console.warn('Could not load event types:', err);
    }
}


function exportEventData() {
    const eventType = document.getElementById('exportEventType')?.value || '';
    const dateFrom  = document.getElementById('exportDateFrom')?.value || '';
    const dateTo    = document.getElementById('exportDateTo')?.value || '';

    const statusEl = document.getElementById('exportStatus');

    const params = new URLSearchParams();
    if (eventType) params.set('event_type', eventType);
    if (dateFrom)  params.set('date_from', dateFrom);
    if (dateTo)    params.set('date_to', dateTo);

    const url = '/api/export_field_events_csv?' + params.toString();

    // Trigger download by creating a temporary anchor
    const a = document.createElement('a');
    a.href = url;
    a.download = `trap_events_export_${new Date().toISOString().slice(0,10)}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);

    if (statusEl) {
        statusEl.textContent = 'Download started.';
        statusEl.style.color = '#27ae60';
        setTimeout(() => { statusEl.textContent = ''; }, 4000);
    }
}

// ---------------------
// SETTINGS
// --------------------
async function loadSettings() {

    const res = await fetch('/api/settings');
    const settings = await res.json();

// Make settings globally available
    window.appSettings = settings;

    if (settings.timezone) {
        document.getElementById('timezone').value =
            settings.timezone;
    }

    if (settings.date_format) {
        document.getElementById('dateFormat').value =
            settings.date_format;
    }
}

function saveSettings() {

    const timezone =
        document.getElementById('timezone').value;

    const date_format =
        document.getElementById('dateFormat').value;

    fetch('/api/settings', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
            timezone,
            date_format
        })
    });

    alert('Settings saved');
}

function formatDate(timestamp) {

    const settings =
        window.appSettings || {};

    const format =
        settings.date_format || 'dd-mmm-yyyy';

    const d = new Date(timestamp * 1000);

    const day =
        String(d.getDate()).padStart(2, '0');

    const month =
        String(d.getMonth() + 1).padStart(2, '0');

    const year =
        d.getFullYear();

    const monthNames = [
        'Jan','Feb','Mar','Apr','May','Jun',
        'Jul','Aug','Sep','Oct','Nov','Dec'
    ];

    const monthText =
        monthNames[d.getMonth()];

    switch(format) {

        case 'dd-mm-yyyy':
            return `${day}-${month}-${year}`;

        case 'mm-dd-yyyy':
            return `${month}-${day}-${year}`;

        case 'yyyy-mm-dd':
            return `${year}-${month}-${day}`;

        case 'dd-mmm-yyyy':
        default:
            return `${day}-${monthText}-${year}`;
    }
}

// -----------------------------
// INIT
// -----------------------------
document.addEventListener('DOMContentLoaded', async () => {
    // 1. AUTH FIRST (critical fix)
    await loadCurrentUser();
    // 2. CORE DATA LOAD — Traps is now the default landing page
    await loadDashboardEventTypes();
    loadGroups();
    initMap();
    loadTraps(currentTrapPage);
    loadMapTraps();
    initTrapTimeline();
    setTimeout(() => map?.invalidateSize(), 150);
    // 3. OPTIONAL UI MODULES
    loadUsers();
    await loadSettings();
    console.log('✓ CLEAN dashboard loaded');
});

// -----------------------------
// GLOBAL EXPORTS (unchanged)
// -----------------------------
window.showModal = showModal;
window.closeModal = closeModal;
window.addTrap = addTrap;
window.deleteTrap = deleteTrap;
window.loadSettings = loadSettings;
window.saveSettings = saveSettings;
window.loadUsers = loadUsers;
window.updateTopoLayer = updateTopoLayer;
window.showPage = showPage;
