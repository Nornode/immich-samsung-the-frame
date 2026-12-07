# Frame the Immich — Setup & Operations Guide

This guide covers everything required to connect **Immich**, pair **Samsung The Frame** TVs (2020–2026 models), configure **4K curation, portrait diptychs, photo edits, and gallery mattes**, and integrate with **Home Assistant**.

---

## 1. Create a Scoped Immich API Key

1. Open your Immich web dashboard and navigate to **User Avatar → Account Settings → API Keys**.
2. Click **New API Key**, name it `Frame the Immich`, and enable these read-only scopes:

| Scope | Why it is needed | If omitted |
| :--- | :--- | :--- |
| `asset.read` | Search, filter, and read photo metadata & EXIF orientation | Smart Search, Favorites, and Random Filter sources will not return photos |
| `asset.download` | Download full-resolution originals for 4K rendering | Falls back to lower-resolution previews (or fails if `asset.view` is also missing) |
| `asset.view` | Fetch tone-mapped previews for RAW photos and fallbacks | RAW files (`.DNG`, `.ARW`, `.CR3`, `.NEF`) cannot be rendered |
| `album.read` | List albums and pull curated album photos | Album curation sources will not be available |
| `face.read` | Read detected face bounding boxes so smart crop never clips faces | Smart crop falls back to edge saliency only |
| `person.read` | Filter photos by recognized people in Curation Studio | People filter list will be empty |
| `memory.read` | Power the **On This Day** Memories source | Memories source will return no photos |
| `user.read` | Verify account profile info during connection test | Connection test succeeds without displaying account profile details |

3. Copy the generated key and paste it into **Immich Setup** in the Web UI (or pass `IMMICH_URL` and `IMMICH_API_KEY` via `.env`).
4. Click **Test Connection** (or **Save Settings**). Frame the Immich checks every recommended scope and highlights any missing permissions—you can add scopes to your existing Immich API key at any time without re-pasting it.

---

## 2. Deploy with Docker Compose

Clone the repository and start the container:

```bash
cp .env.example .env
# Optionally edit .env to set TZ (e.g., TZ=UTC or TZ=America/New_York) for Active Hours
docker compose up -d --build
```

### Networking Notes (Bridge vs. Host Mode)

