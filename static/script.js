const API_BASE = window.location.origin;

const dropzone = document.getElementById("dropzone");
const fileInput = document.getElementById("fileInput");
const fileList = document.getElementById("fileList");
const clearBtn = document.getElementById("clearBtn");
const startBtn = document.getElementById("startBtn");
const photoCounter = document.getElementById("photoCounter");
const spinner = document.getElementById("spinner");
const statusText = document.getElementById("statusText");
const qualitySelect = document.getElementById("qualitySelect");
const textureSelect = document.getElementById("textureSelect");
const depthSelect = document.getElementById("depthSelect");
const langToggle = document.getElementById("langToggle");
const settingsBtn = document.getElementById("settingsBtn");
const logPanel = document.getElementById("logPanel");
const logOutput = document.getElementById("logOutput");

const progressSection = document.getElementById("progressSection");
const bgProgressBlock = document.getElementById("bgProgressBlock");
const bgProgressBar = document.getElementById("bgProgressBar");
const bgProgressCount = document.getElementById("bgProgressCount");
const meshroomProgressBlock = document.getElementById("meshroomProgressBlock");
const meshroomProgressBar = document.getElementById("meshroomProgressBar");
const meshroomProgressCount = document.getElementById("meshroomProgressCount");
const meshroomSteps = document.getElementById("meshroomSteps");

const settingsModalEl = document.getElementById("settingsModal");
const settingsModal = new bootstrap.Modal(settingsModalEl);
const settingMeshroomPath = document.getElementById("settingMeshroomPath");
const settingPort = document.getElementById("settingPort");
const settingLanguage = document.getElementById("settingLanguage");
const settingQuality = document.getElementById("settingQuality");
const settingTextureSide = document.getElementById("settingTextureSide");
const settingDepthScale = document.getElementById("settingDepthScale");
const settingsError = document.getElementById("settingsError");
const settingsSaveBtn = document.getElementById("settingsSaveBtn");

const browseModalEl = document.getElementById("browseModal");
const browseModal = new bootstrap.Modal(browseModalEl);
const browseCurrentPath = document.getElementById("browseCurrentPath");
const browseUpBtn = document.getElementById("browseUpBtn");
const browseList = document.getElementById("browseList");
const browseFilter = document.getElementById("browseFilter");
const browseError = document.getElementById("browseError");

let browseTargetInput = null;
let browseParentPath = null;
let currentBrowseEntries = [];

let selectedFiles = [];
let pollingHandle = null;

let translations = {};
let currentLang = "de";

function t(key, vars = {}) {
  const value = key
    .split(".")
    .reduce((node, part) => node?.[part], translations[currentLang]);

  if (typeof value !== "string") {
    return key;
  }

  return Object.entries(vars).reduce(
    (text, [name, replacement]) =>
      text.replace(`{${name}}`, replacement),
    value
  );
}

function applyTranslations() {
  document.documentElement.lang = currentLang;
  document.title = t("pageTitle");

  document.querySelectorAll("[data-i18n]").forEach((el) => {
    el.textContent = t(el.dataset.i18n);
  });

  langToggle.textContent = t("langButton");
  settingsBtn.title = t("settings.tooltip");
  renderFileList();
}

async function loadTranslations() {
  const res = await fetch("./lang.json");
  translations = await res.json();
  applyTranslations();
}

async function init() {
  let defaultLanguage = "de";
  let defaults = { quality: "normal", texture_side: "4096", depthmap_downscale: "2" };

  try {
    const res = await fetch(`${API_BASE}/config`);
    if (res.ok) {
      const config = await res.json();
      defaultLanguage = config.default_language || defaultLanguage;
      defaults = { ...defaults, ...config.defaults };
    }
  } catch (error) {
    console.error(error);
  }

  currentLang = localStorage.getItem("lang") || defaultLanguage;
  qualitySelect.value = defaults.quality;
  textureSelect.value = defaults.texture_side;
  depthSelect.value = defaults.depthmap_downscale;

  await loadTranslations();
}

function toggleLanguage() {
  currentLang = currentLang === "de" ? "en" : "de";
  localStorage.setItem("lang", currentLang);
  applyTranslations();
}

