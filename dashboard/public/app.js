const binGrid = document.getElementById('bin-grid');
const totalFullEvents = document.getElementById('total-full-events');
const todayFullEvents = document.getElementById('today-full-events');
const lastRefresh = document.getElementById('last-refresh');
const recentEvents = document.getElementById('recent-events');
const manualForm = document.getElementById('manual-form');
const manualBin = document.getElementById('manual-bin');

function formatDate(value) {
  if (!value) {
    return '--';
  }

  return new Date(value).toLocaleString();
}

function createBinCard(bin) {
  return `
    <article class="bin-card ${bin.status}">
      <div class="card-header">
        <div>
          <h2>${bin.binType[0].toUpperCase()}${bin.binType.slice(1)} Bin</h2>
          <p class="muted">Updated by ${bin.updatedBy}</p>
        </div>
        <span class="status-pill ${bin.status}">${bin.status.toUpperCase()}</span>
      </div>
      <div class="metric-list">
        <div class="metric-row">
          <span class="meta-label">Times full</span>
          <span class="metric-value">${bin.fullCount}</span>
        </div>
        <div class="metric-row">
          <span class="meta-label">Today</span>
          <span class="metric-value">${bin.todayFullCount}</span>
        </div>
        <div class="metric-row">
          <span class="meta-label">Last changed</span>
          <span class="metric-value">${formatDate(bin.lastChangedAt)}</span>
        </div>
        <div class="metric-row">
          <span class="meta-label">Last full</span>
          <span class="metric-value">${formatDate(bin.lastFullAt)}</span>
        </div>
      </div>
    </article>
  `;
}

function renderEvents(events) {
  if (!events.length) {
    recentEvents.innerHTML = '<div class="event-row"><span class="muted">No full events recorded yet.</span></div>';
    return;
  }

  recentEvents.innerHTML = events
    .map(
      (event) => `
        <div class="event-row">
          <div>
            <div class="event-bin">${event.binType}</div>
            <div class="muted">${event.source}</div>
          </div>
          <div>${formatDate(event.createdAt)}</div>
        </div>
      `
    )
    .join('');
}

async function loadDashboard() {
  const response = await fetch('/api/dashboard');
  const data = await response.json();

  binGrid.innerHTML = data.bins.map(createBinCard).join('');
  totalFullEvents.textContent = data.totals.fullEvents;
  todayFullEvents.textContent = data.totals.todayFullEvents;
  lastRefresh.textContent = new Date(data.generatedAt).toLocaleTimeString();
  renderEvents(data.recentEvents);
}

async function postJson(url, payload) {
  const response = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify(payload)
  });

  if (!response.ok) {
    const error = await response.json().catch(() => ({ error: 'Request failed.' }));
    throw new Error(error.error || 'Request failed.');
  }
}

manualForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  const submitter = event.submitter;
  const status = submitter?.dataset.status;

  if (!status) {
    return;
  }

  await postJson('/api/status', {
    binType: manualBin.value,
    status,
    source: 'dashboard-demo'
  });

  await loadDashboard();
});

document.querySelectorAll('[data-line]').forEach((button) => {
  button.addEventListener('click', async () => {
    await postJson('/api/serial', { line: button.dataset.line });
    await loadDashboard();
  });
});

loadDashboard();
setInterval(loadDashboard, 5000);