- **Default (`ports: ${HOST_PORT:-8095}:8080`):** Exposes the Web UI on `http://<SERVER_HOST>:8095` (change `HOST_PORT` in `.env` if desired) and works out of the box when your Docker host can reach the TV over TCP (`8001`/`8002` and ephemeral D2D transfer ports).
- **`network_mode: host` (Recommended on Linux for LAN Discovery):** SSDP multicast (`239.255.255.250:1900`) cannot cross Docker's default bridge NAT. If you want **Discover LAN TVs** to find TVs automatically on your subnet, or if you have a pre-2022 Frame TV whose D2D transfer opens inbound callbacks, uncomment `network_mode: host` in `docker-compose.yml` and remove `ports:`.
- **Cross-VLAN / Firewall Rules:** If your IoT VLAN is isolated from your server VLAN, allow TCP traffic from the Frame the Immich host to each Frame TV on ports `8001`, `8002`, and high ephemeral TCP ports (used by Samsung's D2D image transfer socket).

---

## 3. Pair Your Samsung The Frame TV

Modern Samsung Frame TVs (especially 2024–2026 firmwares) require an authorized WebSocket token issued via the remote-control channel (`wss://<TV_HOST>:8002`) before Art Mode uploads are accepted.

### Recommended TV Settings First
On your Samsung TV remote:
1. Open **Settings → General & Privacy → External Device Manager → Device Connection Manager**.
2. Set **Access Notification** to **First Time Only** (otherwise the TV may prompt repeatedly or reject background uploads).
3. Ensure **IP Remote** / **Power On with Mobile** is enabled under **Network → Expert Settings** if you want the optional wake feature to work.

### Pairing Flow in Frame the Immich
1. Keep the TV awake (watching TV or in Art Mode—not deep standby).
2. In the Web UI, open **Frame TVs → Add Frame TV** and enter the TV's static LAN IP or hostname (reserve a DHCP lease for your TV in your router).
3. Save the TV, then click **Pair TV → Start Pairing**.
4. Watch the TV screen and press **Allow** with your Samsung remote when `FrameTheImmich` requests permission.
5. Once accepted, Frame the Immich persists the token inside `/data/tokens/tv_<id>.token` and tests Art Mode availability.

---

## 4. Configure Curation Sources, Framing & Edits

Open **Curation** in the Web UI and select a TV:

- **Immich Album(s):** Pick one or more curated albums (e.g., `"Living Room Art"` or `"Travel Highlights"`).
- **CLIP Smart Search:** Enter natural language phrases powered by Immich's Smart Search (e.g., `"dramatic mountain landscape"`, `"golden hour beach"`, `"minimalist architecture"`), optionally narrowed by favorites, people, date range, or city.
- **On This Day Memories:** Surfaces photos from today's Immich Memories. If today has no memories, Frame the Immich automatically falls through to your other enabled sources.
- **Random Filter:** Shuffles across your library with optional favorites-only, minimum star rating, people, location, and screenshot exclusion.

### Weights & Anti-Repeat History
Each source has a **Weight (1–20)**. If Album A has weight `3` and Memories has weight `1`, Album A is roughly 3× more likely to be selected on each rotation. Frame the Immich tracks shown asset IDs per TV in SQLite so photos do not repeat until the entire source pool has cycled.

### Smart 4K Cropping, Portrait Diptychs, Mattes & Edits
- **Landscapes:** Normalized to sRGB `3840×2160` using Immich face bounding boxes + edge saliency. If faces span too tall or wide for a safe 16:9 crop, the image automatically renders inside a gallery matte instead of clipping heads.
- **Portraits:** When **Pair two portrait photos side-by-side (Diptych)** is enabled, two portraits (preferably from similar dates/events) are smart-cropped into matching left/right mat openings with a subtle recessed paper bevel.
- **Non-Destructive Photo Edits:** Each curation source supports optional monochrome/grayscale, film grain, contrast, brightness, warmth, and vignette adjustments applied only to the photo tiles.
- **Matte Modes:**
  - `Full-Bleed 16:9`: Edge-to-edge 4K landscapes; gallery matte used for diptychs and wide-face fallbacks.
  - `Gallery Matte`: Renders your chosen paper color (`#F4F1EA` Warm Gallery, `#FAFAFA` Polar, etc.) and border thickness directly into the 4K image for consistent visuals across all TV model years.
  - `Samsung Matte`: Sends full-bleed artwork with Samsung's native matte ID (`modern_warm`, etc.).

---

## 5. Safe Storage Cleanup & Watch Protection

- **Watch Guard:** Before every scheduled rotation, Frame the Immich queries the TV's power and Art Mode state. If someone is watching HDMI/TV apps (`watching_tv`) or the TV is asleep (`standby`), rotation is skipped cleanly.
- **Offline Queue:** If a TV is unreachable when you trigger **Queue Next Artwork**, Frame the Immich pre-renders the 4K artwork and delivers it automatically as soon as the TV comes back online.
- **Rolling Cleanup:** Every uploaded artwork gets an entry in the local `tv_upload_ledger` table. When active app uploads exceed **Rolling Buffer on TV** (default: `3`), only the oldest app-uploaded `content_id`s from that ledger are removed from the TV. Pre-existing photos or Samsung Art Store items already on your TV are never touched.

---

## 6. TV Snapshots, Photo Pulling & One-Click Restore

Frame the Immich automatically captures an **Initial TV Baseline** snapshot the first time a TV is paired or before its very first Immich upload, and lets you take additional named snapshots anytime under **Dashboard → Snapshots** or **Frame TVs → Snapshots**:

- **What gets pulled & saved:**
  - Active artwork metadata (`content_id`, `category_id`, `matte_id`, `portrait_matte_id`)
  - Art Mode settings (`brightness`, `color_temperature`, `brightness_sensor_setting`, `motion_timer`, `motion_sensitivity`)
  - Slideshow / Auto-Rotation status (`duration`, `type`, `category_id`)
  - Full list of existing artwork on the TV plus JPEG thumbnails cached locally under `/data/snapshots/<snapshot_id>/`
- **How Restore works:**
  - Samsung's Art Mode protocol exposes thumbnails (rather than raw 4K file exports) when reading images off the TV. Because Frame the Immich never deletes pre-existing TV photos, restoring a snapshot calls `select_image()` directly on your untouched full-resolution original artwork on the TV, re-applies matte/brightness/color temp/motion/slideshow settings, optionally pauses Immich rotation, and optionally cleans up Frame the Immich's own uploaded `content_id`s.
  - If an original `content_id` was externally deleted from the TV, Frame the Immich can optionally re-upload the cached thumbnail copy as a fallback.

---

## 7. Home Assistant Core Setup

1. Open the **Home Assistant** tab in the Web UI.
2. **MQTT Auto-Discovery (Recommended):** Toggle **Enable**, enter your MQTT broker host/credentials (default discovery prefix `homeassistant`), click **Test MQTT**, and click **Save & Connect**. Home Assistant discovers each TV device with `Next Artwork`, `Wake & Next Artwork`, `Capture TV Snapshot`, `Restore Original TV Settings`, `Auto Rotation` switch, `Art Mode` switch, `Curation Source` select, sensors, and a live `Current Preview` image entity.
3. **Direct HA REST Bridge (Optional):** Enter your Home Assistant URL and Long-Lived Access Token to push `sensor.frame_the_immich_<tv_slug>` states and fire `frame_the_immich_rotated` / `frame_the_immich_snapshot_captured` / `frame_the_immich_snapshot_restored` events directly.
4. **No MQTT? Use Generated YAML:** Copy the tailored `rest_command:` and `sensor:` snippet directly from the **Home Assistant** tab into your `configuration.yaml`, or import [home-assistant-blueprint.yaml](home-assistant-blueprint.yaml).

---

## 8. Troubleshooting

| Symptom | Likely Cause | Fix |
| :--- | :--- | :--- |
| **Pairing times out or TV rejects connection** | TV asleep or Access Notification disabled | Wake the TV, verify **Access Notification = First Time Only**, remove any stale `FrameTheImmich` entry in TV **Device List**, and re-pair. |
| **TV stays `Offline` / `Unreachable`** | Wrong IP/hostname, TV in deep standby, or firewall block | Assign a static DHCP reservation to the TV and ensure ports `8001`/`8002` are reachable from the container. |
| **Upload works on port 8002, then fails with timeout** | Ephemeral D2D upload port blocked by firewall or Docker bridge | Allow LAN traffic between Docker host and TV, or switch `docker-compose.yml` to `network_mode: host`. |
| **403 Forbidden from Immich** | Missing API key scope | Update the Immich API key with the scopes listed in Section 1. |
| **HEIC or RAW photos look dark/dull** | Outdated Immich preview or missing ICC conversion | Frame the Immich automatically converts Display P3 ICC profiles to sRGB and pulls Immich's tone-mapped `preview` for RAW files. Ensure Immich preview thumbnails have finished generating. |
