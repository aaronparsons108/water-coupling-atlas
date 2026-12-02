// The study builder: choose variables, see the qualifying sites live, build.

import { api, rows } from "./api.js";
import { count, isoDate, joinLabels, plural, years } from "./format.js";
import { clearMap, drawSites, esc, onThemeChange } from "./map.js";
import { toast } from "./ui.js";

const RULES = {
  statistic: "00003",
  primary_only: true,
  approval: "any",
  censored: "keep",
  estimated: "keep",
  min_overlap_days: 0,
  min_paired_days: 30,
  min_paired_days_seasons_months: null,
  constant_series: "nan",
  study_site_number_rule: false,
};
const OVERLAP_LABELS = { 0: "Any", 30: "30 days", 365: "1 year", 1825: "5 years", 3650: "10 years" };
const LAG_CHOICES = [1, 7, 30];

function yearsAgo(n) {
  const d = new Date();
  d.setFullYear(d.getFullYear() - n);
  return isoDate(d);
}

function slug(text) {
  return (
    String(text)
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "")
      .replace(/^(\d)/, "v_$1")
      .slice(0, 28) || "variable"
  );
}

const mapEl = () => document.getElementById("builder-map");

function titleCase(s) {
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
}

export function builder() {
  return {
    // -- the definition --------------------------------------------------------------
    studyId: null,
    name: "",
    description: "",
    variables: [], // {key, label, codes, valid_range, info: {code: {...}}, plan}
    response: null,
    start: "2008-01-01",
    end: "",
    area: { scope: "conus", states: [], huc2: [] },
    site_groups: [],
    lags: [0],
    rules: { ...RULES },

    // -- reference data and screen state ---------------------------------------------
    ready: false,
    presets: [],
    options: null,
    health: null,
    search: { target: null, query: "", results: [], loading: false, active: -1 },
    found: null,
    loading: false,
    error: "",
    plan: null,
    planLoading: false,
    tab: "map",
    showAllStates: false,
    saving: false,
    seq: 0,
    timers: {},
    abort: null,
    off: null,

    async init() {
      const params = this.$store.route.params;
      try {
        const [presets, options, health] = await Promise.all([
          api("/api/variables/presets"),
          api("/api/discover/options"),
          api("/api/health"),
        ]);
        this.presets = presets.presets;
        this.options = options;
        this.health = health;
        if (params.id) {
          const s = await api(`/api/studies/${params.id}`);
          this.studyId = s.id;
          this.load(s.study);
        } else if (params.template) {
          const t = (await api("/api/studies/templates")).templates.find(
            (x) => x.id === params.template,
          );
          if (t) this.load(t.study);
        }
      } catch (e) {
        this.error = e.message;
      }
      this.ready = true;
      this.off = onThemeChange(() => this.draw());
      this.refresh(0);
    },

    destroy() {
      Object.values(this.timers).forEach(clearTimeout);
      this.abort?.abort();
      this.off?.();
      clearMap(mapEl());
    },

    load(study) {
      this.name = study.name;
      this.description = study.description || "";
      this.response = study.response;
      this.start = study.start || "";
      this.end = study.end || "";
      this.area = { scope: "conus", states: [], huc2: [], ...study.area };
      this.site_groups = [...(study.site_groups || [])];
      this.lags = [...(study.lags || [0])];
      this.rules = { ...RULES, ...study.rules };
      this.variables = study.variables.map((v) => ({
        key: v.key,
        label: v.label,
        codes: [...v.codes],
        valid_range: v.valid_range,
        info: {},
        plan: null,
      }));
      this.variables.forEach((v) => this.hydrate(v));
    },

    // Code names and site counts for a variable's chips, and its unit plan.
    async hydrate(v) {
      const preset = this.presets.find((p) => p.key === v.key);
      for (const c of preset?.codes || []) v.info[c.code] = c;
      await Promise.all(
        v.codes
          .filter((c) => !v.info[c])
          .map(async (c) => {
            try {
              v.info[c] = await api(`/api/parameters/${c}`);
            } catch {
              v.info[c] = { code: c, name: "", daily_sites: null };
            }
          }),
      );
      this.loadUnits(v);
    },

    async loadUnits(v) {
      if (!v.codes.length) return;
      try {
        v.plan = await api(`/api/variables/units?codes=${v.codes.join(",")}`);
      } catch {
        v.plan = null;
      }
    },

    // -- what the screen shows ---------------------------------------------------------
    get responseVar() {
      return this.variables.find((v) => v.key === this.response) || null;
    },
    get drivers() {
      return this.variables.filter((v) => v.key !== this.response);
    },
    get autoName() {
      if (!this.responseVar) return "New study";
      return joinLabels([this.responseVar.label, ...this.drivers.map((d) => d.label)]);
    },
    get unusedPresets() {
      const used = new Set(this.variables.map((v) => v.key));
      return this.presets.filter((p) => !used.has(p.key));
    },
    get whenChoices() {
      return [
        { label: "All records", start: "", end: "" },
        { label: "Since 2008", start: "2008-01-01", end: "" },
        { label: "Last 10 years", start: yearsAgo(10), end: "" },
        { label: "Last 5 years", start: yearsAgo(5), end: "" },
      ];
    },
    whenPressed(c) {
      return this.start === c.start && this.end === c.end;
    },
    setWhen(c) {
      this.start = c.start;
      this.end = c.end;
      this.changed();
    },

    facet(name, key) {
      return this.found?.facets?.[name]?.[key] ?? 0;
    },
    get regionChoices() {
      if (!this.options) return [];
      return this.options.huc2.filter(
        (r) => this.facet("huc2", r.key) > 0 || this.area.huc2.includes(r.key),
      );
    },
    get stateChoices() {
      if (!this.options) return [];
      const list = this.options.states
        .filter((s) => this.facet("state", s.key) > 0 || this.area.states.includes(s.key))
        .sort((a, b) => this.facet("state", b.key) - this.facet("state", a.key));
      return this.showAllStates ? list : list.slice(0, 12);
    },
    get moreStates() {
      if (!this.options) return 0;
      return Math.max(
        0,
        this.options.states.filter((s) => this.facet("state", s.key) > 0).length - 12,
      );
    },
    overlapLabel(step) {
      return OVERLAP_LABELS[step] ?? years(step);
    },
    get lagChoices() {
      return LAG_CHOICES;
    },

    toggle(list, value) {
      const i = list.indexOf(value);
      if (i >= 0) list.splice(i, 1);
      else list.push(value);
      this.changed();
    },

    toggleLag(lag) {
      this.lags = this.lags.includes(lag)
        ? this.lags.filter((x) => x !== lag)
        : [...this.lags, lag].sort((a, b) => a - b);
      this.changed();
    },

    get siteRows() {
      if (!this.found?.sites) return [];
      return rows(this.found.sites, ["site_number", "name", "state", "huc2", "overlap_days"])
        .slice(0, 300);
    },

    get blocker() {
      if (!this.responseVar) return "Choose what you want to explain.";
      if (!this.drivers.length) return "Add at least one thing that might explain it.";
      if (this.loading && !this.found) return "Counting sites…";
      if (this.found && this.found.count === 0) return "No site measures all of these yet.";
      return "";
    },

    get summary() {
      if (!this.found) return this.variables.length ? "Counting sites…" : "No variables yet";
      return `${plural(this.found.count, "site")} · ${this.autoName}`;
    },

    clear(list) {
      list.splice(0, list.length);
      this.changed();
    },

    get estimate() {
      if (!this.plan) return "";
      const requests =
        this.plan.requests === 0
          ? "everything already downloaded"
          : `≈ ${plural(this.plan.requests, "USGS request")}`;
      return `${requests} · about ${plural(this.plan.minutes, "minute")}`;
    },

    // -- choosing variables -------------------------------------------------------------
    variableFromPreset(p) {
      return {
        key: p.key,
        label: p.label,
        codes: p.codes.map((c) => c.code),
        valid_range: p.valid_range,
        info: Object.fromEntries(p.codes.map((c) => [c.code, c])),
        plan: null,
      };
    },

    uniqueKey(base) {
      let key = base;
      for (let i = 2; this.variables.some((v) => v.key === key); i++) key = `${base}_${i}`;
      return key;
    },

    addVariable(v, asResponse) {
      if (asResponse) {
        if (this.responseVar) this.variables = this.variables.filter((x) => x.key !== this.response);
        this.variables.unshift(v);
        this.response = v.key;
      } else {
        this.variables.push(v);
      }
      this.loadUnits(this.variables.find((x) => x.key === v.key));
      this.closeSearch();
      this.changed();
    },

    pickPreset(p, asResponse) {
      this.addVariable(this.variableFromPreset(p), asResponse);
    },

    pickParameter(hit) {
      const target = this.search.target;
      const existing = this.variables.find((v) => v.key === target);
      if (existing) {
        if (!existing.codes.includes(hit.code)) existing.codes.push(hit.code);
        existing.info[hit.code] = hit;
        this.loadUnits(existing);
        this.closeSearch();
        this.changed();
        return;
      }
      // A code that a ready-made variable covers gets that variable (its name, its range).
      const preset = this.presets.find(
        (p) => p.codes.some((c) => c.code === hit.code) && !this.variables.some((v) => v.key === p.key),
      );
      if (preset) {
        this.addVariable(this.variableFromPreset(preset), target === "response");
        return;
      }
      const label = titleCase(hit.matched_term) || hit.name;
      this.addVariable(
        {
          key: this.uniqueKey(slug(hit.matched_term || hit.name)),
          label,
          codes: [hit.code],
          valid_range: null,
          info: { [hit.code]: hit },
          plan: null,
        },
        target === "response",
      );
    },

    remove(key) {
      this.variables = this.variables.filter((v) => v.key !== key);
      if (this.response === key) this.response = null;
      this.changed();
    },

    makeResponse(key) {
      this.response = key;
      const v = this.variables.find((x) => x.key === key);
      this.variables = [v, ...this.variables.filter((x) => x.key !== key)];
      this.changed();
    },

    toggleCode(v, code) {
      if (v.codes.includes(code)) {
        if (v.codes.length === 1) {
          toast("A variable needs at least one code. Remove the variable instead.");
          return;
        }
        v.codes = v.codes.filter((c) => c !== code);
      } else {
        v.codes = [...v.codes, code];
      }
      this.loadUnits(v);
      this.changed();
    },

    codeLabel(v, code) {
      const info = v.info[code];
      return info?.name ? `${code} · ${info.name}` : code;
    },

    // -- parameter search -----------------------------------------------------------------
    openSearch(target) {
      this.search = { target, query: "", results: [], loading: false, active: -1 };
      this.$nextTick(() => document.querySelector(`[data-search="${target}"]`)?.focus());
    },

    closeSearch() {
      this.search = { target: null, query: "", results: [], loading: false, active: -1 };
    },

    typed() {
      clearTimeout(this.timers.search);
      const q = this.search.query.trim();
      if (!q) {
        this.search.results = [];
        return;
      }
      this.timers.search = setTimeout(async () => {
        this.search.loading = true;
        try {
          const r = await api(`/api/parameters?q=${encodeURIComponent(q)}&limit=12`);
          if (this.search.query.trim() === q) {
            this.search.results = r.results;
            this.search.active = r.results.length ? 0 : -1;
          }
        } catch (e) {
          toast(e.message, "danger");
        }
        this.search.loading = false;
      }, 180);
    },

    searchKey(event) {
      const n = this.search.results.length;
      if (event.key === "ArrowDown") {
        this.search.active = (this.search.active + 1) % Math.max(n, 1);
        event.preventDefault();
      } else if (event.key === "ArrowUp") {
        this.search.active = (this.search.active - 1 + n) % Math.max(n, 1);
        event.preventDefault();
      } else if (event.key === "Enter" && this.search.active >= 0) {
        this.pickParameter(this.search.results[this.search.active]);
        event.preventDefault();
      } else if (event.key === "Escape") {
        this.closeSearch();
      }
    },

    // -- the live count ------------------------------------------------------------------------
    definition() {
      return {
        name: (this.name || this.autoName).slice(0, 120),
        description: this.description,
        variables: this.variables.map((v) => ({
          key: v.key,
          label: v.label,
          codes: v.codes,
          valid_range: v.valid_range,
        })),
        response: this.response,
        start: this.start || null,
        end: this.end || null,
        area: this.area,
        site_groups: this.site_groups,
        lags: this.lags,
        rules: this.rules,
      };
    },

    changed() {
      this.plan = null;
      this.refresh();
    },

    refresh(delay = 350) {
      clearTimeout(this.timers.refresh);
      this.timers.refresh = setTimeout(() => this.discover(), delay);
    },

    async discover() {
      if (!this.variables.length) {
        this.found = null;
        clearMap(mapEl());
        return;
      }
      const seq = ++this.seq;
      this.abort?.abort();
      this.abort = new AbortController();
      this.loading = true;
      this.error = "";
      const d = this.definition();
      try {
        const found = await api("/api/discover", {
          method: "POST",
          signal: this.abort.signal,
          body: {
            variables: d.variables,
            start: d.start,
            end: d.end,
            statistic: d.rules.statistic,
            primary_only: d.rules.primary_only,
            area: d.area,
            site_groups: d.site_groups,
            min_overlap_days: d.rules.min_overlap_days,
            study_site_number_rule: d.rules.study_site_number_rule,
          },
        });
        if (seq !== this.seq) return;
        this.found = found;
        this.loading = false;
        this.$nextTick(() => this.draw());
        this.schedulePlan();
      } catch (e) {
        if (e.name === "AbortError" || seq !== this.seq) return;
        this.loading = false;
        this.error = e.message;
      }
    },

    draw() {
      const el = mapEl();
      if (this.tab !== "map" || !this.found || !el) return;
      const s = this.found.sites;
      drawSites(el, s, {
        label: (i) =>
          `<b>${esc(s.name[i])}</b><br>USGS ${esc(s.site_number[i])} · ${esc(s.state[i] || "")}` +
          `${s.huc2[i] ? ` · region ${esc(s.huc2[i])}` : ""}` +
          `<br>Records overlap ${years(s.overlap_days[i])}`,
      }).catch((e) => (this.error = e.message));
    },

    schedulePlan() {
      clearTimeout(this.timers.plan);
      if (this.blocker) return;
      this.timers.plan = setTimeout(async () => {
        const seq = this.seq;
        this.planLoading = true;
        try {
          const plan = await api("/api/plan", { method: "POST", body: this.definition() });
          if (seq === this.seq) this.plan = plan;
        } catch {
          /* the estimate is a nicety; building still works */
        }
        this.planLoading = false;
      }, 600);
    },

    showTab(tab) {
      this.tab = tab;
      if (tab === "map") this.$nextTick(() => this.draw());
    },

    // -- saving and building ---------------------------------------------------------------------
    async save(build = true) {
      if (this.blocker && build) return;
      this.saving = true;
      try {
        const body = this.definition();
        const study = this.studyId
          ? await api(`/api/studies/${this.studyId}`, { method: "PUT", body })
          : await api("/api/studies", { method: "POST", body });
        if (build) await api(`/api/studies/${study.id}/build`, { method: "POST" });
        else toast(`Saved “${study.name}”`);
        location.hash = `#/study/${study.id}`;
      } catch (e) {
        toast(e.message, "danger");
      }
      this.saving = false;
    },

    count,
    plural,
    years,
  };
}
