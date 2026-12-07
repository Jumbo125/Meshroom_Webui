import json
import os
import re
import shutil
import string
import subprocess
import uuid
from pathlib import Path

import uvicorn
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from rembg import new_session, remove

SCANS_DIR = Path(__file__).parent / "scans"
STATIC_DIR = Path(__file__).parent / "static"
CONFIG_PATH = Path(__file__).parent / "config.json"

ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".heic"}
MAX_FILE_SIZE = 25 * 1024 * 1024  # 25 MB per image
MAX_FILES_PER_UPLOAD = 300
UPLOAD_CHUNK_SIZE = 1024 * 1024  # 1 MB

# --- Meshroom / AliceVision CLI parameters exposed in the UI ---------------
# These node/parameter names and the --paramOverrides syntax (one token per
# "Node:param=value" override, repeated after a single --paramOverrides flag)
# are best-effort based on common AliceVision conventions. They are NOT
# verified against a real Meshroom installation. Run
# `meshroom_batch.exe --help` on your Meshroom PC and adjust the node names
# below (and the override syntax in run_meshroom()) if processing fails or
# a setting has no visible effect.
ALLOWED_QUALITY_PRESETS = {"low", "medium", "normal", "high", "ultra"}
ALLOWED_TEXTURE_SIDES = {"1024", "2048", "4096", "8192"}
ALLOWED_DEPTHMAP_DOWNSCALES = {"1", "2", "4", "8"}
ALLOWED_LANGUAGES = {"de", "en"}

FALLBACK_CONFIG = {
    "meshroom_path": r"C:\Software\Meshroom\meshroom_batch.exe",
    "port": 8000,
    "default_language": "de",
    "defaults": {
        "quality": "normal",
        "texture_side": "4096",
        "depthmap_downscale": "2",
    },
}

# Background removal runs on every upload before Meshroom sees the images.
# isnet-general-use is a class-agnostic saliency model (unlike AliceVision's
# own ImageSegmentation node, which only recognizes a fixed set of COCO
# classes), so it works on arbitrary scanned objects.
BACKGROUND_REMOVAL_MODEL = "isnet-general-use"

# Meshroom gives no overall percentage, but meshroom_batch's own log output
# names every step it is about to run, e.g.:
#   Nodes to execute:  ['CameraInit_1', 'FeatureExtraction_1', ...]
#   [3/18] ImageMatching
# Parsing these directly (instead of guessing a fixed node list) stays
# correct regardless of quality preset or Meshroom version.
_NODE_LIST_PATTERN = re.compile(r"Nodes to execute:\s*\[(.*)\]")
_STEP_LINE_PATTERN = re.compile(r"^\[(\d+)/(\d+)\]\s*(\S+)")


def parse_node_list(line: str) -> list[str] | None:
    match = _NODE_LIST_PATTERN.search(line)
    if not match:
        return None
    names = re.findall(r"'([^']+)'", match.group(1))
    return [re.sub(r"_\d+$", "", name) for name in names]


def parse_step_line(line: str) -> tuple[int, int, str] | None:
    match = _STEP_LINE_PATTERN.match(line)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), match.group(3)


# Known AliceVision failure messages, mapped to a short explanation a
# non-technical user can act on. Falls back to showing the raw AliceVision
# error line if nothing matches.
KNOWN_ERROR_HINTS = [
    (
        "has no valid views with estimated poses",
        "Die 3D-Rekonstruktion ist fehlgeschlagen: Aus den Fotos konnten keine "
        "verlässlichen Kamerapositionen berechnet werden. Meist liegt das an zu "
        "wenigen oder zu wenig überlappenden Fotos. Mehr Fotos mit mehr "
        "Überlappung zwischen den Aufnahmen machen und erneut versuchen.",
    ),
]

_ERROR_LINE_PATTERN = re.compile(r"\[error\]\s*(.+)")


def detect_error_message(line: str) -> str | None:
    match = _ERROR_LINE_PATTERN.search(line)
    if not match:
        return None
    raw_message = match.group(1).strip()
    for signature, hint in KNOWN_ERROR_HINTS:
        if signature in raw_message:
            return hint
    return raw_message


LOG_TAIL_BYTES = 20_000

