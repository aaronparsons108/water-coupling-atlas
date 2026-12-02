// Small shared pieces of interface: toasts and a confirm dialog.

export function toast(message, kind = "") {
  const box = document.getElementById("toasts");
  if (!box) return;
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.setAttribute("role", kind === "danger" ? "alert" : "status");
  el.textContent = message;
  box.append(el);
  setTimeout(() => el.remove(), kind === "danger" ? 8000 : 4000);
}

// Resolves true if the user confirms. Uses the page's one <dialog id="confirm">.
export function confirmDialog({ title, body = "", confirm = "OK", danger = false }) {
  const dialog = document.getElementById("confirm");
  dialog.querySelector("h3").textContent = title;
  dialog.querySelector("p").textContent = body;
  const ok = dialog.querySelector("[data-ok]");
  ok.textContent = confirm;
  ok.className = danger ? "btn danger solid" : "btn primary";
  return new Promise((resolve) => {
    const done = () => {
      dialog.removeEventListener("close", done);
      resolve(dialog.returnValue === "ok");
    };
    dialog.returnValue = "";
    dialog.addEventListener("close", done);
    dialog.showModal();
    ok.focus();
  });
}
