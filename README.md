# Frame the Immich — Samsung The Frame Art Mode & Immich Photo Gallery

**Turn your Samsung The Frame TV into an automated, self-hosted 4K digital art gallery powered by your Immich photo library.**

**Frame the Immich** is a lightweight, single-container Docker companion app with a modern Web UI. It curates photos from your self-hosted **Immich** server (albums, CLIP smart searches, "On This Day" memories, or custom library filters), composes face-aware `3840×2160` 4K landscapes and side-by-side portrait diptychs with optional film-style edits, and automates **Samsung Art Mode** rotation across one or more Frame TVs over your local network—with zero cloud dependencies.

---

## Screenshots

| Gallery Dashboard | Curation Studio |
| :---: | :---: |
| ![Gallery Dashboard](docs/screenshots/dashboard.png) | ![Curation Studio](docs/screenshots/curation-studio.png) |

| 4K Composition Preview | Home Assistant Integration |
| :---: | :---: |
| ![4K Composition Preview](docs/screenshots/curation-preview.png) | ![Home Assistant Integration](docs/screenshots/home-assistant.png) |

---

## Why Frame the Immich?

- **100% Local Samsung Art Mode Control** — Direct local WebSocket + D2D image upload for 2020–2026 Samsung The Frame TVs (including encrypted token pairing for 2024+ firmwares) with zero SmartThings cloud latency.
- **Zero-Interruption Watch Guard** — Probes each TV's live power and Art Mode state before every scheduled rotation. If someone is watching TV/HDMI or the TV is in standby, scheduled rotations skip silently.
- **Smart 4K Composition (`3840×2160`)**:
  - **Face-Aware Smart Crop:** Queries Immich's face bounding boxes (`GET /api/faces`) combined with visual saliency so crops preserve faces and headroom, automatically falling back to a gallery matte when wide group shots cannot safely crop to 16:9.
  - **Portrait Diptych Pairing:** Automatically pairs two portrait photos side-by-side inside a customizable gallery matte with a subtle recessed paper bevel.
  - **Non-Destructive Photo Edits:** Per-source monochrome/grayscale, film grain, contrast, brightness, warmth, and vignette adjustments applied cleanly to composed photo tiles without touching your gallery mattes or Immich originals.
  - **Color-Accurate Format Pipeline:** Converts embedded Display P3 / wide-gamut ICC profiles to sRGB, respects EXIF orientation, supports HEIC/HEIF originals, and uses Immich's tone-mapped `preview` JPEG for camera RAW files (`.DNG`, `.ARW`, `.CR3`, `.NEF`).
- **Live Curation Studio** — Mix and weight **Immich Albums**, **Favorites**, **CLIP Smart Search** prompts, **On This Day Memories**, **Recent Photos (Last XX Days)**, and **Random Library Filters** (people, ratings, dates, city/country, screenshot exclusion) in real time without restarting.
- **TV Photo Pull, Snapshots & One-Click Restore** — Automatically captures an initial baseline snapshot of your TV's active artwork, matte, brightness, color temperature, motion timer/sensitivity, slideshow status, and existing stored photos (caching thumbnails for local browsing), letting you restore your original TV setup in one click or via Home Assistant.
- **Home Assistant Core Integration** — Zero-YAML **MQTT Auto-Discovery** exposes every Frame TV as native entities (`Next Artwork`, `Wake & Next Artwork`, `Capture Snapshot`, `Restore Original`, `Auto Rotation` switch, `Art Mode` switch, `Curation Source` selector, state sensors, and a live `Current Preview` image)—alongside an optional Direct HA REST Bridge, copy-ready YAML generator, and an importable Automation Blueprint.
- **Multi-TV & Safe Rolling Cleanup** — Manage multiple Samsung Frame TVs with independent schedules, active hours, artwork queues, and matte styles. A local SQLite ledger tracks every `content_id` uploaded by Frame the Immich and automatically removes expired app uploads beyond your rolling buffer—never touching pre-existing photos on the TV.

