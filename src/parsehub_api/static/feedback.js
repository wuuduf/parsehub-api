let toastTimer;
export function toast(message) {
  const dialog = document.querySelector("dialog[open]");
  if (dialog) {
    const status = dialog.querySelector(".dialog-status");
    status.textContent = message;
    return;
  }
  const node = document.getElementById("toast");
  node.textContent = message;
  node.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.remove("show"), 2600);
}

document.addEventListener("close", event => {
  const status = event.target.querySelector(".dialog-status");
  if (status) status.textContent = "";
}, true);

export async function copyTextToClipboard(text, confirmation) {
  try {
    await navigator.clipboard.writeText(text);
    toast(confirmation);
  } catch {
    toast("浏览器未允许复制，请选中文字后手动复制。");
  }
}