function showStatus(key, vars = {}, isError = false) {
  statusText.textContent = t(key, vars);
  statusText.classList.toggle("text-danger", isError);
}

function setBusy(isBusy) {
  spinner.classList.toggle("d-none", !isBusy);
  startBtn.disabled = isBusy;
  clearBtn.disabled = isBusy;
}

function revokeThumbnails() {
  fileList.querySelectorAll("img").forEach((img) => {
    URL.revokeObjectURL(img.src);
  });
}

function renderFileList() {
  revokeThumbnails();
  fileList.innerHTML = "";

  selectedFiles.forEach((file, index) => {
    const thumb = document.createElement("div");
    thumb.className = "file-thumb";

    const img = document.createElement("img");
    img.src = URL.createObjectURL(file);
    img.alt = file.name;
    thumb.appendChild(img);

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "btn btn-sm btn-danger btn-remove";
    removeBtn.textContent = "×";
    removeBtn.setAttribute("aria-label", t("removeAria", { name: file.name }));
    removeBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      selectedFiles.splice(index, 1);
      renderFileList();
    });
    thumb.appendChild(removeBtn);

    fileList.appendChild(thumb);
  });

  photoCounter.textContent = t("photoCounter", { count: selectedFiles.length });
}

function addFiles(incomingFiles) {
  const images = Array.from(incomingFiles).filter((file) =>
    file.type.startsWith("image/")
  );
  selectedFiles = selectedFiles.concat(images);
  renderFileList();
  showStatus("status.filesAdded", { count: images.length });
}

function clearSelection() {
  selectedFiles = [];
  renderFileList();
  showStatus("status.selectionCleared");
}

dropzone.addEventListener("click", () => fileInput.click());

fileInput.addEventListener("change", (event) => {
  addFiles(event.target.files);
  fileInput.value = "";
});

["dragenter", "dragover"].forEach((eventName) => {
  dropzone.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropzone.classList.add("dragover");
  });
});

["dragleave", "dragend", "drop"].forEach((eventName) => {
  dropzone.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropzone.classList.remove("dragover");
  });
});

dropzone.addEventListener("drop", (event) => {
  if (event.dataTransfer?.files?.length) {
    addFiles(event.dataTransfer.files);
  }
});

async function uploadAndProcess() {
  if (!selectedFiles.length) {
    showStatus("status.selectFirst", {}, true);
    return;
  }

  const formData = new FormData();
  selectedFiles.forEach((file) => {
    formData.append("images", file, file.name);
  });
  formData.append("quality", qualitySelect.value);
  formData.append("texture_side", textureSelect.value);
  formData.append("depthmap_downscale", depthSelect.value);

  logPanel.classList.remove("d-none");
  logOutput.textContent = "";
  setBusy(true);
  showStatus("status.uploading");

  try {
    const uploadResponse = await fetch(`${API_BASE}/scans`, {
      method: "POST",
      body: formData,
    });

    if (!uploadResponse.ok) {
      throw new Error(`Upload failed (${uploadResponse.status})`);
    }

    const uploadData = await uploadResponse.json();
    const scanId = uploadData.scan_id;
    showStatus("status.processing");
    beginPolling(scanId);
  } catch (error) {
    console.error(error);
    setBusy(false);
    showStatus("status.uploadError", {}, true);
  }
}

async function updateLog(scanId) {
  try {
    const res = await fetch(`${API_BASE}/scans/${scanId}/log`);
    if (!res.ok) {
      return;
    }
    const data = await res.json();
    logOutput.textContent = data.log || "";
    logOutput.scrollTop = logOutput.scrollHeight;
  } catch (error) {
    console.error(error);
  }
}

function hideProgress() {
  progressSection.classList.add("d-none");
  bgProgressBlock.classList.add("d-none");
  meshroomProgressBlock.classList.add("d-none");
  meshroomProgressBar.style.width = "0%";
  meshroomProgressCount.textContent = "0 / 0";
  meshroomProgressBar.classList.remove("bg-danger");
  meshroomProgressBar.classList.add("bg-success", "progress-bar-animated");
  meshroomSteps.innerHTML = "";
}