---


## Architecture

```mermaid
flowchart LR
    subgraph Immich["Immich Server"]
        IAPI["REST API (/albums, /search/*, /memories, /faces, /assets)"]
    end

    subgraph FTI["Frame the Immich Container (:8080 / host :8095)"]
        UI["React + Tailwind Web UI"]
        API["FastAPI Backend & Webhooks"]
        CUR["Runtime Curation Engine"]
        COMP["4K Composer (Face Crop, Portrait Diptychs & Edits)"]
        SCHED["Per-TV Scheduler & Watch Guard"]
        HA["Home Assistant Core (MQTT Discovery & REST)"]
        DB[("SQLite Ledger, Snapshots & Tokens (/data)")]
    end

    subgraph LAN["Local Network"]
        TV1["Living Room Frame (wss:8002 + D2D)"]
        TV2["Bedroom Frame (wss:8002 + D2D)"]
        HASS["Home Assistant / MQTT Broker"]
    end

    UI <--> API
    API <--> DB
    SCHED --> CUR
    CUR --> IAPI
    CUR --> COMP
    SCHED --> TV1
    SCHED --> TV2
    HA <--> HASS
```

---

## Quick Start (Docker Compose)

1. **Create a read-only Immich API key** in Immich under **Account Settings → API Keys** with these recommended scopes:
   - Core: `asset.read`, `asset.download`, `asset.view`, `album.read`, `user.read`
   - Smart features: `face.read` (face-aware cropping), `person.read` (filter by people), `memory.read` ("On This Day" memories)

   > **Tip:** You can edit scopes on an existing Immich API key at any time. Clicking **Test Connection** in **Immich Setup** verifies every permission—if any optional scope is omitted, Frame the Immich continues working with a reduced feature set and shows which scope to add.

2. **Start Frame the Immich**:
   ```bash
   git clone https://github.com/Nornode/immich-samsung-the-frame.git
   cd immich-samsung-the-frame
   cp .env.example .env
   docker compose up -d --build
   ```

3. **Open the Web UI** at `http://<SERVER_HOST>:8095` (configurable via `HOST_PORT` in `.env`):
   - **Immich Setup:** Enter your Immich Server URL and API key, then click **Test Connection** to verify scopes.
   - **Frame TVs:** Click **Discover LAN TVs** (or enter your TV hostname/IP manually), save the TV, and click **Pair TV** while pressing **Allow** on your Samsung remote.
   - **Curation:** Add one or more Albums, CLIP Smart Searches, Memories, or Random Filters, tune mattes and photo edits, and click **Test & Preview 4K** to inspect your exact `3840×2160` render before pushing to the TV.
   - **Snapshots & Home Assistant:** Open **Snapshots** on any TV card to pull existing TV photos and Art Mode settings, or configure **Home Assistant** for MQTT Auto-Discovery.

For detailed pairing steps by TV model year, snapshot/restore behavior, Home Assistant setup, and troubleshooting, read the full **[Setup & Operations Guide](docs/SETUP.md)**.

---

## Home Assistant & Automation API

### Option A: Zero-YAML MQTT Auto-Discovery (Recommended)
Open the **Home Assistant** tab in the Web UI and connect your MQTT broker (e.g., Mosquitto). Each Frame TV is automatically discovered as a Home Assistant device with:
- **Buttons:** `Next Artwork`, `Wake & Next Artwork`, `Capture TV Snapshot`, `Restore Original TV Settings`
- **Switches:** `Auto Rotation` (pause/resume), `Art Mode` (on/off)
- **Select:** `Curation Source` (pin a specific Immich album/search or reset to `All Enabled (Weighted)`)
- **Sensors & Image:** `TV State`, `Current Artwork`, `Saved Snapshots`, and live `Current Preview` WebP image

Importable Automation Blueprint: [docs/home-assistant-blueprint.yaml](docs/home-assistant-blueprint.yaml).

