import 'dotenv/config';
import express from 'express';
import path from 'path';
import { fileURLToPath } from 'url';
import { MongoClient } from 'mongodb';
import { SerialPort, ReadlineParser } from 'serialport';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = Number.parseInt(process.env.PORT || '3001', 10);
const MONGODB_URI = process.env.MONGODB_URI || 'mongodb://127.0.0.1:27017';
const MONGODB_DB = process.env.MONGODB_DB || 'trash_dashboard';
const SERIAL_PORT_PATH = process.env.SERIAL_PORT || '';
const SERIAL_BAUD_RATE = Number.parseInt(process.env.SERIAL_BAUD_RATE || '9600', 10);
const GSM_ENABLED = String(process.env.GSM_ENABLED || 'false').toLowerCase() === 'true';
const GSM_PORT_PATH = process.env.GSM_PORT || '';
const GSM_BAUD_RATE = Number.parseInt(process.env.GSM_BAUD_RATE || '9600', 10);
const GSM_PHONE_NUMBER = process.env.GSM_PHONE_NUMBER || '';

const BIN_TYPES = ['paper', 'plastic', 'metal'];
const EMPTY_STATE = 'empty';
const FULL_STATE = 'full';

const app = express();
app.use(express.json());
app.use(express.static(path.join(__dirname, 'public')));

let db;
let binStatesCollection;
let binEventsCollection;

const runtimeState = new Map(
  BIN_TYPES.map((binType) => [
    binType,
    {
      binType,
      status: EMPTY_STATE,
      lastChangedAt: null,
      lastFullAt: null,
      updatedBy: 'bootstrap'
    }
  ])
);

let gsmPort = null;

function normalizeBinType(value) {
  return String(value || '').trim().toLowerCase();
}

function normalizeStatus(value) {
  return String(value || '').trim().toLowerCase();
}

function isKnownBinType(binType) {
  return BIN_TYPES.includes(binType);
}

async function connectMongo() {
  const client = new MongoClient(MONGODB_URI);
  await client.connect();
  db = client.db(MONGODB_DB);
  binStatesCollection = db.collection('bin_states');
  binEventsCollection = db.collection('bin_events');
  await binStatesCollection.createIndex({ binType: 1 }, { unique: true });
  await binEventsCollection.createIndex({ createdAt: -1 });
  await hydrateRuntimeState();
}

async function hydrateRuntimeState() {
  const docs = await binStatesCollection.find({}).toArray();
  for (const doc of docs) {
    if (isKnownBinType(doc.binType)) {
      runtimeState.set(doc.binType, {
        binType: doc.binType,
        status: doc.status,
        lastChangedAt: doc.lastChangedAt || null,
        lastFullAt: doc.lastFullAt || null,
        updatedBy: doc.updatedBy || 'mongo'
      });
    }
  }
}

async function seedDemoDataIfEmpty() {
  const stateCount = await binStatesCollection.countDocuments();
  const eventCount = await binEventsCollection.countDocuments();

  if (stateCount > 0 || eventCount > 0) {
    return;
  }

  await upsertBinState('paper', FULL_STATE, 'demo-seed');
  await upsertBinState('plastic', EMPTY_STATE, 'demo-seed');
  await upsertBinState('metal', EMPTY_STATE, 'demo-seed');
}

async function sendGsmText(message) {
  if (!GSM_ENABLED) {
    return { sent: false, reason: 'disabled' };
  }

  if (!gsmPort || !GSM_PHONE_NUMBER) {
    return { sent: false, reason: 'missing_port_or_phone' };
  }

  const commands = [
    'AT\r',
    'AT+CMGF=1\r',
    `AT+CMGS="${GSM_PHONE_NUMBER}"\r`,
    `${message}${String.fromCharCode(26)}`
  ];

  for (const command of commands) {
    await new Promise((resolve, reject) => {
      gsmPort.write(command, (error) => {
        if (error) {
          reject(error);
          return;
        }
        gsmPort.drain((drainError) => {
          if (drainError) {
            reject(drainError);
            return;
          }
          setTimeout(resolve, 300);
        });
      });
    });
  }

  return { sent: true };
}

async function recordFullEvent(binType, source) {
  const createdAt = new Date();
  const event = {
    binType,
    status: FULL_STATE,
    source,
    createdAt
  };

  await binEventsCollection.insertOne(event);

  try {
    await sendGsmText(`[Trash Monitor] ${binType.toUpperCase()} bin is FULL at ${createdAt.toLocaleString('en-PH')}`);
  } catch (error) {
    console.error('GSM send failed:', error.message);
  }

  return event;
}

async function upsertBinState(binType, status, source) {
  const current = runtimeState.get(binType);
  const now = new Date();
  const nextState = {
    binType,
    status,
    lastChangedAt: now,
    lastFullAt: status === FULL_STATE ? now : current?.lastFullAt || null,
    updatedBy: source
  };

  runtimeState.set(binType, nextState);

  await binStatesCollection.updateOne(
    { binType },
    {
      $set: {
        status: nextState.status,
        lastChangedAt: nextState.lastChangedAt,
        lastFullAt: nextState.lastFullAt,
        updatedBy: nextState.updatedBy
      }
    },
    { upsert: true }
  );

  if (!current || (current.status !== FULL_STATE && status === FULL_STATE)) {
    await recordFullEvent(binType, source);
  }

  return nextState;
}

