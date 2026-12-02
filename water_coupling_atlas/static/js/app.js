// The app: a few screens chosen by the address after the "#".
//
//   #/                    your studies and the templates
//   #/new                 build a new study (#/new?template=<id> starts from a template)
//   #/study/<id>          a study: its build, results and downloads; Explore keeps what
//                         is shown after a "?" (period, region, measure, open site ...)
//   #/study/<id>/edit     change a study
//
// Each screen is an Alpine.js component (home.js, builder.js, study.js, explore.js); this
// file registers them and keeps the route in a store. It must load before Alpine itself.

import { builder } from "./builder.js";
import { explore } from "./explore.js";
import { home } from "./home.js";
import { studyPage } from "./study.js";
import { initThemeToggle } from "./theme.js";

export function parseRoute(hash) {
  const [path, query] = (hash.replace(/^#/, "") || "/").split("?");
  const params = Object.fromEntries(new URLSearchParams(query || ""));
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  if (parts[0] === "new") return { view: "builder", params, title: "New study" };
  if (parts[0] === "study" && parts[1]) {
    if (parts[2] === "edit") {
      return { view: "builder", params: { ...params, id: parts[1] }, title: "Edit study" };
    }
    return { view: "study", params: { ...params, id: parts[1] }, title: "Study" };
  }
  return { view: "home", params: {}, title: "" };
}

document.addEventListener("alpine:init", () => {
  const Alpine = window.Alpine;
  Alpine.data("home", home);
  Alpine.data("builder", builder);
  Alpine.data("studyPage", studyPage);
  Alpine.data("explore", explore);
  Alpine.store("route", { view: "home", params: {}, key: 0 });

  const follow = () => {
    const r = parseRoute(location.hash);
    const store = Alpine.store("route");
    store.params = r.params;
    store.view = r.view;
    store.key += 1; // a new key re-creates the screen, so nothing carries over
    document.title = r.title ? `${r.title} · Water Coupling Atlas` : "Water Coupling Atlas";
    window.scrollTo(0, 0);
  };
  window.addEventListener("hashchange", follow);
  follow();
});

initThemeToggle(document.getElementById("theme-toggle"));