### Option B: Direct REST Webhooks & Auto-Generated YAML
Visit **Home Assistant → Auto-Generated YAML** in the Web UI for copy-ready `rest_command:` and `sensor:` blocks, or call the REST endpoints directly:

```bash
# Push the next curated artwork (only if TV is in Art Mode)
curl -X POST http://localhost:8095/api/tvs/<TV_ID>/rotate

# Force-wake TV into Art Mode and display next artwork (e.g., arriving home)
curl -X POST http://localhost:8095/api/tvs/<TV_ID>/rotate \
  -H "Content-Type: application/json" \
  -d '{"force_wake": true}'

# Pull existing TV photos & Art Mode settings into a snapshot
curl -X POST http://localhost:8095/api/tvs/<TV_ID>/snapshots

# Restore the TV's original baseline artwork & Art Mode settings
curl -X POST http://localhost:8095/api/tvs/<TV_ID>/restore-baseline

# Pause or resume scheduled rotation
curl -X POST http://localhost:8095/api/tvs/<TV_ID>/pause
curl -X POST http://localhost:8095/api/tvs/<TV_ID>/resume
```

---

## Development & Testing

Run the frontend typecheck/build and the containerized backend test suite (`pytest` + `ruff`):

```bash
# Frontend typecheck & production bundle
cd frontend && npm install && npx tsc --noEmit && npm run build

# Backend tests & linter in Python 3.12 container
docker build --target test -t frame-the-immich:test .
docker run --rm frame-the-immich:test
```

For simulated local UI testing without a physical Samsung TV, start the container with `ALLOW_MOCK_TV=true`.

---

## Contributing

Contributions, bug reports, and feature ideas are welcome!

1. **Fork & Branch:** Fork the repository and create a feature branch from `main` (e.g., `git checkout -b feat/my-improvement`).
2. **Develop Locally:**
   - Use `ALLOW_MOCK_TV=true` when developing UI or scheduler flows without a physical Samsung Frame TV.
   - Keep changes focused and preserve existing docstrings/comments unless your change updates that behavior.
3. **Verify Before Opening a PR:**
   - **Frontend:** `cd frontend && npx tsc --noEmit && npm run build`
   - **Backend & Linter:** `docker build --target test -t frame-the-immich:test . && docker run --rm frame-the-immich:test` (runs `pytest` and `ruff`)
   - Add or update unit tests in `tests/` for new backend behavior.
4. **Open a Pull Request:** Describe what changed, how you tested it, and include screenshots for any UI updates (using stock or mock images rather than personal photos).

---

## Acknowledgments & Built With

Frame the Immich builds directly on the work of several open-source projects and communities:

- **[Immich](https://github.com/immich-app/immich)** — Self-hosted photo and video management platform whose REST API powers albums, CLIP semantic search, "On This Day" memories, face bounding boxes, and asset delivery.
- **[samsungframetv](https://pypi.org/project/samsungframetv/)** (and the broader **[samsung-tv-ws-api](https://github.com/xchwarze/samsung-tv-ws-api)** / **[NickWaterton/samsung-tv-ws-api](https://github.com/NickWaterton/samsung-tv-ws-api)** community) — Async WebSocket, D2D art upload, and encrypted pairing support for 2020–2026 Samsung The Frame TVs.
- **[Home Assistant](https://www.home-assistant.io/)** & **[aiomqtt](https://github.com/empicano/aiomqtt)** — Smart-home automation ecosystem and MQTT Auto-Discovery integration.
- **Core Stack:** [FastAPI](https://fastapi.tiangolo.com/), [SQLAlchemy](https://www.sqlalchemy.org/), [APScheduler](https://apscheduler.readthedocs.io/), [Pillow](https://python-pillow.org/) & [pillow-heif](https://github.com/bigcat88/pillow_heif), [React](https://react.dev/), [Vite](https://vite.dev/), [Tailwind CSS](https://tailwindcss.com/), and [Lucide](https://lucide.dev/).

---

## License

[MIT](LICENSE)