# scan_id -> {"stage": ..., "current": int, "total": int, "step": str | None}
SCAN_PROGRESS: dict[str, dict] = {}

_rembg_session = None


def get_rembg_session():
    global _rembg_session
    if _rembg_session is None:
        _rembg_session = new_session(BACKGROUND_REMOVAL_MODEL)
    return _rembg_session


def remove_backgrounds(image_paths: list[Path], log, progress: dict) -> None:
    session = get_rembg_session()
    for image_path in image_paths:
        try:
            cutout = remove(
                image_path.read_bytes(), session=session, bgcolor=(0, 0, 0, 255)
            )
        except Exception as exc:
            log.write(f"Background removal failed for {image_path.name}: {exc}\n")
        else:
            png_path = image_path.with_suffix(".png")
            png_path.write_bytes(cutout)
            if png_path != image_path:
                image_path.unlink()
        finally:
            progress["current"] += 1
            log.flush()


class ConfigDefaultsPayload(BaseModel):
    quality: str
    texture_side: str
    depthmap_downscale: str


class ConfigPayload(BaseModel):
    meshroom_path: str
    port: int
    default_language: str
    defaults: ConfigDefaultsPayload


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(
            json.dumps(FALLBACK_CONFIG, indent=2), encoding="utf-8"
        )

    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

    port = config.get("port")
    if not isinstance(port, int) or not (1 <= port <= 65535):
        config["port"] = FALLBACK_CONFIG["port"]

    if config.get("default_language") not in ALLOWED_LANGUAGES:
        config["default_language"] = FALLBACK_CONFIG["default_language"]

    defaults = config.setdefault("defaults", {})
    if defaults.get("quality") not in ALLOWED_QUALITY_PRESETS:
        defaults["quality"] = FALLBACK_CONFIG["defaults"]["quality"]
    if defaults.get("texture_side") not in ALLOWED_TEXTURE_SIDES:
        defaults["texture_side"] = FALLBACK_CONFIG["defaults"]["texture_side"]
    if defaults.get("depthmap_downscale") not in ALLOWED_DEPTHMAP_DOWNSCALES:
        defaults["depthmap_downscale"] = FALLBACK_CONFIG["defaults"][
            "depthmap_downscale"
        ]

    return config


def save_config(new_config: dict) -> None:
    tmp_path = CONFIG_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(new_config, indent=2), encoding="utf-8")
    tmp_path.replace(CONFIG_PATH)
    CONFIG.clear()
    CONFIG.update(new_config)


CONFIG = load_config()

app = FastAPI(title="Meshroom Web Upload Backend")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


def resolve_scan_dir(scan_id: str) -> Path:
    try:
        uuid.UUID(scan_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid scan id.")

    scan_dir = (SCANS_DIR / scan_id).resolve()
    scans_root = SCANS_DIR.resolve()
    if not scan_dir.is_relative_to(scans_root):
        raise HTTPException(status_code=400, detail="Invalid scan id.")

    return scan_dir


def ensure_base_dirs() -> None:
    SCANS_DIR.mkdir(parents=True, exist_ok=True)


def find_textured_obj(output_dir: Path) -> Path | None:
    if not output_dir.exists():
        return None

    direct_match = output_dir / "texturedMesh.obj"
    if direct_match.exists():
        return direct_match

    matches = list(output_dir.rglob("texturedMesh.obj"))
    return matches[0] if matches else None


def run_meshroom(
    scan_id: str, quality: str, texture_side: str, depthmap_downscale: str
) -> None:
    scan_dir = SCANS_DIR / scan_id
    input_dir = scan_dir / "input"
    output_dir = scan_dir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    param_overrides = [
        f"FeatureExtraction:describerPreset={quality}",
        f"Texturing:textureSide={texture_side}",
        f"DepthMap:downscale={depthmap_downscale}",
    ]

    cmd = [
        CONFIG["meshroom_path"],
        "--input",
        str(input_dir),
        "--output",
        str(output_dir),
        "--paramOverrides",
        *param_overrides,
    ]

    image_paths = [
        p for p in sorted(input_dir.iterdir()) if p.suffix.lower() in ALLOWED_IMAGE_EXTENSIONS
    ]
    progress = SCAN_PROGRESS[scan_id] = {
        "stage": "removing_background",
        "current": 0,
        "total": len(image_paths),
        "step": None,
        "step_index": 0,
        "step_total": 0,
        "steps": [],
        "error_message": None,
    }

    log_file = scan_dir / "meshroom.log"
    with log_file.open("w", encoding="utf-8") as log:
        log.write("Removing backgrounds from input images...\n")
        log.flush()
        remove_backgrounds(image_paths, log, progress)

        progress["stage"] = "running_meshroom"
        log.write("\nStarting Meshroom...\n")
        log.flush()

        try:
            process = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
            )
            for line in process.stdout:
                log.write(line)
                log.flush()

                node_list = parse_node_list(line)
                if node_list:
                    progress["steps"] = node_list
                    progress["step_total"] = len(node_list)

                step = parse_step_line(line)
                if step:
                    step_index, step_total, step_name = step
                    progress["step"] = step_name
                    progress["step_index"] = step_index
                    progress["step_total"] = step_total

                error_message = detect_error_message(line)
                if error_message:
                    progress["error_message"] = error_message
            return_code = process.wait()
            if return_code != 0:
                log.write(f"\nMeshroom process failed with exit code {return_code}\n")
                progress["stage"] = "failed"
            else:
                progress["stage"] = "completed"
        except Exception as exc:
            log.write(f"\nMeshroom process failed: {exc}\n")
            progress["stage"] = "failed"
            progress["error_message"] = str(exc)


