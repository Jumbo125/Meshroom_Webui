# 3D Scan Web Upload (Headless Meshroom over the network)

This project is a web UI for driving a **headless Meshroom installation** over the local network. You take photos with any camera (phone, DSLR, etc.), drop the files into the browser, and a FastAPI backend on the Meshroom machine runs the photogrammetry pipeline for you.

Meshroom itself must be installed on the processing PC
(https://alicevision.org/#meshroom - download and extract).

- Any device on the network opens the web page and uploads a set of photos.
- The Meshroom PC runs a FastAPI backend that saves the photos and calls the Meshroom CLI to generate a 3D model.

## Project Structure

- `main.py` - FastAPI backend (serves the web UI, upload, processing trigger, status, download, log, settings)
- `config.json` - Meshroom path, web server port, default language, default quality/texture/depth settings. Not tracked in git (machine-specific) - auto-created with defaults on first start
- `static/index.html` - Drag-and-drop upload UI (Bootstrap, served by the backend) plus the settings and file-browser modals
- `static/script.js` - File selection, upload, polling, download logic, log display, language switching, and the settings/file-browser modals
- `static/lang.json` - UI translations (`de` / `en`)
- `static/vendor/bootstrap/` - Bootstrap 5 (CSS + JS bundle, needed for the modals), bundled locally (no CDN dependency)
- `requirements.txt` - Python dependencies
- `meshroom-webapi.service` - systemd unit template (Linux)
- `install.sh` - Installs the backend as a systemd service (Linux)
- `update.sh` - Updates dependencies in the existing venv and restarts the service (Linux)
- `scans/` - Auto-created runtime folder for scan jobs (not web-accessible)

## How It Works

1. User opens the web UI directly from the Meshroom PC's backend (see "Where to open the UI" below).
2. User drags photos onto the dropzone (or clicks it to pick files) and picks quality, texture resolution, and depth map downscale.
3. User clicks **Start 3D Process**:
   - Frontend uploads all photos (+ settings) to `POST /scans`.
   - Backend creates a unique `scan_id`.
   - Photos are saved in `./scans/{scan_id}/input/`.
   - Backend starts a background task that:
     - Removes the background from every uploaded image (see "Automatic Background Removal" below).
     - Runs `meshroom_batch.exe --input .../input --output .../output --paramOverrides FeatureExtraction:describerPreset=<quality> Texturing:textureSide=<texture_side> DepthMap:downscale=<depthmap_downscale>`
4. Frontend polls `GET /scans/{scan_id}/status` every 5 seconds, and also fetches `GET /scans/{scan_id}/log` to show the raw Meshroom output in a live-updating panel.
5. When backend detects `texturedMesh.obj`, frontend triggers `GET /scans/{scan_id}/model`.

Meshroom runs purely as a CLI subprocess - there is no structured progress percentage from Meshroom itself. See "Progress Display" below for how the UI still shows step-by-step progress.

> The exact `--paramOverrides` node/parameter naming and the multi-value syntax can vary between Meshroom versions. Verify with `meshroom_batch.exe --help` on your installation if a setting doesn't seem to take effect.

## Automatic Background Removal

Before Meshroom runs, the backend removes the background from every uploaded image using [rembg](https://github.com/danielgatis/rembg) (`isnet-general-use` model) and replaces it with solid black. This runs automatically for every scan, no setting required.

This replaces an earlier approach that tried to use AliceVision's own `ImageSegmentation` node (via `--paramOverrides`), which doesn't work with the default `meshroom_batch` pipeline (that node isn't part of it, so the override aborted every run) and would have needed a custom Meshroom pipeline graph to fix. `isnet-general-use` is also class-agnostic (works on arbitrary objects), unlike `ImageSegmentation`'s fixed set of COCO classes.

The model is downloaded automatically by `rembg` on first use (cached locally afterwards). A failure on a single image (e.g. an unsupported format) is logged to `meshroom.log` and skipped - it does not abort the scan.

## Progress Display

`meshroom_batch` doesn't report a single overall percentage, but its log output does name every step as it runs it, e.g.:

```
Nodes to execute:  ['CameraInit_1', 'FeatureExtraction_1', 'ImageMatching_1', ...]
[9/18] SfMTransform
```

The backend parses these two line formats directly from the live `meshroom_batch` output (see `parse_node_list`/`parse_step_line` in `main.py`), so the step list and the `i/N` counter are exact - not a guess - and automatically match whatever quality preset or Meshroom version produced that output. `GET /scans/{scan_id}/status` exposes this as `meshroom_step`, `meshroom_step_index`, `meshroom_step_total`, and `meshroom_steps`.

The UI shows progress in two stages:

1. **Removing background** - a determinate `<progress>` bar with an `x / y images` counter, backed by an exact count the backend controls itself.
2. **Running Meshroom** - a determinate progress bar (`step_index / step_total`) plus a step list (e.g. `CameraInit → FeatureExtraction → ... → Texturing`) with the current step highlighted and completed ones marked.
3. If `meshroom_batch` exits with a non-zero code, the status becomes `failed` and the UI shows an error instead of polling forever.

## Settings Dialog (⚙ in the UI)

Clicking the gear icon opens a settings dialog that reads and writes `config.json` through the backend - no manual file editing or server restart needed for most fields:

- **Meshroom path** - path to `meshroom_batch.exe` / `meshroom_batch`, with a "Browse..." button that lists the Meshroom PC's drives/folders (via `GET /api/browse`) so you can navigate to and pick the executable instead of typing the full path.
- **Server port** - stored in `config.json`, but only takes effect after restarting the backend.
- **Default language** and **default quality/texture/depth** - same as before, just editable from the UI now in addition to `config.json`.

Saving calls `POST /api/settings`, which validates the values, rewrites `config.json`, and updates the running backend's in-memory config immediately (except the port).

> The file browser lists the full filesystem of the Meshroom PC with no authentication, same as the rest of this app (upload/download/log also have none) - keep this backend on a trusted local network only.

## Backend Endpoints

- `GET /` - the web UI (served from `static/`)
- `GET /config` - default language and default quality/texture/depth settings (for the frontend)
- `POST /scans`
  - Form fields: `images` (multiple image files), `quality` (`low`/`medium`/`normal`/`high`/`ultra`), `texture_side` (`1024`/`2048`/`4096`/`8192`), `depthmap_downscale` (`1`/`2`/`4`/`8`) - all optional, defaulting to `config.json`
  - Returns: `{ "scan_id": "..." }`

- `GET /scans/{scan_id}/status`
  - Returns whether the OBJ is ready, plus progress details (see "Progress Display" above)
  - `status` is one of `removing_background`, `running_meshroom`, `completed`, `failed`
  - Example while running: `{ "ready": false, "status": "running_meshroom", "background_removal": { "current": 12, "total": 12 }, "meshroom_step": "DepthMap", "meshroom_step_index": 13, "meshroom_step_total": 18, "meshroom_steps": ["CameraInit", "FeatureExtraction", "...", "Texturing"] }`
  - Example when done: `{ "ready": true, "status": "completed", "background_removal": { "current": 12, "total": 12 }, "meshroom_step": "Texturing", "meshroom_step_index": 17, "meshroom_step_total": 18, "meshroom_steps": [...] }`

- `GET /scans/{scan_id}/log`
  - Returns the tail of `meshroom.log` for that scan: `{ "log": "..." }`

- `GET /scans/{scan_id}/model`
  - Downloads generated `texturedMesh.obj`

- `GET /api/settings`
  - Returns the full current `config.json` content (used by the settings dialog)

- `POST /api/settings`
  - Body: full config object (`meshroom_path`, `port`, `default_language`, `defaults`)
  - Validates, writes `config.json`, and updates the running backend's config in memory
  - Returns the saved config, or `400` with a `detail` message if validation fails

- `GET /api/browse?path=<path>`
  - Lists folders/files under `path` (or drives/`/` if `path` is omitted) for the settings dialog's "Browse..." buttons
  - Returns `{ "path": "...", "parent": "..." | null, "entries": [{ "name": "...", "path": "...", "is_dir": true|false }] }`

## Setup

## 1) Install Python packages

```bash
python -m pip install -r requirements.txt
```

On Linux, `install.sh` does this (in a virtual environment) plus sets up a systemd service - see "Running as a Linux service" below.

## 2) Configure `config.json`

`config.json` is **not** tracked in git (machine-specific settings like `meshroom_path` and `port` would otherwise conflict on every `git pull`). The backend creates it automatically on first start with these defaults if it doesn't exist yet - open it afterwards and set:

```json
{
  "meshroom_path": "C:\\Software\\Meshroom\\meshroom_batch.exe",
  "port": 8000,
  "default_language": "de",
  "defaults": {
    "quality": "normal",
    "texture_side": "4096",
    "depthmap_downscale": "2"
  }
}
```

- `meshroom_path` - path to `meshroom_batch.exe` (Windows) or `meshroom_batch` (Linux, no extension)
- `port` - web server port
- `default_language` - `de` or `en` (users can still switch in the UI; their choice is remembered)
- `defaults` - preselected values for the quality/texture/depth dropdowns

No code changes needed for any of this - all of it can also be edited from the ⚙ settings dialog in the web UI once the backend is running.

## 3) Start backend on the Meshroom PC

```bash
python main.py
```

Server runs on:

- `http://0.0.0.0:<port>` (all interfaces, port from `config.json`)

## 4) Where to open the UI

The backend now serves the web UI itself - there is no separate frontend to configure or host. From **any device on the same network** as the Meshroom PC, open:

```
http://<meshroom-pc-ip>:<port>/
```

Example: `http://192.168.1.10:8000/` (find the Meshroom PC's IP with `ipconfig` / `ip addr`). No manual IP configuration in the frontend code is needed anymore - the page talks back to whichever host served it.

## Running as a Linux service

If the Meshroom PC runs headless and unattended, `install.sh` sets the backend up as a `systemd` service (auto-start on boot, auto-restart on crash):

```bash
sudo ./install.sh
```

This creates a Python virtual environment in `venv/`, installs dependencies, and installs/enables `meshroom-webapi.service` (generated from the `meshroom-webapi.service` template using the current directory and user). It also opens the configured port in `ufw` if `ufw` is active.

Useful commands afterwards:

```bash
systemctl status meshroom-webapi.service
journalctl -u meshroom-webapi.service -f
sudo systemctl restart meshroom-webapi.service
```

`install.sh` does **not** install Meshroom itself - download the Linux build from https://alicevision.org/#meshroom separately and point `meshroom_path` in `config.json` at it, then restart the service.

## Runtime Folders

Each scan creates a unique job folder:

- Input photos: `scans/{scan_id}/input/`
- Output files: `scans/{scan_id}/output/`
- Meshroom log: `scans/{scan_id}/meshroom.log`

## Error Handling Included

- **Server Unreachable** during upload or status polling
- Empty upload validation on backend
- Unsupported file type / too many files / file too large validation on backend
- Missing OBJ returns 404 on download endpoint

## Notes

- Keep the uploading device and the Meshroom PC on the same local network.
- Meshroom processing can take several minutes depending on photo count and hardware.
- For better 3D reconstruction:
  - use many overlapping photos
  - maintain consistent lighting
  - avoid motion blur

## License

Licensed under the GNU Affero General Public License v3.0 (AGPLv3). See [LICENSE](LICENSE) for the full text.
