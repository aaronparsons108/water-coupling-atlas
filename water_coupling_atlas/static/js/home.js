// Home: your studies, and templates to start from.

import { api } from "./api.js";
import { ago, count, date, inSentence, joinLabels, plural } from "./format.js";
import { confirmDialog, toast } from "./ui.js";

const ACTIVE = ["queued", "running", "paused"];

export function home() {
  return {
    studies: [],
    templates: [],
    health: null,
    loaded: false,
    error: "",
    timer: null,

    async init() {
      try {
        const [s, t, h] = await Promise.all([
          api("/api/studies"),
          api("/api/studies/templates"),
          api("/api/health"),
        ]);
        this.studies = s.studies;
        this.templates = t.templates;
        this.health = h;
      } catch (e) {
        this.error = e.message;
      }
      this.loaded = true;
      this.poll();
    },

    destroy() {
      clearTimeout(this.timer);
    },

    // While a build runs, keep its card's progress fresh.
    poll() {
      clearTimeout(this.timer);
      if (!this.studies.some((s) => ACTIVE.includes(s.job?.state))) return;
      this.timer = setTimeout(async () => {
        try {
          this.studies = (await api("/api/studies")).studies;
        } catch {
          /* try again next tick */
        }
        this.poll();
      }, 2000);
    },

    status(s) {
      const job = s.job;
      if (job && ACTIVE.includes(job.state)) {
        if (job.state === "paused") return { cls: "warn", text: "Paused: USGS rate limit" };
        if (job.state === "queued") return { cls: "accent", text: "Waiting to build" };
        return { cls: "accent", text: `Building · step ${job.step_number} of ${job.steps}` };
      }
      if (job?.state === "failed" && (!s.built || job.finished > s.built.built_at)) {
        return { cls: "danger", text: "Last build failed" };
      }
      if (s.built && s.stale) return { cls: "warn", text: "Changed since built" };
      if (s.built) return { cls: "ok", text: `Built · ${plural(s.built.sites, "site")}` };
      return { cls: "", text: "Not built yet" };
    },

    progress(s) {
      const j = s.job;
      if (!j || !ACTIVE.includes(j.state)) return null;
      return Math.round(((j.step_number - 1 + j.fraction) / j.steps) * 100);
    },

    span(s) {
      const start = s.start ? s.start.slice(0, 4) : "first record";
      const end = s.end ? s.end.slice(0, 4) : "today";
      return `${start} – ${end}`;
    },

    names(s) {
      const drivers = s.variables.filter((v) => v.key !== s.response).map((v) => v.label);
      const response = s.variables.find((v) => v.key === s.response)?.label ?? "";
      return {
        response: inSentence(response),
        drivers: joinLabels(drivers, true),
        verb: drivers.length > 1 ? "explain" : "explains",
      };
    },

    async duplicate(s) {
      try {
        const copy = await api(`/api/studies/${s.id}/duplicate`, { method: "POST" });
        this.studies = (await api("/api/studies")).studies;
        toast(`Made a copy: ${copy.name}`);
      } catch (e) {
        toast(e.message, "danger");
      }
    },

    async remove(s) {
      const ok = await confirmDialog({
        title: `Delete “${s.name}”?`,
        body: "It moves to the trash folder (data/studies/.trash), so it can be recovered. Downloaded USGS data stays in the shared cache.",
        confirm: "Delete study",
        danger: true,
      });
      if (!ok) return;
      try {
        await api(`/api/studies/${s.id}`, { method: "DELETE" });
        this.studies = this.studies.filter((x) => x.id !== s.id);
        toast(`Deleted “${s.name}”`);
      } catch (e) {
        toast(e.message, "danger");
      }
    },

    ago,
    plural,
    count,
    date,
  };
}
