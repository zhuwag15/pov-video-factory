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
const TARGETS = [15, 20, 30, 40, 60, 90, 120, 180, 300];

function fmtSec(t) {
  t = Math.round(t);
  if (t < 60) return t + " giây";
  const m = Math.floor(t / 60), r = t % 60;
  return m + " phút" + (r ? " " + r + " giây" : "");
}
function fillTargets(sel, value) {
  const opts = TARGETS.map(t => `<option value="${t}">${fmtSec(t)}</option>`);
  opts.push('<option value="custom">Tùy chỉnh…</option>');
  sel.innerHTML = opts.join("");
  sel.value = TARGETS.includes(+value) ? String(value) : "custom";
}
function targetOf(sel, customInput) {
  return sel.value === "custom" ? Math.max(2, Math.min(300, +customInput.value || 0)) : +sel.value;
}
let _planSeq = 0;
async function showPlan(el, target, secs) {
  const seq = ++_planSeq;
  try {
    const p = await api(`/api/plan?target_sec=${target}&clip_seconds=${secs}`);
    if (seq !== _planSeq) return;
    el.innerHTML = `→ <b>${p.clip_count} clip × ${p.clip_seconds}s</b>, video ra ≈ <b>${fmtSec(p.total_sec)}</b>` +
      ` · Muse tạo ${p.muse_seconds}s ≈ <b>$${p.est_cost_usd.toFixed(2)}</b>` +
      (p.capped ? ` · <span class="warn">tối đa ${p.max_sec / 60} phút</span>` : "");
  } catch (_) { el.textContent = ""; }
}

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
  ["#u-name", "#u-shop", "#u-details"].forEach(sel => ($(sel).value = ""));
  $("#u-category").innerHTML = categories.map(c =>
    `<option value="${c.key}">${c.key} — ${c.label}</option>`).join("");
  $("#u-category").value = categories.some(c => c.key === "giay") ? "giay" : "khac";
  $("#u-ai").checked = false;
  $("#btn-analyze").disabled = true;
  $("#upload-status").textContent = "";
  api("/api/settings").then(st => {
    $("#u-ai-wrap").hidden = st.vision.provider === "none" || !st.vision.api_key_set;
  }).catch(() => {});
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
  const useAI = $("#u-ai").checked;
  $("#upload-status").textContent = useAI ? "Đang tải ảnh và nhận diện…" : "Đang tải ảnh…";
  const fd = new FormData();
  fd.append("image", pickedFile);
  fd.append("analyze", useAI ? "true" : "false");
  fd.append("hint", $("#u-name").value);
  fd.append("name", $("#u-name").value);
  fd.append("category", $("#u-category").value);
  fd.append("shop", $("#u-shop").value);
  fd.append("details", $("#u-details").value);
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
  const t = job.target_sec || job.clip_count * job.clip_seconds;
  fillTargets($("#j-target"), t);
  $("#j-target-custom").value = t;
  $("#j-target-custom-wrap").hidden = $("#j-target").value !== "custom";
  $("#j-secs").value = job.clip_seconds;
  updateTotal();
  $("#btn-reanalyze").hidden = !job.analysis;
  const a = job.analysis;
  $("#conf").textContent = a && a.confidence != null ? `AI chắc ${Math.round(a.confidence * 100)}%` : "";
}
function jobTarget() { return targetOf($("#j-target"), $("#j-target-custom")); }
function updateTotal() {
  showPlan($("#plan-line"), jobTarget(), +$("#j-secs").value || 10);
}
// doi do dai: chua clip nao chay -> ap dung ngay; da co clip -> phai bam "Tao lai prompt"
let _applyT = null;
function onLengthChange() {
  $("#j-target-custom-wrap").hidden = $("#j-target").value !== "custom";
  updateTotal();
  if (!job) return;
  const started = (job.clips || []).some(c => c.task_id || c.status === "done");
  clearTimeout(_applyT);
  if (started) { $("#btn-regen").classList.add("primary"); return; }
  _applyT = setTimeout(() => editJob({ product: readProduct(), target_sec: jobTarget(),
                                       clip_seconds: +$("#j-secs").value }), 600);
}
$("#j-target").addEventListener("change", onLengthChange);
$("#j-target-custom").addEventListener("input", onLengthChange);
$("#j-secs").addEventListener("input", onLengthChange);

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
    if (!job.merge) $("#final-len").textContent = job.final_duration ? `${job.final_duration} giây` : "";
  }

  const allDone = clips.length && clips.every(c => c.status === "done");
  const rm = $("#btn-remerge");
  rm.hidden = !allDone || active;
  if (job.merge) {
    const m = job.merge;
    $("#final-len").textContent = `${job.final_duration} giây · ` + (m.mode === "smooth"
      ? `ghép mượt, crossfade ${m.xfade_sec}s${m.loudnorm ? ", chuẩn âm lượng" : ""}` : "ghép nhanh");
  }
  const startBtn = $("#btn-start");
  startBtn.disabled = active || !clips.length;
  startBtn.hidden = !!allDone && !active;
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
$("#btn-regen").addEventListener("click", () => {
  const started = (job.clips || []).some(c => c.task_id || c.status === "done");
  if (started && !confirm("Tạo lại prompt sẽ bỏ các clip đã tạo (lần chạy sau gọi Muse lại từ đầu). Tiếp tục?")) return;
  $("#btn-regen").classList.remove("primary");
  editJob({ product: readProduct(), target_sec: jobTarget(), clip_seconds: +$("#j-secs").value, regenerate: true },
          "Đã tạo lại prompt");
});
$("#btn-seed").addEventListener("click", () => editJob({
  product: readProduct(), target_sec: jobTarget(), clip_seconds: +$("#j-secs").value, new_seed: true,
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
$("#btn-remerge").addEventListener("click", async e => {
  busy(e.target, true);
  $("#job-step").textContent = "Đang ghép lại…";
  try { job = await api(`/api/jobs/${job.id}/remerge`, { method: "POST" }); renderJob(); toast("Đã ghép lại"); }
  catch (err) { toast(err.message, true); }
  finally { busy(e.target, false); }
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
let presets = { vision: {}, muse: {} };
let saved = null; // cai dat dang luu tren server
const MERGE_MODES = {
  smooth: { label: "Mượt (khuyên dùng)", desc: "Bỏ vài frame trùng ở đầu mỗi clip, crossfade hình và tiếng ở chỗ nối, chuẩn âm lượng cả video, encode 1 lần. Mỗi chỗ nối làm video ngắn đi bằng độ dài crossfade." },
  fast: { label: "Nhanh (cắt thẳng)", desc: "Chuẩn hóa từng clip cùng 1 profile rồi nối bằng stream copy. Nhanh nhất nhưng có thể thấy khựng hoặc nghe 'tạch' ở chỗ nối." },
};

function setPills(group, options, value, onPick) {
  const box = $(`.pills[data-group="${group}"]`, form);
  box.innerHTML = "";
  Object.entries(options).forEach(([k, v]) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "pill" + (k === value ? " on" : "");
    b.textContent = v.label;
    b.onclick = () => {
      $$(".pill", box).forEach(x => x.classList.remove("on"));
      b.classList.add("on");
      form.elements[group].value = k;
      onPick && onPick(k, true);
    };
    box.appendChild(b);
  });
  form.elements[group].value = value;
}

function setModels(models, current) {
  const sel = $("#vision-model");
  const list = [...new Set([current, ...models].filter(Boolean))];
  sel.innerHTML = list.map(m => `<option value="${m}">${m}</option>`).join("") ||
    '<option value="">(bấm “Kiểm tra” để tải danh sách)</option>';
  if (current) sel.value = current;
}

function keyState(sec, provider) {
  const el = $(`[data-keystate="${sec}"]`, form);
  const st = saved && saved[sec];
  const same = st && st.provider === provider;
  if (same && st.api_key_set) { el.className = "state-ok"; el.textContent = "✓ Đã lưu key " + st.api_key; }
  else { el.className = "state-no"; el.textContent = "Chưa có key"; }
}

function onVisionProvider(k, picked) {
  const p = presets.vision[k] || {};
  const none = k === "none";
  $('.keybox[data-sec="vision"]', form).hidden = none;
  const key = form.elements["vision.api_key"];
  key.placeholder = p.key_hint ? `Dán key vào đây (${p.key_hint})` : "Dán key vào đây";
  const a = $('[data-keyurl="vision"]', form);
  a.hidden = !p.key_url; a.href = p.key_url || "#";
  if (picked) {
    form.elements["vision.base_url"].value = k === "custom" ? form.elements["vision.base_url"].value : "";
    const keep = saved && saved.vision.provider === k ? saved.vision.model : (p.models || [])[0];
    setModels(p.models || [], keep);
    key.value = "";
    msg("vision", "");
  }
  keyState("vision", k);
}

function onMuseProvider(k) {
  const p = presets.muse[k] || {};
  const mock = k === "mock";
  const gw = k === "gateway";
  $('.keybox[data-sec="muse"]', form).hidden = mock;
  const gwbox = $('.gwbox[data-sec="muse-gw"]', form);
  if (gwbox) gwbox.hidden = !gw;
  const base = form.elements["muse.base_url"];
  if (gw) {
    base.placeholder = p.base_placeholder || "http://100.x.y.z:8080 (Tailscale) hoặc http://192.168.1.20:8080 (LAN)";
    // Không tự điền 127.0.0.1: app chạy Docker thì loopback là chính container, không phải máy Windows
    if (/apimart/.test(base.value || "")) base.value = "";
  } else {
    base.placeholder = "https://api.apimart.ai";
    if (/127\.0\.0\.1|localhost/.test(base.value || "")) base.value = p.base_url || "https://api.apimart.ai";
  }
  gwBaseWarn();
  const key = form.elements["muse.api_key"];
  key.placeholder = gw ? "Dán admin key mk_admin_... (muse.exe in ra khi khởi động)" : "Dán key vào đây";
  const a = $('[data-keyurl="muse"]', form);
  a.hidden = !p.key_url; a.href = p.key_url || "#";
  $("#muse-models").innerHTML = (p.models || []).map(m => `<option value="${m}">`).join("");
  keyState("muse", k);
  if (gw) gatewayAccounts(); else $("#gw-accounts").innerHTML = "";
}

// Canh bao Base URL loopback khi app chay trong container
function gwBaseWarn() {
  const el = $("#gw-base-warn");
  if (!el) return;
  const gw = form.elements["muse.provider"].value === "gateway";
  const base = (form.elements["muse.base_url"].value || "").trim();
  const loop = /^(https?:\/\/)?(localhost|127\.|0\.0\.0\.0|\[::1\])/i.test(base);
  const docker = !!(presets.runtime && presets.runtime.in_docker);
  if (gw && loop && docker) {
    el.hidden = false;
    el.textContent = "Base URL này là chính container, không phải máy Windows chạy muse.exe. "
      + "Dùng địa chỉ Tailscale của máy Windows: http://100.x.y.z:8080 (lấy bằng `tailscale ip -4`), "
      + "hoặc https://<tên-máy>.<tailnet>.ts.net nếu đã chạy `tailscale serve`.";
  } else {
    el.hidden = true; el.textContent = "";
  }
}
if (form.elements["muse.base_url"]) form.elements["muse.base_url"].addEventListener("input", gwBaseWarn);

// ------------------------------------------------- Muse Gateway: nạp cookie + account
function gwMsg(text, ok) {
  const el = $("#gw-msg");
  if (!el) return;
  el.textContent = text || "";
  el.className = "checkmsg" + (text ? (ok ? " ok" : " bad") : "");
}

function renderGatewayAccounts(accs) {
  const box = $("#gw-accounts");
  box.innerHTML = "";
  if (!accs.length) { box.innerHTML = '<span class="muted">Chưa có account nào trên gateway.</span>'; return; }
  accs.forEach(a => {
    const row = document.createElement("div");
    row.className = "acc " + (a.live ? "live" : "dead");
    row.innerHTML = '<span class="dot"></span><span class="nm"></span><span class="st"></span>';
    $(".nm", row).textContent = a.name || a.id;
    $(".st", row).textContent = (a.live ? "sẵn sàng" : "không sống") + (a.status ? " · " + a.status : "");
    const b = document.createElement("button");
    b.type = "button"; b.textContent = "Gia hạn";
    b.onclick = async () => {
      busy(b, true);
      try {
        await api(`/api/providers/muse/account/${encodeURIComponent(a.id)}/renew`, { method: "POST", json: {} });
        gwMsg("Đã gửi yêu cầu gia hạn.", true);
        await gatewayAccounts();
      } catch (e) { gwMsg(e.message, false); }
      finally { busy(b, false); }
    };
    row.appendChild(b);
    box.appendChild(row);
  });
}

async function gatewayAccounts() {
  const box = $("#gw-accounts");
  if (!box) return;
  box.innerHTML = '<span class="muted">Đang đọc danh sách account…</span>';
  try {
    const r = await api("/api/providers/muse/accounts");
    renderGatewayAccounts(r.accounts || []);
  } catch (e) {
    box.innerHTML = "";
    gwMsg(e.message, false);
  }
}

const gwAddBtn = $("#gw-add");
if (gwAddBtn) gwAddBtn.addEventListener("click", async () => {
  const cookie = $("#gw-cookie").value.trim();
  const name = $("#gw-name").value.trim() || "acc1";
  if (!cookie) return gwMsg("Chưa dán cookie — dán chuỗi có hatch_sess=... vào ô trên.", false);
  const btn = gwAddBtn;
  busy(btn, true);
  gwMsg("Đang nạp cookie vào gateway…", true);
  try {
    const r = await api("/api/providers/muse/account", { method: "POST", json: { cookie, name } });
    $("#gw-cookie").value = "";
    gwMsg("✓ " + (r.message || "Đã nạp cookie."), true);
    await gatewayAccounts();
  } catch (e) { gwMsg(e.message, false); }
  finally { busy(btn, false); }
});

function onMergeMode(k) {
  $("#merge-desc").textContent = MERGE_MODES[k].desc;
  $("#smooth-opts").hidden = k !== "smooth";
}

function msg(sec, text, ok) {
  const el = $(`[data-msg="${sec}"]`, form);
  el.textContent = text || "";
  el.className = "checkmsg" + (text ? (ok ? " ok" : " bad") : "");
}

function settingsTarget() { return targetOf(form.elements["muse.target_sec"], $("#s-target-custom")); }
function updateSTotal() {
  $("#s-target-custom-wrap").hidden = form.elements["muse.target_sec"].value !== "custom";
  showPlan($("#s-total"), settingsTarget(), +form.elements["muse.clip_seconds"].value || 10);
}
form.elements["muse.target_sec"].addEventListener("change", updateSTotal);
$("#s-target-custom").addEventListener("input", updateSTotal);
form.elements["muse.clip_seconds"].addEventListener("input", updateSTotal);

async function loadSettings() {
  try {
    [saved, presets] = await Promise.all([api("/api/settings"), api("/api/providers")]);
  } catch (e) { return toast(e.message, true); }
  $$("[name]", form).forEach(el => {
    const [sec, key] = el.name.split(".");
    const v = saved[sec] ? saved[sec][key] : "";
    if (el.type === "checkbox") el.checked = !!v;
    else if (key !== "api_key" && el.tagName !== "SELECT" || ["muse.aspect_ratio", "vision.api_style"].includes(el.name)) el.value = v ?? "";
  });
  form.elements["muse.api_key"].value = "";
  form.elements["vision.api_key"].value = "";
  fillTargets(form.elements["muse.target_sec"], saved.muse.target_sec);
  $("#s-target-custom").value = saved.muse.target_sec;
  setPills("muse.provider", presets.muse, saved.muse.provider, onMuseProvider);
  setPills("vision.provider", presets.vision, saved.vision.provider, onVisionProvider);
  setPills("merge.mode", MERGE_MODES, saved.merge.mode, (k) => { onMergeMode(k); });
  onMuseProvider(saved.muse.provider);
  onVisionProvider(saved.vision.provider, false);
  setModels((presets.vision[saved.vision.provider] || {}).models || [], saved.vision.model);
  onMergeMode(saved.merge.mode);
  msg("muse", ""); msg("vision", "");
  updateSTotal();
}

function readForm() {
  const body = {};
  $$("[name]", form).forEach(el => {
    const [sec, key] = el.name.split(".");
    body[sec] = body[sec] || {};
    body[sec][key] = el.type === "checkbox" ? el.checked : el.type === "number" ? Number(el.value) : el.value;
  });
  body.muse.target_sec = settingsTarget();
  const custom = $("#vision-model-custom").value.trim();
  if (custom) body.vision.model = custom;
  return body;
}

async function saveSettings(quiet) {
  saved = await api("/api/settings", { method: "PUT", json: readForm() });
  form.elements["muse.api_key"].value = "";
  form.elements["vision.api_key"].value = "";
  $("#vision-model-custom").value = "";
  keyState("muse", saved.muse.provider);
  keyState("vision", saved.vision.provider);
  if (!quiet) toast("Đã lưu cài đặt");
  refreshBanner();
}

$$("[data-check]", form).forEach(btn => btn.addEventListener("click", async () => {
  const sec = btn.dataset.check;
  const body = readForm()[sec];
  busy(btn, true);
  msg(sec, "Đang kiểm tra…", true);
  try {
    const r = await api(`/api/providers/${sec}/check`, { method: "POST", json: body });
    if (sec === "vision" && r.models && r.models.length) {
      const p = presets.vision[body.provider] || {};
      const cur = $("#vision-model").value;
      const pick = r.models.includes(cur) ? cur : (p.models || []).find(m => r.models.includes(m)) || r.models[0];
      setModels(r.models, pick);
    }
    if (r.ok) {
      await saveSettings(true);
      msg(sec, "✓ " + r.message + " Đã lưu.", true);
    } else {
      msg(sec, r.message, false);
    }
  } catch (e) { msg(sec, e.message, false); }
  finally { busy(btn, false); }
}));

form.addEventListener("submit", async e => {
  e.preventDefault();
  try { await saveSettings(); } catch (err) { toast(err.message, true); }
});

async function refreshBanner() {
  const b = $("#setup-banner");
  try {
    const s = saved || await api("/api/settings");
    const need = [];
    if (s.muse.provider !== "mock" && !s.muse.api_key_set) need.push("key Muse");
    b.hidden = !need.length;
    b.innerHTML = need.length ? `Chưa có ${need.join(" và ")}. <a href="#/settings">Vào Cài đặt API</a> → chọn nhà cung cấp → dán key → <b>Kiểm tra &amp; lưu</b>.` : "";
  } catch (_) { b.hidden = true; }
}

// ------------------------------------------------------------- boot
(async () => {
  try { categories = await api("/api/categories"); } catch (_) { categories = []; }
  route();
  refreshBanner();
})();
