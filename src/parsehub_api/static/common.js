export function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, character => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[character]
  ));
}

export function urlAttribute(value) {
  return /^https?:\/\//i.test(value || "") ? esc(value) : "";
}

export async function fetchData(path, options = {}) {
  const headers = new Headers(options.headers);
  if (options.body) headers.set("Content-Type", "application/json");
  let response;
  let payload;
  try {
    response = await fetch(path, { ...options, headers });
    payload = await response.json();
  } catch (error) {
    if (error.name === "AbortError") throw error;
    if (!response) throw new Error("网络连接失败，请检查网络后重试");
  }
  if (response.ok && payload?.ok === true && Object.hasOwn(payload, "data")) return payload.data;
  const message = response.ok ? "服务器返回的数据格式异常" : `请求失败（HTTP ${response.status}）`;
  const error = new Error(payload?.error?.message || message);
  error.status = response.status;
  error.code = payload?.error?.code;
  error.retryAfter = payload?.error?.details?.retry_after;
  throw error;
}
