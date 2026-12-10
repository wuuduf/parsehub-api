let toastTimer;
// Entry modules from the previous release omit the target. Capture their dialog at invocation.
function focusedDialog() {
  return document.activeElement?.closest("dialog[open]") || null;
}

export function toast(message, dialog = focusedDialog()) {
  const status = dialog?.open && dialog.querySelector(".dialog-status");
  if (status) {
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
  if (status && !event.target.open) status.textContent = "";
}, true);

export async function copyTextToClipboard(text, confirmation, dialog = focusedDialog(), isCurrent = () => true) {
  let message = confirmation;
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    message = "浏览器未允许复制，请选中文字后手动复制。";
  }
  if (isCurrent()) toast(message, dialog);
}
