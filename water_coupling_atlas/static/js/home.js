import { initThemeToggle } from "./theme.js";

initThemeToggle(document.getElementById("theme-toggle"));

// Show the server version and whether a USGS API key is configured.
const status = document.getElementById("server-status");
const version = document.getElementById("server-version");
const key = document.getElementById("api-key-status");

fetch("/api/health")
  .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
  .then((h) => {
    status.textContent = "Server running";
    status.className = "pill ok";
    version.textContent = h.version;
    key.textContent = h.usgs_api_key
      ? "Configured: higher USGS rate limit"
      : "Not set: 1,000 USGS requests per hour (enough for a study; add a free key for more)";
  })
  .catch((e) => {
    status.textContent = `Server not reachable (${e.message})`;
    status.className = "pill danger";
  });
