# Trash Bin Dashboard

Node + Express dashboard for Raspberry Pi deployments where:

- Arduino handles bin level detection and servo logic
- Raspberry Pi reads Arduino serial messages
- MongoDB stores full-bin events
- A browser dashboard shows current bin state and full frequency
- An optional GSM module sends SMS alerts when a bin becomes full

## What The Arduino Already Sends

Your current sketch already emits lines like:

- `SYSTEM:boot`
- `SYSTEM:ready`
- `FULL:paper`
- `FULL:plastic`
- `FULL:metal`

This app can consume those `FULL:*` lines immediately.

## Quick Start

1. Copy env defaults:

```sh
cp .env.example .env
```

2. Install dependencies:

```sh
npm install
```

3. Start the dashboard:

```sh
npm start
```

4. Open:

```text
http://127.0.0.1:3001
```

## MongoDB Configuration

By default the app uses:

```text
mongodb://127.0.0.1:27017
```

with database:

```text
trash_dashboard
```

If your MongoDB on this laptop uses a different port, host, or auth settings, set `MONGODB_URI` in `.env`.

## Raspberry Pi Serial Setup

Set the Arduino serial port in `.env`:

```text
SERIAL_PORT=/dev/ttyACM0
SERIAL_BAUD_RATE=9600
```

When enabled, the Node server reads newline-delimited Arduino messages and updates the dashboard automatically.

## API Endpoints

- `GET /api/dashboard` current status, counts, recent events
- `POST /api/status` manually mark a bin `full` or `empty`
- `POST /api/serial` inject a raw Arduino-style line for testing

Example:

```json
{
  "binType": "paper",
  "status": "full"
}
```

## GSM Module Notes

This app includes a basic serial GSM hook for AT-command modules such as SIM800L/SIM900A.

Set in `.env`:

```text
GSM_ENABLED=true
GSM_PORT=/dev/ttyUSB0
GSM_BAUD_RATE=9600
GSM_PHONE_NUMBER=09XXXXXXXXX
```

Current behavior:

- when a bin transitions from `empty` to `full`
- the app logs the event in MongoDB
- then attempts to send an SMS alert

## Recommended Architecture

```text
Arduino -> USB serial -> Raspberry Pi Node server -> Wi-Fi -> Browser dashboard
                                        |
                                        +-> MongoDB
                                        +-> GSM SMS alerts
```

## Next Practical Step

Move this folder to the Pi or keep it in the repo and run it there, then point `SERIAL_PORT` at the Arduino and `MONGODB_URI` at your laptop MongoDB instance or a Pi-local MongoDB instance.
