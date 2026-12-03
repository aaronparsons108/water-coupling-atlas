// A study: its build (live progress while building), what it found, and downloads.

import { api } from "./api.js";
import { ago, clock, count, date, inSentence, joinLabels, plural } from "./format.js";
import { confirmDialog, toast } from "./ui.js";

const ACTIVE = ["queued", "running", "paused"];
const STEP_NAMES = [
  "Finding sites",
  "Downloading daily values from USGS",
  "Building daily values",
  "Computing medians and mutual information",
  "Saving",
];

export function studyPage() {
  return {
    s: null, // GET /api/studies/{id}
    periods: [],
    period: "full",
    tableResponse: null,
    loaded: false,
    error: "",
    timer: null,

    async init() {
      await this.reload();
      try {
        this.periods = (await api("/api/periods")).periods;
      } catch {
        /* the period list only feeds the download picker */
      }
    },

    destroy() {
      clearTimeout(this.timer);
    },

    inSentence, // for labels mid-phrase in the template: "Explaining nitrate + nitrite"

    async reload() {
      const was = this.job;
      try {
        this.s = await api(`/api/studies/${this.$store.route.params.id}`);
        this.tableResponse ??= this.s.response;
        this.error = "";
      } catch (e) {
        this.error = e.message;
      }
      this.loaded = true;
      // Say so once a build you stopped has stopped (stopping waits for the current step).
      if (was && ACTIVE.includes(was.state) && this.job?.id === was.id && this.job.state === "cancelled") {
        toast(
          this.build
            ? "Stopped. The results from the last build are unchanged."
            : "Stopped. What was downloaded is kept for next time.",
        );
      }
      clearTimeout(this.timer);
      if (this.active) this.timer = setTimeout(() => this.reload(), 1200);
    },

    get job() {
      return this.s?.job || null;
    },
    get active() {
      return !!this.job && ACTIVE.includes(this.job.state);
    },
    get failed() {
      const j = this.job;
      return !!j && j.state === "failed" && (!this.s.built || j.finished > this.s.built.built_at);
    },
    get cancelled() {
      return this.job?.state === "cancelled" && !this.active;
    },
    get build() {
      return this.s?.build || null;
    },
    get steps() {
      const j = this.job;
      return STEP_NAMES.map((name, i) => ({
        name,
        state: !j ? "" : i + 1 < j.step_number ? "done" : i + 1 === j.step_number ? "active" : "",
      }));
    },
    get percent() {
      const j = this.job;
      if (!j) return 0;
      if (j.state === "queued") return 2;
      return Math.max(2, Math.round(((j.step_number - 1 + j.fraction) / j.steps) * 100));
    },
    get variables() {
      return this.s?.study?.variables || [];
    },
    get responseLabel() {
      return inSentence(this.variables.find((v) => v.key === this.s.response)?.label || "");
    },
    get driverLabels() {
      return joinLabels(
        this.variables.filter((v) => v.key !== this.s.response).map((v) => v.label),
        true,
      );
    },
    get verb() {
      return this.variables.length > 2 ? "explain" : "explains";
    },
    get windowText() {
      const w = this.build?.window;
      if (w) return `${date(w[0])} – ${date(w[1])}`;
      const st = this.s?.study;
      return `${st?.start ? date(st.start) : "each record's start"} – ${st?.end ? date(st.end) : "the build day"}`;
    },
    get buildSeconds() {
      const sec = this.build?.seconds;
      if (!sec) return "–";
      const total = Object.values(sec).reduce((a, b) => a + b, 0);
      return total < 90 ? `${Math.round(total)} s` : `${Math.round(total / 60)} min`;
    },
    get rulesList() {
      const r = this.s?.study?.rules;
      if (!r) return [];
      return [
        ["Daily statistic", r.statistic === "00003" ? "mean" : r.statistic],
        ["Series", r.primary_only ? "each site's primary series" : "every series, averaged"],
        ["Provisional values", r.approval === "approved" ? "left out" : "kept"],
        [
          "Below the reporting limit",
          { keep: "kept as reported", half: "half the limit", drop: "left out" }[r.censored],
        ],
        ["Estimated values", r.estimated === "drop" ? "left out" : "kept"],
        [
          "Paired days needed for MI",
          r.min_paired_days_seasons_months
            ? `${r.min_paired_days} (seasons and months: ${r.min_paired_days_seasons_months})`
            : String(r.min_paired_days),
        ],
        ["A series that never changes", r.constant_series === "zero" ? "MI of 0" : "no result"],
      ];
    },
    downloadUrl(kind) {
      const id = this.s.id;
      if (kind === "table") {
        const q = new URLSearchParams({ period: this.period, response: this.tableResponse });
        return `/api/studies/${id}/export/table.csv?${q}`;
      }
      return `/api/studies/${id}/export/${kind}.csv`;
    },

    async startBuild(mode = "missing") {
      try {
        await api(`/api/studies/${this.s.id}/build?mode=${mode}`, { method: "POST" });
        await this.reload();
        // The rebuild buttons sit at the bottom; the progress shows at the top.
        this.$nextTick(() =>
          document.querySelector(".progress-card")?.scrollIntoView({ behavior: "smooth", block: "center" }),
        );
      } catch (e) {
        toast(e.message, "danger");
      }
    },

    async stop() {
      try {
        await api(`/api/jobs/${this.job.id}/cancel`, { method: "POST" });
        await this.reload();
      } catch (e) {
        toast(e.message, "danger");
      }
    },

    async duplicate() {
      try {
        const copy = await api(`/api/studies/${this.s.id}/duplicate`, { method: "POST" });
        location.hash = `#/study/${copy.id}/edit`;
      } catch (e) {
        toast(e.message, "danger");
      }
    },

    async remove() {
      const ok = await confirmDialog({
        title: `Delete “${this.s.name}”?`,
        body: "It moves to the trash folder (data/studies/.trash), so it can be recovered.",
        confirm: "Delete study",
        danger: true,
      });
      if (!ok) return;
      try {
        await api(`/api/studies/${this.s.id}`, { method: "DELETE" });
        toast(`Deleted “${this.s.name}”`);
        location.hash = "#/";
      } catch (e) {
        toast(e.message, "danger");
      }
    },

    ago,
    clock,
    count,
    date,
    plural,
  };
}