function renderMeshroomSteps(steps, currentStep, failed) {
  const currentIndex = steps.indexOf(currentStep);
  meshroomSteps.innerHTML = "";
  steps.forEach((step, index) => {
    const li = document.createElement("li");
    li.className = "list-group-item py-1 px-2";
    li.textContent = step;
    if (currentIndex === -1) {
      li.classList.add("text-body-secondary");
    } else if (index < currentIndex) {
      li.classList.add("list-group-item-success");
    } else if (index === currentIndex) {
      li.classList.add(
        failed ? "list-group-item-danger" : "list-group-item-primary",
        "fw-semibold"
      );
    } else {
      li.classList.add("text-body-secondary");
    }
    meshroomSteps.appendChild(li);
  });
}

function updateProgressUI(data) {
  progressSection.classList.remove("d-none");

  const failed = data.status === "failed";
  const meshroomActive =
    data.status === "running_meshroom" ||
    (failed && (data.meshroom_step_total || 0) > 0);

  if (meshroomActive) {
    bgProgressBlock.classList.add("d-none");
    meshroomProgressBlock.classList.remove("d-none");
    const stepIndex = data.meshroom_step_index || 0;
    const stepTotal = data.meshroom_step_total || 0;
    meshroomProgressCount.textContent = `${stepIndex} / ${stepTotal}`;
    meshroomProgressBar.style.width = `${stepTotal ? (stepIndex / stepTotal) * 100 : 0}%`;
    meshroomProgressBar.classList.toggle("bg-danger", failed);
    meshroomProgressBar.classList.toggle("bg-success", !failed);
    meshroomProgressBar.classList.toggle("progress-bar-animated", !failed);
    renderMeshroomSteps(data.meshroom_steps || [], data.meshroom_step, failed);
  } else if (data.status === "removing_background" || failed) {
    meshroomProgressBlock.classList.add("d-none");
    bgProgressBlock.classList.remove("d-none");
    const { current = 0, total = 0 } = data.background_removal || {};
    bgProgressBar.max = Math.max(total, 1);
    bgProgressBar.value = current;
    bgProgressCount.textContent = `${current} / ${total}`;
  } else {
    bgProgressBlock.classList.add("d-none");
    meshroomProgressBlock.classList.add("d-none");
  }
}

async function pollScanStatus(scanId) {
  try {
    const res = await fetch(`${API_BASE}/scans/${scanId}/status`);
    if (!res.ok) {
      throw new Error(`Status request failed (${res.status})`);
    }

    const data = await res.json();
    await updateLog(scanId);

    if (data.ready) {
      clearInterval(pollingHandle);
      pollingHandle = null;
      setBusy(false);
      hideProgress();
      showStatus("status.ready");
      window.location.href = `${API_BASE}/scans/${scanId}/model`;
      return;
    }

    if (data.status === "failed") {
      clearInterval(pollingHandle);
      pollingHandle = null;
      setBusy(false);
      updateProgressUI(data);
      showStatus(
        "status.failed",
        { message: data.error_message || t("status.failedGeneric") },
        true
      );
      return;
    }

    updateProgressUI(data);
    showStatus("status.polling");
  } catch (error) {
    console.error(error);
    if (pollingHandle) {
      clearInterval(pollingHandle);
      pollingHandle = null;
    }
    setBusy(false);
    showStatus("status.pollingError", {}, true);
  }
}

function beginPolling(scanId) {
  if (pollingHandle) {
    clearInterval(pollingHandle);
  }
  hideProgress();
  pollScanStatus(scanId);
  pollingHandle = setInterval(() => {
    pollScanStatus(scanId);
  }, 5000);
}

async function openSettings() {
  settingsError.classList.add("d-none");
  try {
    const res = await fetch(`${API_BASE}/api/settings`);
    if (!res.ok) {
      throw new Error(`Settings request failed (${res.status})`);
    }
    const settings = await res.json();
    settingMeshroomPath.value = settings.meshroom_path || "";
    settingPort.value = settings.port || 8000;
    settingLanguage.value = settings.default_language || "de";
    settingQuality.value = settings.defaults?.quality || "normal";
    settingTextureSide.value = settings.defaults?.texture_side || "4096";
    settingDepthScale.value = settings.defaults?.depthmap_downscale || "2";
  } catch (error) {
    console.error(error);
    settingsError.textContent = t("settings.loadError");
    settingsError.classList.remove("d-none");
  }
}