def list_drives() -> list[dict]:
    if os.name == "nt":
        drives = []
        for letter in string.ascii_uppercase:
            drive = f"{letter}:\\"
            if os.path.exists(drive):
                drives.append({"name": drive, "path": drive, "is_dir": True})
        return drives
    return [{"name": "/", "path": "/", "is_dir": True}]


def read_log_tail(scan_dir: Path) -> str:
    log_path = scan_dir / "meshroom.log"
    if not log_path.exists():
        return ""

    data = log_path.read_bytes()
    return data[-LOG_TAIL_BYTES:].decode("utf-8", errors="replace")


@app.on_event("startup")
def on_startup() -> None:
    ensure_base_dirs()


@app.post("/scans")
async def create_scan(
    background_tasks: BackgroundTasks,
    images: list[UploadFile] = File(...),
    quality: str = Form(CONFIG["defaults"]["quality"]),
    texture_side: str = Form(CONFIG["defaults"]["texture_side"]),
    depthmap_downscale: str = Form(CONFIG["defaults"]["depthmap_downscale"]),
) -> dict[str, str]:
    if not images:
        raise HTTPException(status_code=400, detail="No images uploaded.")

    if len(images) > MAX_FILES_PER_UPLOAD:
        raise HTTPException(
            status_code=400,
            detail=f"Too many images (max {MAX_FILES_PER_UPLOAD}).",
        )

    if quality not in ALLOWED_QUALITY_PRESETS:
        raise HTTPException(status_code=400, detail=f"Invalid quality preset: {quality}")

    if texture_side not in ALLOWED_TEXTURE_SIDES:
        raise HTTPException(
            status_code=400, detail=f"Invalid texture side: {texture_side}"
        )

    if depthmap_downscale not in ALLOWED_DEPTHMAP_DOWNSCALES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid depth map downscale: {depthmap_downscale}",
        )

    for image in images:
        ext = Path(image.filename or "").suffix.lower()
        if ext and ext not in ALLOWED_IMAGE_EXTENSIONS:
            raise HTTPException(
                status_code=400, detail=f"Unsupported file type: {ext}"
            )

    scan_id = str(uuid.uuid4())
    scan_dir = SCANS_DIR / scan_id
    input_dir = scan_dir / "input"
    output_dir = scan_dir / "output"
    input_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        for index, image in enumerate(images):
            ext = Path(image.filename or "").suffix.lower() or ".jpg"
            target = input_dir / f"image_{index:04d}{ext}"
            written = 0
            with target.open("wb") as buffer:
                while chunk := await image.read(UPLOAD_CHUNK_SIZE):
                    written += len(chunk)
                    if written > MAX_FILE_SIZE:
                        raise HTTPException(
                            status_code=413,
                            detail="Image exceeds maximum allowed size.",
                        )
                    buffer.write(chunk)
    except HTTPException:
        shutil.rmtree(scan_dir, ignore_errors=True)
        raise

    background_tasks.add_task(
        run_meshroom, scan_id, quality, texture_side, depthmap_downscale
    )
    return {"scan_id": scan_id}


