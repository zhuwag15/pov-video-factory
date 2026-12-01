"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

const STATUS_VI = {
  draft: "Nháp", queued: "Đang xếp hàng", running: "Đang tạo", done: "Xong", error: "Lỗi",
  pending: "Chờ", processing: "Đang tạo",
};
const PRESETS = {
  openai: { provider: "openai", base_url: "https://api.openai.com/v1", model: "gpt-4o-mini" },
  gemini: { provider: "openai", base_url: "https://generativelanguage.googleapis.com/v1beta/openai", model: "gemini-2.5-flash" },
  openrouter: { provider: "openai", base_url: "https://openrouter.ai/api/v1", model: "google/gemini-2.5-flash" },
  anthropic: { provider: "anthropic", base_url: "https://api.anthropic.com", model: "claude-haiku-5-5" },
};

let job = null;
let pollTimer = null;
let pickedFile = null;
let categories = [];

// ------------------------------------------------------------- helpers
async function api(path, opts = {}) {
  const o = { ...opts };
  if (o.json !== undefined) {
    o.body = JSON.stringify(o.json);
    o.headers = { "Content-Type": "application/json", ...(o.headers || {}) };
    delete o.json;
  }
  const r = await fetch(path, o);
  let data = null;
  try { data = await r.json(); } catch (_) { /* rong */ }
  if (!r.ok) throw new Error((data && data.detail) || ("HTTP " + r.status));
  return data;
}
function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = err ? "err" : "";
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), err ? 6000 : 2500);
}
function fileUrl(id, name, bust) { return `/api/jobs/${id}/files/${encodeURIComponent(name)}${bust ? "?t=" + bust : ""}`; }
function chip(el, status) { el.textContent = STATUS_VI[status] || status || ""; el.className = "chip " + (status || ""); }
const busy = (btn, on) => { btn.disabled = on; };