function parseArduinoLine(line) {
  const trimmed = String(line || '').trim();
  if (!trimmed) {
    return null;
  }

  if (trimmed.startsWith('FULL:')) {
    return {
      kind: 'binStatus',
      binType: normalizeBinType(trimmed.split(':')[1]),
      status: FULL_STATE,
      raw: trimmed
    };
  }

  if (trimmed.startsWith('EMPTY:')) {
    return {
      kind: 'binStatus',
      binType: normalizeBinType(trimmed.split(':')[1]),
      status: EMPTY_STATE,
      raw: trimmed
    };
  }

  return {
    kind: 'log',
    raw: trimmed
  };
}

async function processArduinoLine(line, source = 'serial') {
  const parsed = parseArduinoLine(line);
  if (!parsed) {
    return null;
  }

  if (parsed.kind === 'binStatus' && isKnownBinType(parsed.binType)) {
    const state = await upsertBinState(parsed.binType, parsed.status, source);
    return { parsed, state };
  }

  return { parsed };
}

async function buildDashboardResponse() {
  const todayStart = new Date();
  todayStart.setHours(0, 0, 0, 0);

  const states = Array.from(runtimeState.values());
  const allTimeCounts = await binEventsCollection
    .aggregate([
      { $group: { _id: '$binType', count: { $sum: 1 } } }
    ])
    .toArray();

  const todayCounts = await binEventsCollection
    .aggregate([
      { $match: { createdAt: { $gte: todayStart } } },
      { $group: { _id: '$binType', count: { $sum: 1 } } }
    ])
    .toArray();

  const recentEvents = await binEventsCollection
    .find({})
    .sort({ createdAt: -1 })
    .limit(12)
    .toArray();

  const allTimeMap = Object.fromEntries(allTimeCounts.map((entry) => [entry._id, entry.count]));
  const todayMap = Object.fromEntries(todayCounts.map((entry) => [entry._id, entry.count]));

  return {
    generatedAt: new Date().toISOString(),
    bins: states.map((state) => ({
      ...state,
      fullCount: allTimeMap[state.binType] || 0,
      todayFullCount: todayMap[state.binType] || 0
    })),
    totals: {
      fullEvents: allTimeCounts.reduce((sum, entry) => sum + entry.count, 0),
      todayFullEvents: todayCounts.reduce((sum, entry) => sum + entry.count, 0)
    },
    recentEvents
  };
}

function openSerialListener() {
  if (!SERIAL_PORT_PATH) {
    console.log('Serial listener disabled: set SERIAL_PORT to enable Arduino input.');
    return;
  }

  const serialPort = new SerialPort({
    path: SERIAL_PORT_PATH,
    baudRate: SERIAL_BAUD_RATE
  });

  const parser = serialPort.pipe(new ReadlineParser({ delimiter: '\n' }));
  parser.on('data', async (line) => {
    try {
      const result = await processArduinoLine(line, 'arduino-serial');
      if (result?.parsed) {
        console.log('Arduino:', result.parsed.raw);
      }
    } catch (error) {
      console.error('Failed to process Arduino line:', error.message);
    }
  });

  serialPort.on('open', () => {
    console.log(`Arduino serial connected on ${SERIAL_PORT_PATH}`);
  });

  serialPort.on('error', (error) => {
    console.error('Arduino serial error:', error.message);
  });
}

function openGsmPort() {
  if (!GSM_ENABLED || !GSM_PORT_PATH) {
    if (GSM_ENABLED) {
      console.log('GSM enabled but GSM_PORT is missing.');
    }
    return;
  }

  gsmPort = new SerialPort({
    path: GSM_PORT_PATH,
    baudRate: GSM_BAUD_RATE,
    autoOpen: false
  });

  gsmPort.open((error) => {
    if (error) {
      console.error('Failed to open GSM port:', error.message);
      gsmPort = null;
      return;
    }
    console.log(`GSM module connected on ${GSM_PORT_PATH}`);
  });

  gsmPort.on('error', (error) => {
    console.error('GSM serial error:', error.message);
  });
}

app.get('/api/health', async (_request, response) => {
  const dashboard = await buildDashboardResponse();
  response.json({
    ok: true,
    mongo: Boolean(db),
    serialEnabled: Boolean(SERIAL_PORT_PATH),
    gsmEnabled: GSM_ENABLED,
    fullEvents: dashboard.totals.fullEvents
  });
});

app.get('/api/dashboard', async (_request, response, next) => {
  try {
    response.json(await buildDashboardResponse());
  } catch (error) {
    next(error);
  }
});

app.post('/api/status', async (request, response, next) => {
  try {
    const binType = normalizeBinType(request.body.binType);
    const status = normalizeStatus(request.body.status);
    const source = String(request.body.source || 'manual-dashboard');

    if (!isKnownBinType(binType)) {
      response.status(400).json({ error: 'Unknown binType.' });
      return;
    }

    if (![EMPTY_STATE, FULL_STATE].includes(status)) {
      response.status(400).json({ error: 'Status must be full or empty.' });
      return;
    }

    const state = await upsertBinState(binType, status, source);
    response.json({ ok: true, state });
  } catch (error) {
    next(error);
  }
});

app.post('/api/serial', async (request, response, next) => {
  try {
    const line = String(request.body.line || '');
    const result = await processArduinoLine(line, 'manual-serial-test');
    response.json({ ok: true, result });
  } catch (error) {
    next(error);
  }
});

app.use((error, _request, response, _next) => {
  console.error(error);
  response.status(500).json({ error: error.message || 'Internal server error.' });
});

async function start() {
  await connectMongo();
  await seedDemoDataIfEmpty();
  openSerialListener();
  openGsmPort();

  app.listen(PORT, () => {
    console.log(`Dashboard server running on http://127.0.0.1:${PORT}`);
  });
}

start().catch((error) => {
  console.error('Server failed to start:', error);
  process.exit(1);
});
