// Light / dark theme. Follows the operating system until the user picks one;
// the choice is remembered in this browser only.

const KEY = "water-coupling-atlas-theme";

function stored() {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

function systemDark() {
  return window.matchMedia("(prefers-color-scheme: dark)").matches;
}

export function currentTheme() {
  return stored() || (systemDark() ? "dark" : "light");
}

export function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem(KEY, theme);
  } catch {
    /* private mode: the toggle still works for this page */
  }
  document.dispatchEvent(new CustomEvent("themechange", { detail: { theme } }));
}

export function initThemeToggle(button) {
  const saved = stored();
  if (saved) document.documentElement.dataset.theme = saved;
  const label = () => {
    const next = currentTheme() === "dark" ? "light" : "dark";
    button.setAttribute("aria-label", `Switch to ${next} theme`);
    button.title = `Switch to ${next} theme`;
  };
  label();
  button.addEventListener("click", () => {
    applyTheme(currentTheme() === "dark" ? "light" : "dark");
    label();
  });
}