// ------------------------------------------------------------- router
function route() {
  const h = location.hash || "#/";
  let tab = "create";
  if (h.startsWith("#/history")) tab = "history";
  else if (h.startsWith("#/settings")) tab = "settings";
  $$("nav a").forEach(a => a.classList.toggle("active", a.dataset.tab === tab));
  $$(".view").forEach(v => (v.hidden = v.id !== "view-" + tab));
  stopPoll();
  if (tab === "history") return loadHistory();
  if (tab === "settings") return loadSettings();
  const m = h.match(/^#\/job\/([0-9a-f]+)/);
  if (m) openJob(m[1]);
  else resetCreate();
}
window.addEventListener("hashchange", route);

// ------------------------------------------------------------- upload
function resetCreate() {
  job = null;
  pickedFile = null;
  $("#job-area").hidden = true;
  $("#upload-card").hidden = false;
  $("#drop-preview").hidden = true;
  $("#file").value = "";
  $("#hint").value = "";
  $("#btn-analyze").disabled = true;
  $("#upload-status").textContent = "";
}
function pick(f) {
  if (!f || !f.type.startsWith("image/")) return toast("Hãy chọn file ảnh", true);
  pickedFile = f;
  const img = $("#drop-preview");
  img.src = URL.createObjectURL(f);
  img.hidden = false;
  $("#btn-analyze").disabled = false;
}
$("#file").addEventListener("change", e => pick(e.target.files[0]));
const drop = $("#drop");
["dragenter", "dragover"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", e => pick(e.dataTransfer.files[0]));
document.addEventListener("paste", e => {
  const f = [...(e.clipboardData?.files || [])].find(x => x.type.startsWith("image/"));
  if (f && !$("#view-create").hidden && !job) pick(f);
});

$("#btn-analyze").addEventListener("click", async () => {
  if (!pickedFile) return;
  const btn = $("#btn-analyze");
  busy(btn, true);
  $("#upload-status").textContent = "Đang tải ảnh và nhận diện…";
  const fd = new FormData();
  fd.append("image", pickedFile);
  fd.append("hint", $("#hint").value);
  try {
    const j = await api("/api/jobs", { method: "POST", body: fd });
    location.hash = "#/job/" + j.id;
    if (j.error) toast(j.error, true);
  } catch (e) {
    toast(e.message, true);
    $("#upload-status").textContent = "";
  } finally {
    busy(btn, false);
  }
});

// ------------------------------------------------------------- job view
async function openJob(id) {
  try {
    job = await api("/api/jobs/" + id);
  } catch (e) {
    toast(e.message, true);
    location.hash = "#/";
    return;
  }
  $("#upload-card").hidden = true;
  $("#job-area").hidden = false;
  fillProduct();
  renderJob();
  if (["queued", "running"].includes(job.status)) startPoll();
}

function fillProduct() {
  const p = job.product || {};
  $("#ref-img").src = fileUrl(job.id, "product_ref.jpg");
  $("#p-category").innerHTML = categories.map(c =>
    `<option value="${c.key}">${c.key} — ${c.label}</option>`).join("");
  $("#p-name").value = p.name || "";
  $("#p-shop").value = p.shop || "";
  $("#p-category").value = p.category || "khac";
  $("#p-details").value = p.details || "";
  $("#p-outfit").value = p.outfit || "";
  $("#p-nails").value = p.nails || "";
  $("#p-animal").value = p.animal || "";
  $("#j-clips").value = job.clip_count;
  $("#j-secs").value = job.clip_seconds;
  updateTotal();
  const a = job.analysis;
  $("#conf").textContent = a && a.confidence != null ? `AI chắc ${Math.round(a.confidence * 100)}%` : "";
}
function updateTotal() {
  const n = +$("#j-clips").value || 0, s = +$("#j-secs").value || 0;
  $("#total-len").textContent = `≈ ${n * s} giây`;
}
$("#j-clips").addEventListener("input", updateTotal);
$("#j-secs").addEventListener("input", updateTotal);

function readProduct() {
  return {
    name: $("#p-name").value, shop: $("#p-shop").value, category: $("#p-category").value,
    details: $("#p-details").value, outfit: $("#p-outfit").value, nails: $("#p-nails").value,
    animal: $("#p-animal").value,
  };
}

function renderJob() {
  const active = ["queued", "running"].includes(job.status);
  chip($("#job-status"), job.status);
  $("#job-step").textContent = job.step || "";
  const err = $("#job-error");
  err.hidden = !job.error;
  err.textContent = job.error || "";

  const clips = job.clips || [];
  const done = clips.filter(c => c.status === "done").length;
  const pct = job.status === "done" ? 100 : clips.length ? Math.round((done / (clips.length + 0.5)) * 100) : 0;
  $("#bar").style.width = pct + "%";

  const fb = $("#final-box");
  fb.hidden = !job.final;
  if (job.final) {
    const v = $("#final-video");
    const src = fileUrl(job.id, job.final, Math.round(job.updated_at));
    if (v.dataset.src !== src) { v.src = src; v.dataset.src = src; }
    $("#final-dl").href = fileUrl(job.id, job.final) + "?download=1";
    $("#final-len").textContent = job.final_duration ? `${job.final_duration} giây` : "";
  }

  const startBtn = $("#btn-start");
  startBtn.disabled = active || !clips.length;
  startBtn.textContent = active ? "Đang tạo…" :
    job.status === "done" ? "Tạo lại các clip chưa xong" :
    clips.some(c => c.status === "done" || c.task_id) ? "Chạy tiếp" : "Bắt đầu tạo video";
  ["#btn-regen", "#btn-seed", "#btn-reanalyze", "#btn-save-prompts", "#btn-delete"].forEach(s => ($(s).disabled = active));

  // giu nguyen noi dung dang go neu chi cap nhat trang thai
  const box = $("#clips");
  const typing = box.contains(document.activeElement);
  if (typing && box.children.length === clips.length) {
    clips.forEach(c => updateClipSide(box.children[c.index - 1], c, active));
    return;
  }
  box.innerHTML = "";
  clips.forEach(c => {
    const el = document.createElement("div");
    el.className = "clip";
    el.innerHTML = `
      <div>
        <div class="clip-head">Clip ${c.index}/${clips.length} <span class="chip"></span></div>
        <textarea data-idx="${c.index}" ${active ? "disabled" : ""}></textarea>
        <div class="clip-err" hidden></div>
      </div>
      <div class="clip-side"></div>`;
    $("textarea", el).value = c.prompt;
    box.appendChild(el);
    updateClipSide(el, c, active);
  });
}

function updateClipSide(el, c, active) {
  chip($(".chip", el), c.status);
  const e = $(".clip-err", el);
  e.hidden = !c.error;
  e.textContent = c.error || "";
  $("textarea", el).disabled = active;
  const side = $(".clip-side", el);
  const key = [c.status, c.video, c.last_frame, active].join("|");
  if (side.dataset.key === key) return;
  side.dataset.key = key;
  side.innerHTML = "";
  if (c.video) {
    side.insertAdjacentHTML("beforeend",
      `<video src="${fileUrl(job.id, c.video, Math.round(job.updated_at))}" controls muted playsinline preload="metadata"></video>`);
  }
  if (c.last_frame && c.index < job.clips.length) {
    side.insertAdjacentHTML("beforeend",
      `<span class="label">Khung hình cuối → ảnh tham chiếu clip ${c.index + 1}</span>
       <img src="${fileUrl(job.id, c.last_frame, Math.round(job.updated_at))}" alt="">`);
  }
  if (!active && (c.status === "done" || c.status === "error")) {
    const b = document.createElement("button");
    b.className = "linkbtn";
    b.textContent = "↻ Làm lại từ clip này";
    b.onclick = () => resetFrom(c.index);
    side.appendChild(b);
  }
}

async function resetFrom(idx) {
  if (!confirm(`Làm lại clip ${idx} và các clip sau? (sẽ gọi Muse lại, tốn phí)`)) return;
  try { job = await api(`/api/jobs/${job.id}/reset/${idx}`, { method: "POST" }); renderJob(); }
  catch (e) { toast(e.message, true); }
}

async function editJob(body, msg) {
  try {
    job = await api("/api/jobs/" + job.id, { method: "PUT", json: body });
    fillProduct();
    $("#clips").innerHTML = "";
    renderJob();
    if (msg) toast(msg);
  } catch (e) { toast(e.message, true); }
}
$("#btn-regen").addEventListener("click", () => editJob({
  product: readProduct(), clip_count: +$("#j-clips").value, clip_seconds: +$("#j-secs").value, regenerate: true,
}, "Đã tạo lại prompt"));
$("#btn-seed").addEventListener("click", () => editJob({
  product: readProduct(), clip_count: +$("#j-clips").value, clip_seconds: +$("#j-secs").value, new_seed: true,
}, "Đã đổi bối cảnh/nhạc/động vật"));
$("#btn-save-prompts").addEventListener("click", () => editJob({
  prompts: $$("#clips textarea").map(t => t.value),
}, "Đã lưu prompt"));
$("#btn-reanalyze").addEventListener("click", async e => {
  busy(e.target, true);
  try { job = await api(`/api/jobs/${job.id}/analyze`, { method: "POST" }); fillProduct(); $("#clips").innerHTML = ""; renderJob(); toast("Đã nhận diện lại"); }
  catch (err) { toast(err.message, true); }
  finally { busy(e.target, false); }
});

$("#btn-start").addEventListener("click", async () => {
  // luu prompt dang sua truoc khi chay
  const typed = $$("#clips textarea").map(t => t.value);
  const changed = (job.clips || []).some((c, i) => typed[i] !== undefined && typed[i].trim() !== c.prompt);
  try {
    if (changed) job = await api("/api/jobs/" + job.id, { method: "PUT", json: { prompts: typed } });
    job = await api(`/api/jobs/${job.id}/start`, { method: "POST" });
    renderJob();
    startPoll();
  } catch (e) { toast(e.message, true); }
});
$("#btn-delete").addEventListener("click", async () => {
  if (!confirm("Xóa job này và toàn bộ video?")) return;
  try { await api("/api/jobs/" + job.id, { method: "DELETE" }); location.hash = "#/history"; }
  catch (e) { toast(e.message, true); }
});

function startPoll() {
  stopPoll();
  pollTimer = setInterval(async () => {
    if (!job) return stopPoll();
    try {
      job = await api("/api/jobs/" + job.id);
      renderJob();
      if (!["queued", "running"].includes(job.status)) {
        stopPoll();
        toast(job.status === "done" ? "Video đã xong!" : "Job dừng: " + (job.error || ""), job.status !== "done");
      }
    } catch (_) { /* mang chap chon: thu lai lan sau */ }
  }, 3000);
}
function stopPoll() { if (pollTimer) clearInterval(pollTimer); pollTimer = null; }

// ------------------------------------------------------------- history
async function loadHistory() {
  const box = $("#history");
  box.innerHTML = '<p class="muted">Đang tải…</p>';
  try {
    const list = await api("/api/jobs");
    if (!list.length) { box.innerHTML = '<p class="muted">Chưa có video nào.</p>'; return; }
    box.innerHTML = "";
    list.forEach(j => {
      const a = document.createElement("a");
      a.className = "hist";
      a.href = "#/job/" + j.id;
      a.innerHTML = `<img src="${fileUrl(j.id, "product_ref.jpg")}" alt="" loading="lazy">
        <div><strong></strong><span class="chip"></span><span class="muted"></span></div>`;
      $("strong", a).textContent = (j.product && j.product.name) || "(chưa đặt tên)";
      chip($(".chip", a), j.status);
      $(".muted", a).textContent = new Date(j.created_at * 1000).toLocaleString("vi-VN");
      box.appendChild(a);
    });
  } catch (e) { box.innerHTML = ""; toast(e.message, true); }
}

// ------------------------------------------------------------- settings
const form = $("#settings-form");
async function loadSettings() {
  try {
    const s = await api("/api/settings");
    $$("[name]", form).forEach(el => {
      const [sec, key] = el.name.split(".");
      const v = s[sec] ? s[sec][key] : "";
      el.value = key === "api_key" ? "" : (v ?? "");
    });
    $$("[data-keyhint]", form).forEach(el => {
      const sec = el.dataset.keyhint;
      el.textContent = s[sec].api_key_set ? `(đã lưu ${s[sec].api_key})` : "(chưa có)";
    });
  } catch (e) { toast(e.message, true); }
}
$$("[data-preset]", form).forEach(b => b.addEventListener("click", () => {
  const p = PRESETS[b.dataset.preset];
  form.elements["vision.provider"].value = p.provider;
  form.elements["vision.base_url"].value = p.base_url;
  form.elements["vision.model"].value = p.model;
}));
form.addEventListener("submit", async e => {
  e.preventDefault();
  const body = {};
  $$("[name]", form).forEach(el => {
    const [sec, key] = el.name.split(".");
    body[sec] = body[sec] || {};
    body[sec][key] = el.type === "number" ? Number(el.value) : el.value;
  });
  try {
    await api("/api/settings", { method: "PUT", json: body });
    toast("Đã lưu cài đặt");
    loadSettings();
  } catch (err) { toast(err.message, true); }
});

// ------------------------------------------------------------- boot
(async () => {
  try { categories = await api("/api/categories"); } catch (_) { categories = []; }
  route();
})();
