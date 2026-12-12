import { toast } from "/static/feedback.js";

const $ = (id) => document.getElementById(id);

function slug(value) {
  return String(value || "").replace(/[\\/:*?"<>|]/g, "_").slice(0, 60) || "parsehub";
}

function download(url, name) {
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name;
  anchor.click();
}

export async function downloadMedia(result, selections) {
  const title = slug(result.post.title);
  const batches = selections.map(({ index, qualityIndex }) => {
    const media = result.media[index];
    const quality = media.kind === "video" ? media.qualities?.[qualityIndex] : null;
    const base = `${title}_${index + 1}`;
    const files = [[quality?.url || media.url, `${base}.${quality?.extension || media.extension || "bin"}`]];
    if (media.paired_video_url) files.push([media.paired_video_url, `${base}_live.${media.paired_video_extension || "mp4"}`]);
    return files;
  });
  for (const [index, files] of batches.entries()) {
    if (index) await new Promise(resolve => setTimeout(resolve, 450));
    for (const [url, name] of files) download(url, name);
  }
  toast(batches.length > 1 || batches[0].length > 1
    ? "已发起下载，浏览器可能询问是否允许多个文件" : "已发起下载", null);
}

function waitForZip(ms, signal) {
  signal.throwIfAborted();
  return new Promise((resolve, reject) => {
    const cancel = () => {
      clearTimeout(timer);
      reject(signal.reason);
    };
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", cancel);
      resolve();
    }, ms);
    signal.addEventListener("abort", cancel, { once: true });
  });
}

export function createZipTracker(request) {
  let zipTracking;
  let retry;
  const jobStorage = "parsehub_zip_job";
  const panel = $("jobPanel");

  function jobStatus(message, action, pending = false) {
    panel.hidden = false;
    panel.toggleAttribute("data-pending", pending);
    if ($("jobMessage").textContent !== message) $("jobMessage").textContent = message;
    $("resumeJob").hidden = !action;
    if (action) $("resumeJob").textContent = action;
  }

  async function zipRequest(path, method, signal) {
    for (;;) {
      try {
        const data = await request(path, { method, signal });
        signal.throwIfAborted();
        return data;
      } catch (error) {
        if (error.status !== 429) throw error;
        await waitForZip(1000 * (error.retryAfter || 5), signal);
      }
    }
  }

  async function pollZip(id, signal) {
    const path = `/api/v1/jobs/${id}`;
    let delay = 1000;
    for (;;) {
      const state = await zipRequest(path, "GET", signal);
      if (state.status === "succeeded") {
        const ticket = await zipRequest(`${path}/download-ticket`, "POST", signal);
        signal.throwIfAborted();
        download(ticket.url, "");
        sessionStorage.removeItem(jobStorage);
        jobStatus("ZIP 已交给浏览器下载。", null);
        return;
      }
      if (["failed", "cancelled", "expired"].includes(state.status)) {
        sessionStorage.removeItem(jobStorage);
        throw new Error(state.error || "打包任务已结束，请重新创建。");
      }
      jobStatus(state.status === "queued" ? "等待打包…" : `打包中 ${state.completed_files}/${state.total_files}`, null, true);
      await waitForZip(delay, signal);
      delay = Math.min(10000, Math.round(delay * 1.5));
    }
  }

  async function trackZip(button, id, input) {
    zipTracking?.abort();
    retry = null;
    const controller = new AbortController();
    const { signal } = controller;
    zipTracking = controller;
    button.disabled = true;
    jobStatus(id ? "正在查询打包任务…" : "正在创建打包任务…", null, true);
    try {
      if (!id) {
        const job = await request("/api/v1/jobs", { method: "POST", body: JSON.stringify({ input }), signal });
        signal.throwIfAborted();
        id = job.id;
        sessionStorage.setItem(jobStorage, id);
      }
      await pollZip(id, signal);
    } catch (error) {
      if (signal.aborted) return;
      if (id && error.status === 404) sessionStorage.removeItem(jobStorage);
      if (!id && button.isConnected) {
        retry = () => trackZip(button, null, input);
        jobStatus(error.message, "重试打包");
      } else {
        jobStatus(error.message, sessionStorage.getItem(jobStorage) ? "继续下载" : null);
      }
    } finally {
      if (zipTracking === controller) zipTracking = null;
      button.disabled = false;
    }
  }

  function create(button, input) {
    button.closest(".download-bar, .file").append(panel);
    return trackZip(button, null, input);
  }

  function restore() {
    if (sessionStorage.getItem(jobStorage)) jobStatus("有一个等待下载的打包任务。", "继续下载");
    else panel.hidden = true;
  }

  function detach() {
    retry = null;
    $("result").before(panel);
    if (!zipTracking) restore();
  }

  $("resumeJob").addEventListener("click", () => {
    if (retry) return retry();
    const id = sessionStorage.getItem(jobStorage);
    if (id) trackZip($("resumeJob"), id);
  });
  restore();
  return { create, detach };
}