@app.get("/config")
def get_config() -> dict:
    return {
        "default_language": CONFIG["default_language"],
        "defaults": CONFIG["defaults"],
    }


@app.get("/api/settings")
def get_settings() -> dict:
    return CONFIG


@app.post("/api/settings")
def update_settings(payload: ConfigPayload) -> dict:
    if not (1 <= payload.port <= 65535):
        raise HTTPException(status_code=400, detail="Invalid port.")
    if payload.default_language not in ALLOWED_LANGUAGES:
        raise HTTPException(status_code=400, detail="Invalid language.")
    if payload.defaults.quality not in ALLOWED_QUALITY_PRESETS:
        raise HTTPException(status_code=400, detail="Invalid quality preset.")
    if payload.defaults.texture_side not in ALLOWED_TEXTURE_SIDES:
        raise HTTPException(status_code=400, detail="Invalid texture side.")
    if payload.defaults.depthmap_downscale not in ALLOWED_DEPTHMAP_DOWNSCALES:
        raise HTTPException(
            status_code=400, detail="Invalid depth map downscale."
        )
    if not payload.meshroom_path.strip():
        raise HTTPException(status_code=400, detail="Meshroom path must not be empty.")

    new_config = {
        "meshroom_path": payload.meshroom_path.strip(),
        "port": payload.port,
        "default_language": payload.default_language,
        "defaults": {
            "quality": payload.defaults.quality,
            "texture_side": payload.defaults.texture_side,
            "depthmap_downscale": payload.defaults.depthmap_downscale,
        },
    }

    save_config(new_config)
    return CONFIG


@app.get("/api/browse")
def browse(path: str | None = None) -> dict:
    if not path:
        return {"path": "", "parent": None, "entries": list_drives()}

    target = Path(path)
    if target.is_file():
        target = target.parent

    if not target.exists() or not target.is_dir():
        raise HTTPException(
            status_code=400, detail="Path does not exist or is not a folder."
        )

    try:
        children = sorted(
            target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())
        )
    except PermissionError:
        raise HTTPException(status_code=403, detail="Permission denied.")

    entries = []
    for entry in children:
        try:
            is_dir = entry.is_dir()
        except OSError:
            continue
        entries.append({"name": entry.name, "path": str(entry), "is_dir": is_dir})

    parent = str(target.parent) if target.parent != target else None
    return {"path": str(target), "parent": parent, "entries": entries}


@app.get("/scans/{scan_id}/status")
def get_scan_status(scan_id: str) -> dict:
    output_dir = resolve_scan_dir(scan_id) / "output"
    obj_path = find_textured_obj(output_dir)
    ready = obj_path is not None
    progress = SCAN_PROGRESS.get(scan_id, {})
    return {
        "ready": ready,
        "status": "completed" if ready else progress.get("stage", "processing"),
        "background_removal": {
            "current": progress.get("current", 0),
            "total": progress.get("total", 0),
        },
        "meshroom_step": progress.get("step"),
        "meshroom_step_index": progress.get("step_index", 0),
        "meshroom_step_total": progress.get("step_total", 0),
        "meshroom_steps": progress.get("steps", []),
        "error_message": progress.get("error_message"),
    }


@app.get("/scans/{scan_id}/log")
def get_scan_log(scan_id: str) -> dict[str, str]:
    scan_dir = resolve_scan_dir(scan_id)
    return {"log": read_log_tail(scan_dir)}


@app.get("/scans/{scan_id}/model")
def download_scan_model(scan_id: str) -> FileResponse:
    output_dir = resolve_scan_dir(scan_id) / "output"
    obj_path = find_textured_obj(output_dir)
    if obj_path is None:
        raise HTTPException(status_code=404, detail="Model is not ready yet.")

    return FileResponse(
        path=obj_path,
        filename="texturedMesh.obj",
        media_type="model/obj",
    )


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=CONFIG["port"], reload=False)