async function saveSettings() {
  settingsError.classList.add("d-none");

  const payload = {
    meshroom_path: settingMeshroomPath.value.trim(),
    port: parseInt(settingPort.value, 10),
    default_language: settingLanguage.value,
    defaults: {
      quality: settingQuality.value,
      texture_side: settingTextureSide.value,
      depthmap_downscale: settingDepthScale.value,
    },
  };

  try {
    const res = await fetch(`${API_BASE}/api/settings`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    if (!res.ok) {
      const errorBody = await res.json().catch(() => ({}));
      throw new Error(errorBody.detail || `Save failed (${res.status})`);
    }

    settingsModal.hide();
    currentLang = settingLanguage.value;
    localStorage.setItem("lang", currentLang);
    qualitySelect.value = settingQuality.value;
    textureSelect.value = settingTextureSide.value;
    depthSelect.value = settingDepthScale.value;
    applyTranslations();
    showStatus("settings.saveSuccess");
  } catch (error) {
    console.error(error);
    settingsError.textContent = `${t("settings.saveError")} ${error.message || ""}`.trim();
    settingsError.classList.remove("d-none");
  }
}

function globToRegExp(glob) {
  const escaped = glob.replace(/[.+^${}()|[\]\\]/g, "\\$&");
  const pattern = escaped.replace(/\*/g, ".*").replace(/\?/g, ".");
  return new RegExp(`^${pattern}$`, "i");
}

function matchesFilter(name, filterValue) {
  const trimmed = filterValue.trim();
  if (!trimmed) {
    return true;
  }
  return globToRegExp(trimmed).test(name);
}

function renderFilteredList() {
  browseList.innerHTML = "";
  currentBrowseEntries
    .filter((entry) => entry.is_dir || matchesFilter(entry.name, browseFilter.value))
    .forEach((entry) => {
      const item = document.createElement("button");
      item.type = "button";
      item.className = "list-group-item list-group-item-action";
      item.textContent = `${entry.is_dir ? "📁" : "📄"} ${entry.name}`;
      item.addEventListener("click", () => {
        if (entry.is_dir) {
          browseTo(entry.path);
        } else {
          selectBrowsePath(entry.path);
        }
      });
      browseList.appendChild(item);
    });
}

function renderBrowseEntries(data) {
  browseError.classList.add("d-none");
  browseCurrentPath.textContent = data.path || t("settings.browseDrives");
  browseParentPath = data.parent;
  browseUpBtn.disabled = !data.path;
  currentBrowseEntries = data.entries;

  renderFilteredList();
}

async function browseTo(path) {
  try {
    const url = path
      ? `${API_BASE}/api/browse?path=${encodeURIComponent(path)}`
      : `${API_BASE}/api/browse`;
    const res = await fetch(url);
    if (!res.ok) {
      const errorBody = await res.json().catch(() => ({}));
      throw new Error(errorBody.detail || `Browse failed (${res.status})`);
    }
    const data = await res.json();
    renderBrowseEntries(data);
  } catch (error) {
    console.error(error);
    browseError.textContent = error.message || t("settings.browseError");
    browseError.classList.remove("d-none");
  }
}

function selectBrowsePath(path) {
  if (browseTargetInput) {
    browseTargetInput.value = path;
  }
  browseModal.hide();
}

document.querySelectorAll(".browse-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    browseTargetInput = document.getElementById(btn.dataset.browseTarget);
    browseFilter.value = "";
    browseModal.show();
    browseTo(browseTargetInput.value.trim());
  });
});

browseUpBtn.addEventListener("click", () => {
  browseTo(browseParentPath);
});

browseFilter.addEventListener("input", renderFilteredList);

settingsModalEl.addEventListener("show.bs.modal", openSettings);
settingsSaveBtn.addEventListener("click", saveSettings);

clearBtn.addEventListener("click", clearSelection);
startBtn.addEventListener("click", uploadAndProcess);
langToggle.addEventListener("click", toggleLanguage);

init();
