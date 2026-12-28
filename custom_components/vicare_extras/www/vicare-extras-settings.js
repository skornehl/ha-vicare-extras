/*
 * ViCare Extras settings: the page behind the integration, for administrators.
 *
 * It reads everything at once and stores only what was changed: the options with
 * the bar at the bottom, every tariff, bill and the entered months of a device
 * with their own button. The rules are those of the dialogs and actions, checked
 * by ViCare Extras; the texts come from translations/<language>.json.
 *
 * Every name and number that comes from Home Assistant is set as text, never as HTML.
 */
(() => {
  const PAGE_VERSION = "9";
  const DOMAIN = "vicare_extras";
  const INTEGRATION = `/config/integrations/integration/${DOMAIN}`;
  const TABS = ["overview", "gas", "electricity", "months", "more"];
  // Where unsaved changes wait when the page is taken away: Home Assistant does
  // that when nobody looks at it for a while, and puts another version there
  // after an update. That one has to find them, too.
  const KEPT = Symbol.for("vicare_extras.settings.kept");
  // Prices per kWh in the small unit of a currency, as on a bill.
  const MINOR = {
    EUR: "ct", CHF: "Rp.", GBP: "p", USD: "¢", CAD: "¢", AUD: "¢", NZD: "¢", DKK: "øre", NOK: "øre", SEK: "öre", PLN: "gr",
  };
  // Tariffs shown before "show all".
  const SHOWN = 4;
  // Days shown in a list of gaps.
  const GAPS = 5;
  // How long the page waits for the costs after something was stored.
  const READY_TRIES = 40;
  const OPTIONS = ["import_gas_statistics", "import_electricity_statistics", "calorific_value", "season_start", "allow_raw_commands"];

  /** Build an element. Children that are no elements are text. */
  function h(tag, props, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value === undefined || value === null || value === false) continue;
      if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else if (key === "class") node.className = value;
      else if (["value", "checked", "disabled"].includes(key)) node[key] = value;
      else node.setAttribute(key, value === true ? "" : String(value));
    }
    for (const child of children.flat(Infinity)) {
      if (child !== null && child !== undefined && child !== false) node.append(child);
    }
    return node;
  }

  const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  /**
   * A number as typed: "" is none, anything that is no number is wrong. With
   * `grouping`, for amounts that reach the thousands, the mark that is not the
   * decimal mark of the language groups thousands before exactly three digits
   * (4.500 in German). Elsewhere a single mark is a decimal mark: 13.457 ct.
   */
  function parse(text, decimal = ".", grouping = false) {
    const cleaned = String(text).trim().replace(/[\s\u00a0']/g, "");
    if (cleaned === "") return null;
    const other = decimal === "," ? "." : ",";
    let normal;
    if (cleaned.includes(",") && cleaned.includes(".")) {
      const mark = cleaned.lastIndexOf(",") > cleaned.lastIndexOf(".") ? "," : ".";
      normal = cleaned.split(mark === "," ? "." : ",").join("").replace(mark, ".");
    } else if (grouping && cleaned.includes(other) && /^-?[1-9]\d{0,2}([.,]\d{3})+$/.test(cleaned)) {
      normal = cleaned.split(other).join("");
    } else {
      normal = cleaned.replace(",", ".");
    }
    const value = Number(normal);
    return /^-?\d*\.?\d+$/.test(normal) && Number.isFinite(value) ? value : NaN;
  }

  /** Errors that are about a form as a whole, not one of its fields. */
  const WHOLE = new Set(["base", "months"]);

  /** Where the labels and help of a dialog come from: the options, or a tariff of gas or electricity. */
  const context = (draft) => ({ options: "options", electricity_tariff: "electricity_tariff" })[draft.kind] ?? "tariff";

  /** How often a bill check that could not be made is asked again by itself. */
  const RETRIES = 10;

  /** Answers of a check that only say ViCare Extras is loading: asked again when it is back. */
  const RETRY = new Set(["reloaded", "entry_not_loaded"]);

  /** Placeholders that are no amount, such as a version or the line of a table. */
  const AS_IS = new Set(["version", "line", "cell", "param", "params", "command", "commands", "device_id", "entry", "name", "text"]);

  /** Something that is stored, and what was changed of it on the page. */
  class Draft {
    constructor(kind, id, stored, revision) {
      this.kind = kind;
      this.id = id;
      this.stored = stored;
      this.revision = revision;
      this.draft = new Map();
      // What was typed and cannot be a value yet, by field.
      this.typed = new Map();
      this.errors = [];
      this.message = null;
      this.saving = false;
      this.asking = false;
      // The answer of a check, for bills and months
      this.check = null;
    }

    /** A draft that was kept, maybe by another version of the page. */
    static from(kept) {
      const draft = Object.assign(new Draft(), kept, { saving: false, asking: false, check: null });
      draft.draft = new Map(kept.draft);
      draft.typed = new Map(kept.typed);
      return draft;
    }

    get key() {
      return `${this.kind}:${this.id ?? "new"}`;
    }

    get isNew() {
      return this.id === null && this.kind !== "options";
    }

    get changes() {
      return this.draft.size;
    }

    get(name) {
      return this.draft.has(name) ? this.draft.get(name) : this.stored?.[name] ?? null;
    }

    set(name, value) {
      if (!this.isNew && same(value, this.stored?.[name] ?? null)) this.draft.delete(name);
      else this.draft.set(name, value);
      // What was wrong with it, and with the form as a whole, is to be seen again.
      this.errors = this.errors.filter((error) => error.setting !== name && !WHOLE.has(error.setting));
      this.message = null;
    }

    /** Take back what was typed for a field. */
    drop(name) {
      this.draft.delete(name);
      this.typed.delete(name);
      this.errors = this.errors.filter((error) => error.setting !== name);
    }

    discard() {
      this.draft.clear();
      this.typed.clear();
      this.errors = [];
      this.message = null;
      this.asking = false;
      this.check = null;
    }

    /** Take over what is stored now; what was changed here stays. Whether somebody else changed it. */
    rebase(stored, revision) {
      const theirs = this.revision !== undefined && this.revision !== revision;
      this.stored = stored;
      this.revision = revision;
      for (const [name, value] of [...this.draft]) {
        if (!this.isNew && same(value, stored?.[name] ?? null)) this.draft.delete(name);
      }
      return theirs;
    }
  }

  class ViCareExtrasSettings extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" });
      this._tab = "overview";
      // Rows that are unfolded, and texts that explain a setting.
      this._open = new Set();
      this._drafts = new Map();
      this._timers = new Map();
      this._warnBeforeLeaving = (event) => {
        if (this._unsaved()) event.preventDefault();
      };
      // A date that was being typed is left: now the page can follow.
      this.shadowRoot.addEventListener("focusout", (event) => {
        if (this._putOff && event.target?.type === "date") this._redrawSoon();
      });
    }

    _unsaved() {
      return [...this._drafts.values()].some((draft) => draft.changes) || Boolean(this._paste?.text);
    }

    connectedCallback() {
      window.addEventListener("beforeunload", this._warnBeforeLeaving);
      if (this._hass && !this._data) this._load();
    }

    disconnectedCallback() {
      window.removeEventListener("beforeunload", this._warnBeforeLeaving);
      clearTimeout(this._redraw);
      for (const timer of this._timers.values()) clearTimeout(timer);
      this._timers.clear();
      if (this._unsaved() && this._data) {
        window[KEPT] = {
          entry: this._data?.entry_id,
          drafts: [...this._drafts.values()].map((draft) => ({ ...draft, draft: [...draft.draft], typed: [...draft.typed] })),
          tab: this._tab,
          open: [...this._open],
          paste: this._paste,
        };
      }
      this._data = null;
    }

    set narrow(narrow) {
      this._narrow = narrow;
    }

    set hass(hass) {
      const before = this._hass;
      this._hass = hass;
      if (!before && this.isConnected) this._load();
    }

    // Reading and storing

    async _load() {
      try {
        const language = this._hass.locale?.language || this._hass.language || "en";
        const [texts, data] = await Promise.all([
          this._hass.callWS({ type: `${DOMAIN}/settings/texts`, language }),
          this._hass.callWS({ type: `${DOMAIN}/settings/get` }),
        ]);
        // Taken away in the meantime: what was kept is for the one that comes next.
        if (!this.isConnected) return;
        this._texts = texts;
        const left = window[KEPT];
        // Only for the same ViCare Extras: nothing goes over to one set up anew.
        if (left && left.entry === data.entry_id) {
          window[KEPT] = null;
          this._drafts = new Map(left.drafts.map((kept) => [`${kept.kind}:${kept.id ?? "new"}`, Draft.from(kept)]));
          this._tab = TABS.includes(left.tab) ? left.tab : this._tab;
          this._open = new Set(left.open);
          this._paste = left.paste;
        }
        this._accept(data);
        // A bill brought back is checked anew: its answer did not come along.
        if (left && left.entry === data.entry_id) {
          for (const draft of this._drafts.values()) if (draft.kind === "bill") this._checkBillSoon(draft);
        }
        if (!data.ready) this._waitForCosts();
      } catch (err) {
        this._broken = err?.message || String(err);
      }
      this._render();
    }

    /** Take over what is stored now, and keep what was entered. */
    _accept(data, ours = []) {
      if (!data.loaded) {
        // Loading again: what was shown and entered stays until it is back.
        this._data = this._data ? { ...this._data, loaded: false, ready: false } : data;
        return;
      }
      // The tariffs changed: where a bill would go may have changed with them.
      const moved = Boolean(this._data?.gas && data.gas && this._data.gas.revision !== data.gas.revision);
      this._data = data;
      for (const [key, draft] of this._drafts) {
        const now = this._storedOf(draft);
        if (!now) {
          this._drafts.delete(key);
          continue;
        }
        // A new one has nothing that somebody else could have changed.
        if (draft.rebase(now.stored, now.revision) && draft.changes && !draft.isNew && !ours.includes(key)) {
          draft.message = { text: this._t("conflict"), bad: true };
        }
        // Checked again, and an answer still on its way for the tariffs before is not taken;
        // also a check that could not be made, as while loading.
        if (draft.kind === "bill" && (moved || draft.check?.failed)) this._checkBillSoon(draft);
      }
    }

    /** The tab that is shown; the one chosen stays while ViCare Extras loads again. */
    get _shownTab() {
      return this._visible().includes(this._tab) ? this._tab : this._visible()[0];
    }

    /** What is stored of something on the page, and its revision; null if it is gone. */
    _storedOf({ kind, id }) {
      const gas = this._data.gas;
      if (kind === "options") return { stored: this._data.options, revision: this._data.revision };
      if (kind === "tariff") {
        if (id === null) return gas ? { stored: this._newTariff(), revision: gas.revision } : null;
        const tariff = gas?.tariffs.find((item) => item.id === id);
        return tariff ? { stored: this._shownTariff(tariff), revision: tariff.revision } : null;
      }
      if (kind === "electricity_tariff") {
        const electricity = this._data.electricity;
        // A new one starts with the price and the sensor of the latest one, as ViCare Extras stores it.
        const latest = electricity?.tariffs.at(-1)?.data;
        if (id === null) return electricity ? { stored: { valid_from: null, price: latest?.price ?? null, price_entity: latest?.price_entity ?? null }, revision: electricity.revision } : null;
        const tariff = electricity?.tariffs.find((item) => item.id === id);
        return tariff ? { stored: { valid_from: tariff.data.valid_from, price: tariff.data.price, price_entity: tariff.data.price_entity ?? null }, revision: tariff.revision } : null;
      }
      if (kind === "bill") {
        if (id === null) return gas ? { stored: { kwh: null, from: null, to: null }, revision: gas.revision } : null;
        const bill = gas?.bills.find((item) => item.key === id);
        return bill ? { stored: { kwh: bill.kwh, from: bill.from, to: bill.to }, revision: gas.revision } : null;
      }
      const device = gas?.devices.find((item) => item.id === id);
      if (kind === "import") return device ? { stored: {}, revision: device.revision } : null;
      return device ? { stored: this._entered(device), revision: device.revision } : null;
    }

    _draft(kind, id) {
      const key = `${kind}:${id ?? "new"}`;
      if (!this._drafts.has(key)) {
        const { stored, revision } = this._storedOf({ kind, id }) || {};
        this._drafts.set(key, new Draft(kind, id, stored, revision));
      }
      return this._drafts.get(key);
    }

    /** After storing, ViCare Extras loads again and works the costs out: ask until it has. */
    async _waitForCosts() {
      if (this._waiting) return;
      this._waiting = true;
      this._render();
      for (let i = 0; i < READY_TRIES && this.isConnected; i += 1) {
        await wait(i < 5 ? 400 : 1500);
        try {
          const data = await this._hass.callWS({ type: `${DOMAIN}/settings/get` });
          this._accept(data);
          if (data.ready) break;
        } catch {
          // Still loading.
        }
      }
      this._waiting = false;
      this._render();
    }

    /** Send something, and take over the answer; false if nothing was stored. */
    async _store(draft, message, ours = []) {
      if (draft.saving) return false;
      draft.saving = true;
      draft.message = null;
      this._render();
      let saved = false;
      try {
        const result = await this._hass.callWS(message);
        if (result.saved) {
          saved = true;
          this._savedHere = true;
          this._drafts.delete(draft.key);
          if (result.split) this._notice = { text: this._t("split_done", { date: this._date(result.split) }) };
          this._accept(result, ours);
          if (!result.ready) this._waitForCosts();
        } else {
          draft.errors = result.errors || [];
          draft.message = { text: this._t("not_saved"), bad: true };
        }
      } catch (err) {
        await this._failed(draft, err);
      }
      draft.saving = false;
      this._render();
      this._lookAt(draft);
      return saved;
    }

    /** Nothing was stored. If somebody else was faster, go on from there. */
    async _failed(draft, err) {
      const code = err?.code;
      if (code === "changed" || code === "not_found") {
        try {
          this._accept(await this._hass.callWS({ type: `${DOMAIN}/settings/get` }));
          draft.message = { text: this._t(code === "changed" ? "conflict" : "gone"), bad: true };
          return;
        } catch (error) {
          err = error;
        }
      }
      draft.message = { text: `${this._t("not_saved")} ${err?.message || err}`, bad: true };
    }

    /** Go to what is wrong: a form can be longer than the window. */
    _lookAt(draft) {
      if (!draft.message?.bad) return;
      const forms = [...this.shadowRoot.querySelectorAll(`[data-form="${CSS.escape(draft.key)}"]`)];
      const find = (selector) => forms.map((form) => form.querySelector(selector)).find(Boolean);
      const target = find('.wrong .control [aria-invalid="true"]') || find(".wrong .control input, .wrong .control select, .wrong .control textarea, .wrong .control button, td.wrong input") || find(".message.bad, .error");
      if (!target) return;
      target.focus({ preventScroll: true });
      target.scrollIntoView?.({ block: "center" });
    }

    // Texts and numbers

    _t(key, values) {
      const text = this._texts?.text[key] ?? `⟨${key}⟩`;
      return text.replace(/\{(\w+)\}/g, (found, name) => values?.[name] ?? found);
    }

    _n(key, n) {
      return this._t(n === 1 ? `${key}_one` : key, { n: this._number(n, 0) });
    }

    get _language() {
      return this._hass.locale?.language || this._hass.language || "en";
    }

    _number(value, digits = 1, at_most = digits) {
      return new Intl.NumberFormat(this._language, { minimumFractionDigits: digits, maximumFractionDigits: at_most }).format(value);
    }

    /** A number to type in: no grouping, at most six decimals. */
    _plain(value) {
      return new Intl.NumberFormat(this._language, { maximumFractionDigits: 6, useGrouping: false }).format(Number(value.toPrecision(12)));
    }

    get _decimal() {
      return new Intl.NumberFormat(this._language).formatToParts(1.5).find((part) => part.type === "decimal")?.value || ".";
    }

    _money(value) {
      if (value === null || value === undefined) return "–";
      try {
        return new Intl.NumberFormat(this._language, { style: "currency", currency: this._data.currency }).format(value);
      } catch {
        return `${this._number(value, 2)} ${this._data.currency}`;
      }
    }

    _date(iso) {
      if (!iso) return "";
      const [year, month, day] = iso.split("-").map(Number);
      return new Intl.DateTimeFormat(this._language, { day: "2-digit", month: "2-digit", year: "numeric", timeZone: "UTC" }).format(Date.UTC(year, month - 1, day));
    }

    /** Runs of days, at most three; today is today, it may only not be complete yet. */
    _days(runs) {
      const now = new Date();
      const today = [now.getFullYear(), now.getMonth() + 1, now.getDate()].map((n) => String(n).padStart(2, "0")).join("-");
      const day = (iso) => (iso === today ? this._t("today") : this._date(iso));
      const shown = runs.slice(0, 3).map(([first, last]) => (first === last ? day(first) : `${day(first)} – ${day(last)}`));
      return runs.length > 3 ? `${shown.join(", ")} …` : shown.join(", ");
    }

    _month(label, withYear = false) {
      const [year, month] = label.split("-").map(Number);
      return new Intl.DateTimeFormat(this._language, { month: "long", ...(withYear ? { year: "numeric" } : {}), timeZone: "UTC" }).format(Date.UTC(year, month - 1, 1));
    }

    /** The unit a price per kWh is typed in, and how many of it make one of the currency. */
    get _priceUnit() {
      const minor = MINOR[this._data.currency];
      return minor ? { unit: this._t("per_kwh", { unit: minor }), factor: 100 } : { unit: this._t("per_kwh", { unit: this._data.currency }), factor: 1 };
    }

    _price(value) {
      const { unit, factor } = this._priceUnit;
      return `${this._number(value * factor, factor === 100 ? 2 : 4, 4)} ${unit}`;
    }

    _errorText(error) {
      const texts = this._texts.error;
      const text = this._texts.text[`error_${error.error}`] ?? texts[error.error] ?? error.error;
      return text.replace(/\{(\w+)\}/g, (found, name) => (name in (error.placeholders || {}) ? this._local(name, error.placeholders[name]) : found));
    }

    /** Numbers and days that ViCare Extras puts into a text, as the page writes them. */
    _local(name, value) {
      const text = String(value);
      if (/^-?\d+(\.\d+)?$/.test(text) && !AS_IS.has(name)) {
        const digits = text.includes(".") ? text.split(".")[1].length : 0;
        return this._number(Number(text), digits, digits);
      }
      return text.replace(/\b(20\d\d-\d\d-\d\d)\b/g, (day) => this._date(day));
    }

    /** What a setting is called where it is: the options and a tariff can differ. */
    _label(draft, key) {
      return this._texts.label[context(draft)]?.[key] || this._t(key);
    }

    // Drawing

    _visible() {
      const { gas, electricity } = this._data || {};
      if (!gas && !electricity) return ["more"];
      const shown = { gas: Boolean(gas), months: Boolean(gas), electricity: Boolean(electricity) };
      return TABS.filter((tab) => shown[tab] ?? true);
    }

    _render() {
      const root = this.shadowRoot;
      if (root.activeElement?.type === "date" && this._data && this._texts) {
        // A date being typed: built again, its cursor would go back to its first part.
        // Until it is left only the buttons and the check of the forms follow.
        this._putOff = true;
        for (const draft of this._drafts.values()) this._refreshFoot(draft);
        return;
      }
      this._putOff = false;
      this.toggleAttribute("bare", this.getBoundingClientRect().top + window.scrollY < 1);
      const active = root.activeElement;
      const focus = active?.dataset?.focus;
      const selection = active && ["text", "textarea"].includes(active.type) ? [active.selectionStart, active.selectionEnd] : null;
      const scrolled = root.querySelector("nav")?.scrollLeft;
      root.replaceChildren(this._style(), ...(this._data && this._texts ? this._page() : [this._blank()]).filter(Boolean));
      if (scrolled) root.querySelector("nav").scrollLeft = scrolled;
      // While a form is saved nothing can be changed in it, so nothing typed is lost.
      for (const draft of this._drafts.values()) {
        if (draft.saving) root.querySelectorAll(`[data-form="${CSS.escape(draft.key)}"]`).forEach((form) => { form.inert = true; });
      }
      if (!focus) return;
      const again = root.querySelector(`[data-focus="${CSS.escape(focus)}"]`);
      if (!again) return;
      again.focus({ preventScroll: true });
      if (selection && again.setSelectionRange) again.setSelectionRange(...selection);
    }

    _blank() {
      return h("main", null, h("div", { class: "card" }, h("p", { role: this._broken ? "alert" : null }, this._broken ? `ViCare Extras: ${this._broken}` : "…")));
    }

    _page() {
      const tabs = this._visible();
      const shown = this._shownTab;
      const wrong = this._wrongTabs();
      const nav = h("nav", { role: "tablist", "aria-label": "ViCare Extras", onkeydown: (event) => this._arrow(event, tabs) },
        tabs.map((tab) => h("button", {
          role: "tab", id: `tab-${tab}`, "data-focus": `tab:${tab}`, "aria-selected": String(tab === shown), "aria-controls": "panel",
          tabindex: tab === shown ? "0" : "-1", class: wrong.includes(tab) ? "wrong" : "", onclick: () => this._go(tab),
        }, this._t(`tab_${tab}`))));
      return [
        h("header", null,
          this._narrow && h("button", { class: "icon", "aria-label": this._t("menu"), "data-focus": "menu", onclick: () => this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true })) }, "☰"),
          h("a", { class: "icon", href: INTEGRATION, "aria-label": this._t("back") }, "←"),
          h("h1", null, "ViCare Extras")),
        ...(this._data.page_version === PAGE_VERSION ? [] : [this._outdated()]),
        nav,
        h("main", { id: "panel", role: "tabpanel", "aria-labelledby": `tab-${shown}` },
          this._waiting && this._savedHere ? h("p", { class: "note", role: "status" }, this._t("working_out"))
            : this._data.loaded === false ? h("div", { class: "card note-card", role: "status" }, h("p", null, this._t("not_running")))
            : this._waiting && h("p", { class: "note", role: "status" }, this._t("busy")),
          this._notice && h("div", { class: "card note-card", role: "status" }, h("p", null, this._notice.text)),
          this[`_tab_${shown}`]()),
        this._optionsBar(),
      ];
    }

    /** The page and ViCare Extras are not the same version: reload, but not over unsaved changes. */
    _outdated() {
      const held = this._held && this._unsaved();
      return h("div", { class: "outdated" },
        h("p", null, this._t("outdated")),
        held && h("p", { role: "alert" }, this._t("save_first")),
        h("button", { class: "btn full", "data-focus": "reload", onclick: () => {
          this._held = this._unsaved();
          if (this._held) this._render();
          else this._reload();
        } }, this._t("reload")));
    }

    _reload() {
      window.location.reload();
    }

    _wrongTabs() {
      const tabs = new Set();
      for (const draft of this._drafts.values()) {
        if (!draft.errors.length && !draft.message?.bad) continue;
        tabs.add({ options: "more", tariff: "gas", electricity_tariff: "electricity", bill: "gas", months: "months", import: "months" }[draft.kind]);
      }
      return [...tabs];
    }

    _go(tab, open) {
      this._tab = tab;
      this._notice = null;
      if (open) this._open.add(open);
      this._render();
      window.scrollTo?.(0, 0);
    }

    _arrow(event, tabs) {
      const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
      if (!step) return;
      event.preventDefault();
      const tab = tabs[(tabs.indexOf(this._shownTab) + step + tabs.length) % tabs.length];
      this._go(tab);
      this.shadowRoot.querySelector(`#tab-${tab}`).focus();
    }

    _toggle(what) {
      if (!this._open.delete(what)) this._open.add(what);
      this._render();
    }

    _card(title, text, ...rows) {
      return h("div", { class: "card" }, title && h("h2", null, title), text && h("p", null, text), rows);
    }

    _row(icon, name, text, ...controls) {
      return h("div", { class: "row" },
        icon && h("div", { class: "ic", "aria-hidden": "true" }, icon),
        h("div", { class: "n" }, h("b", null, name), [text].flat().filter(Boolean).map((line) => h("span", null, line))),
        controls);
    }

    /** A setting with its label, what it does, and what is wrong with it. */
    /** The help of a field: that of its dialog, but the price in the unit it is typed in here. */
    _help(draft, name) {
      if (name === "price" && draft.kind !== "options") return this._t("help_price", { unit: this._priceUnit.unit });
      return this._texts.help[context(draft)]?.[name]?.replace(/\{currency\}/g, this._data.currency);
    }

    _field(draft, name, label, control, help = this._help(draft, name), also = []) {
      const id = `f-${draft.key}-${name}`;
      const error = draft.errors.find((other) => other.setting === name || also.includes(other.setting));
      const shown = this._open.has(`help:${id}`);
      const first = [control].flat(Infinity).find((node) => node instanceof Element);
      if (first && !first.hasAttribute("aria-label")) first.setAttribute("aria-labelledby", id);
      if (error?.setting === name) first?.setAttribute("aria-invalid", "true");
      return h("div", { class: `field${error ? " wrong" : ""}` },
        h("div", { class: "label" }, h("span", { id }, label),
          help && h("button", { class: "help", "aria-label": this._t("help", { name: label }), "aria-expanded": String(shown), "data-focus": `help:${id}`, onclick: () => this._toggle(`help:${id}`) }, "?")),
        h("div", { class: "control" }, control,
          error && h("div", { class: "error" }, this._errorText(error)),
          help && shown && h("div", { class: "explain" }, help)));
    }

    /** A number field; `factor` turns the stored value into the one that is typed. */
    _numberInput(draft, name, { factor = 1, unit = "", width = 92, grouping = false } = {}) {
      const value = draft.get(name);
      const typed = draft.typed.get(name);
      // Without grouping: what is shown has to be read back the same way.
      const shown = typed ?? (value === null || value === undefined ? "" : this._plain(value * factor));
      return [
        h("input", {
          type: "text", inputmode: "decimal", value: shown, style: `width:${width}px`, "data-focus": `${draft.key}:${name}`,
          oninput: (event) => {
            const entered = parse(event.target.value, this._decimal, grouping);
            draft.typed.set(name, event.target.value);
            if (Number.isNaN(entered)) {
              draft.errors = [...draft.errors.filter((error) => error.setting !== name), { setting: name, error: "invalid", local: true }];
              if (draft.kind === "bill") this._dropCheck(draft);
            } else {
              draft.set(name, entered === null ? null : Number((entered / factor).toPrecision(12)));
              this._changed(draft);
            }
            this._redrawSoon(draft);
          },
        }),
        unit && h("span", { class: "unit" }, unit),
      ];
    }

    _dateInput(draft, name) {
      return h("input", {
        type: "date", value: draft.get(name) || "", "data-focus": `${draft.key}:${name}`,
        "aria-invalid": draft.errors.some((error) => error.setting === name) ? "true" : null,
        onchange: (event) => {
          draft.set(name, event.target.value || null);
          this._changed(draft);
          this._render();
        },
      });
    }

    _switch(name, value, change, label) {
      return h("button", { class: "sw", role: "switch", "aria-checked": String(Boolean(value)), "aria-label": label, "data-focus": `switch:${name}`, onclick: () => { change(); this._render(); } });
    }

    /** One of a few: native radio buttons, so the arrow keys work. */
    _choice(draft, name, options, value) {
      return h("div", { class: "seg", role: "radiogroup" }, options.map(([option, label]) =>
        h("label", null,
          h("input", { type: "radio", name: `${draft.key}:${name}`, checked: option === value, "data-focus": `${draft.key}:${name}:${option}`, onchange: () => { draft.set(name, option); this._changed(draft); this._render(); } }),
          h("span", null, label))));
    }

    /** Redraw once typing stops; until then only the buttons of the form follow. */
    _redrawSoon(draft) {
      if (draft) this._refreshFoot(draft);
      clearTimeout(this._redraw);
      this._redraw = setTimeout(() => this._render(), 600);
    }

    _refreshFoot(draft) {
      const foot = this.shadowRoot.querySelector(`[data-foot="${CSS.escape(draft.key)}"]`);
      const args = this._feet?.get(draft.key);
      if (foot && args) foot.replaceWith(this._foot(draft, ...args));
      if (draft.kind === "bill") this.shadowRoot.querySelector(`[data-result="${CSS.escape(draft.key)}"]`)?.replaceWith(this._billResult(draft));
    }

    /** Something was changed: a bill is checked again while it is typed. */
    _changed(draft) {
      if (draft.kind === "bill") this._checkBillSoon(draft);
      // Converted by the bill: a calorific value typed before is not shown, so it is not sent.
      if (draft.kind === "tariff" && draft.get("conversion") !== "calorific") {
        for (const name of ["calorific_value", "z_number"]) draft.drop(name);
      }
    }

    /** The buttons of a form, with what is wrong and how many changes there are. */
    _foot(draft, save, options = {}) {
      const { create = false, remove = null } = options;
      (this._feet ||= new Map()).set(draft.key, [save, options]);
      const n = draft.changes;
      return h("div", { class: "foot", "data-foot": draft.key },
        remove && h("span", { class: "l" }, remove),
        draft.message && h("span", { class: `message${draft.message.bad ? " bad" : ""}`, role: draft.message.bad ? "alert" : "status", tabindex: "-1" }, draft.message.text),
        n > 0 && h("span", { class: "dim" }, this._n("changes", n)),
        (n > 0 || draft.isNew) && h("button", { class: "btn", "data-focus": `${draft.key}:discard`, onclick: () => { this._drafts.delete(draft.key); if (draft.isNew) this._open.delete(draft.key); this._render(); } }, this._t(draft.isNew ? "cancel" : "discard")),
        h("button", { class: "btn full", "data-focus": `${draft.key}:save`, disabled: draft.saving || !n || draft.errors.some((error) => error.local) || !this._checked(draft), onclick: save }, this._t(draft.saving ? "saving" : create ? "create" : "save")));
    }

    /** A bill is saved only after its check has said where it goes, for what is typed now. */
    _checked(draft) {
      return draft.kind !== "bill" || Boolean(draft.check && !draft.check.error && !draft.check.incomplete);
    }

    _ask(draft, question, yes, action) {
      if (!draft.asking) {
        return h("button", { class: "btn red", "data-focus": `${draft.key}:delete`, onclick: () => { draft.asking = true; this._render(); } }, yes);
      }
      return h("span", { class: "confirm", role: "alert" }, question,
        h("button", { class: "btn", "data-focus": `${draft.key}:keep`, onclick: () => { draft.asking = false; this._render(); } }, this._t("keep")),
        h("button", { class: "btn red full", "data-focus": `${draft.key}:delete-now`, onclick: action }, yes));
    }

    // Overview

    _tab_overview() {
      const { gas, electricity } = this._data;
      return [
        ...(gas ? this._costCards(gas, this._t("gas_costs"), "🔥") : []),
        // Without a tariff there is nothing to show; a gas boiler with auxiliary power has none.
        ...(electricity?.tariffs.length ? this._costCards(electricity, this._t("electricity_costs"), "⚡") : []),
        this._missingCard(),
      ];
    }

    /** The costs of each device of one kind of energy. */
    _costCards(kind, title, icon) {
      return kind.devices.map((device) => {
        const summary = device.summary;
        const quantity = (period) => period && `${this._number(period.quantity, 1)} ${device.unit}`;
        const split = (period) => period && period.hot_water > 0 ? this._t("split", { heating: this._money(period.heating), hot_water: this._money(period.hot_water) }) : null;
        const marks = (period) => period && [
          period.estimated_days ? this._n("estimated_days", period.estimated_days) : null,
          period.missing_days ? `${this._n("missing_days", period.missing_days)}: ${this._days(period.missing)}` : null,
        ].filter(Boolean).join(" · ");
        const row = (icon, key, label) => {
          const period = summary[key];
          return h("div", { class: "row" }, h("div", { class: "ic", "aria-hidden": "true" }, icon),
            h("div", { class: "n" }, h("b", null, label(period)), h("span", null, [quantity(period), split(period)].filter(Boolean).join(" · ") || this._t("nothing_known")), marks(period) && h("span", null, marks(period))),
            h("div", { class: "sum" }, period ? this._money(period.cost) : "–"));
        };
        return this._card(title, kind.devices.length > 1 ? device.name : null,
          row(icon, "previous_day", () => this._t("yesterday")),
          row("📅", "previous_month", (period) => (period ? this._month(period.period, true) : this._t("last_month"))),
          row("📈", "current_year", () => this._t("this_year")),
          row("🗓️", "previous_year", (period) => (period ? period.period : this._t("last_year"))));
      });
    }

    _missingCard() {
      const { gas, electricity } = this._data;
      const rows = gas ? this._missingGas(gas) : [];
      // Only for devices without gas: the auxiliary power of a gas boiler needs no tariff.
      const alone = electricity?.without_gas ?? [];
      if (electricity && !electricity.tariffs.length && alone.length) {
        const text = [gas && alone.join(", "), this._t("no_tariff_text")].filter(Boolean).join(" · ");
        rows.push(this._row(h("span", { class: "dot w" }), this._t("no_electricity_tariff"), text,
          h("button", { class: "btn", "data-focus": "add-electricity", onclick: () => this._go("electricity", "electricity_tariff:new") }, this._t("add"))));
      }
      if (!rows.length) rows.push(this._row(h("span", { class: "dot" }), this._t("all_known"), null));
      return this._card(this._t("missing"), null, rows);
    }

    _missingGas(gas) {
      const rows = [];
      if (!gas.tariffs.length) {
        rows.push(this._row(h("span", { class: "dot w" }), this._t("no_tariff"), this._t("no_tariff_text"),
          h("button", { class: "btn", "data-focus": "add-first", onclick: () => this._go("gas", "tariff:new") }, this._t("add"))));
      }
      const gaps = gas.tariffs.flatMap((tariff) => tariff.missing);
      for (const [first, last] of gaps.slice(0, GAPS)) {
        const days = Math.round((Date.parse(last) - Date.parse(first)) / 86400000) + 1;
        rows.push(this._row(h("span", { class: "dot w" }), this._t("gap", { from: this._date(first), to: this._date(last) }), this._n("gap_days", days),
          h("button", { class: "btn", "data-focus": `gap:${first}`, onclick: () => this._go("months") }, this._t("enter"))));
      }
      if (gaps.length > GAPS) rows.push(this._row(null, this._n("more_gaps", gaps.length - GAPS), null));
      const broken = gas.bills.filter((bill) => bill.gives_factor === false);
      for (const bill of broken) {
        rows.push(this._row(h("span", { class: "dot w" }), this._t("bill_no_factor", { from: this._date(bill.from), to: this._date(bill.to) }), this._t("bill_no_factor_text", { factor: this._number(bill.factor ?? 0, 3, 3) }),
          h("button", { class: "btn", "data-focus": `bill-look:${bill.key}`, onclick: () => this._go("gas", `bill:${bill.key}`) }, this._t("look"))));
      }
      if (gas.bills.length && !broken.length) rows.push(this._row(h("span", { class: "dot" }), this._t("bills_fine"), this._n("bills_fine_text", gas.bills.length)));
      return rows;
    }

    // Gas

    /** A tariff as the page shows it: with how it gets from m³ to kWh. */
    _shownTariff(tariff) {
      const data = tariff.data;
      return {
        valid_from: data.valid_from, price: data.price, standing_charge: data.standing_charge ?? null,
        conversion: data.bill ? "bill" : "calorific", calorific_value: data.calorific_value ?? null, z_number: data.z_number ?? null,
      };
    }

    /** A new tariff starts with the values of the latest one; the date is what differs. */
    _newTariff() {
      const latest = this._data.gas.tariffs.at(-1);
      return latest ? { ...this._shownTariff(latest), valid_from: null } : { valid_from: null, price: null, standing_charge: null, conversion: "calorific", calorific_value: null, z_number: null };
    }

    get _converts() {
      return this._data.gas.units.some((unit) => unit !== "kWh");
    }

    _tab_gas() {
      return [this._tariffsCard(), this._converts && this._billsCard()];
    }

    /** The tariffs of gas (`tariff`) or electricity (`electricity_tariff`). */
    _tariffsCard(kind = "tariff") {
      const source = kind === "tariff" ? this._data.gas : this._data.electricity;
      const tariffs = [...source.tariffs].reverse();
      const all = this._open.has(`${kind}s:all`);
      const shown = all ? tariffs : tariffs.slice(0, SHOWN);
      const hidden = tariffs.length - shown.length;
      const adding = this._open.has(`${kind}:new`);
      return this._card(this._t("tariffs"), this._t("tariffs_text"),
        adding && this._tariffForm(this._draft(kind, null)),
        shown.map((tariff) => this._tariffRow(tariff, kind)),
        hidden > 0 && h("div", { class: "row" }, h("div", { class: "n" }, h("span", null, this._n("older_tariffs", hidden), " ", this._t("back_to", { date: this._date(tariffs.at(-1).data.valid_from) }))),
          h("button", { class: "btn", "data-focus": `${kind}s:all`, onclick: () => this._toggle(`${kind}s:all`) }, this._t("show_all"))),
        !adding && h("div", { class: "row end" }, h("button", { class: "btn", "data-focus": `${kind}:add`, onclick: () => this._toggle(`${kind}:new`) }, `+ ${this._t("tariff_add")}`)));
    }

    _tariffRow(tariff, kind = "tariff") {
      const key = `${kind}:${tariff.id}`;
      const open = this._open.has(key);
      const data = tariff.data;
      const period = tariff.until ? `${this._date(data.valid_from)} – ${this._date(tariff.until)}` : this._t("since", { date: this._date(data.valid_from) });
      const sensor = data.price_entity && this._t("price_from", { sensor: this._sensorName(data.price_entity) });
      const prices = [sensor, sensor ? this._t("replacement", { price: this._price(data.price) }) : this._price(data.price), data.standing_charge ? this._t("per_year", { money: this._money(data.standing_charge) }) : null].filter(Boolean).join(" · ");
      const bill = tariff.bill && this._data.gas.bills.find((item) => item.key === tariff.bill);
      const factor = tariff.factor === null || tariff.factor === undefined ? null
        : bill ? this._t("factor_bill", { factor: this._number(tariff.factor, 3, 3), date: this._date(bill.to) })
        : this._converts ? this._t("factor_calorific", { factor: this._number(tariff.factor, 3, 3) }) : null;
      // The time it applies, not the days that are known of it.
      // Closed: how long it applied, in years only when they are whole (18 months stay 18 months).
      const months = tariff.until ? Math.max(Math.round((Date.parse(tariff.until) - Date.parse(data.valid_from) + 86400000) / 86400000 / 30.44), 1) : 0;
      const when = tariff.until ? (months % 12 === 0 ? this._n("years", months / 12) : this._n("months_n", months)) : this._t("so_far");
      const draft = this._drafts.get(key);
      return [
        h("div", { class: "row" },
          h("button", { class: "head", "aria-expanded": String(open), "data-focus": key, onclick: () => this._toggle(key) },
            h("div", { class: "n" }, h("b", null, period), h("span", null, prices), factor && h("span", null, factor),
              tariff.missing?.length > 0 && h("span", { class: "badge bad" }, this._t("tariff_gaps")),
              draft?.changes > 0 && h("span", { class: "badge" }, this._t("unsaved"))),
            h("div", { class: "sum" }, this._money(tariff.cost), h("small", null, tariff.cost === null ? "" : when)),
            h("span", { class: "chev", "aria-hidden": "true" }, open ? "▴" : "▾"))),
        open && this._tariffForm(this._draft(kind, tariff.id)),
      ];
    }

    _tariffForm(draft) {
      if (draft.kind === "electricity_tariff") return this._electricityTariffForm(draft);
      const { unit, factor } = this._priceUnit;
      const conversion = draft.get("conversion");
      const bills = this._data.gas.bills;
      const fields = [
        this._field(draft, "valid_from", this._label(draft, "valid_from"), this._dateInput(draft, "valid_from")),
        this._field(draft, "price", this._label(draft, "price"), this._numberInput(draft, "price", { factor, unit })),
        this._field(draft, "standing_charge", this._label(draft, "standing_charge"), this._numberInput(draft, "standing_charge", { unit: this._t("per_year_unit", { currency: this._data.currency }) })),
      ];
      if (this._converts) {
        fields.push(this._field(draft, "conversion", this._t("conversion"),
          [this._choice(draft, "conversion", [["bill", this._t("by_bill")], ["calorific", this._t("by_calorific")]], conversion),
            conversion === "bill" && h("div", { class: "explain" }, bills.length ? this._t("by_bill_text") : this._t("no_bill_yet"))], null));
        if (conversion === "calorific") {
          fields.push(this._field(draft, "calorific_value", this._label(draft, "calorific_value"), this._numberInput(draft, "calorific_value", { unit: "kWh/m³" })));
          fields.push(this._field(draft, "z_number", this._label(draft, "z_number"), this._numberInput(draft, "z_number")));
        }
      }
      const oldest = this._data.gas.tariffs[0]?.id === draft.id;
      const remove = draft.isNew ? null : this._ask(draft, this._t(oldest ? "delete_tariff_first_text" : "delete_tariff_text"), this._t("delete_tariff"), () => this._deleteTariff(draft));
      return h("div", { class: "sub", "data-form": draft.key }, fields,
        draft.errors.filter((error) => error.setting === "base").map((error) => h("div", { class: "error" }, this._errorText(error))),
        this._foot(draft, () => this._saveTariff(draft), { create: draft.isNew, remove }));
    }

    /** One price per kWh, as in the dialog of an electricity tariff. */
    _electricityTariffForm(draft) {
      const { unit, factor } = this._priceUnit;
      const oldest = this._data.electricity.tariffs[0]?.id === draft.id;
      const remove = draft.isNew ? null : this._ask(draft, this._t(oldest ? "delete_tariff_first_text" : "delete_tariff_text"), this._t("delete_tariff"), () => this._deleteTariff(draft));
      return h("div", { class: "sub", "data-form": draft.key },
        this._field(draft, "valid_from", this._label(draft, "valid_from"), this._dateInput(draft, "valid_from")),
        this._field(draft, "price", this._label(draft, "price"), this._numberInput(draft, "price", { factor, unit })),
        this._field(draft, "price_entity", this._label(draft, "price_entity"), this._sensorSelect(draft, "price_entity")),
        draft.errors.filter((error) => error.setting === "base").map((error) => h("div", { class: "error" }, this._errorText(error))),
        this._foot(draft, () => this._saveTariff(draft), { create: draft.isNew, remove }));
    }

    _sensorName(id) {
      return (this._data.electricity.price_sensors || []).find((sensor) => sensor.id === id)?.name || id;
    }

    /** The sensors that show a price in the currency; none is a fixed price. */
    _sensorSelect(draft, name) {
      const value = draft.get(name) || "";
      const sensors = this._data.electricity.price_sensors || [];
      const select = h("select", {
        "data-focus": `${draft.key}:${name}`,
        "aria-invalid": draft.errors.some((error) => error.setting === name) ? "true" : null,
        onchange: (event) => {
          draft.set(name, event.target.value || null);
          this._changed(draft);
          this._render();
        },
      },
        h("option", { value: "" }, this._t("fixed_price")),
        sensors.map((sensor) => h("option", { value: sensor.id }, sensor.name === sensor.id ? sensor.id : `${sensor.name} (${sensor.id})`)),
        value && !sensors.some((sensor) => sensor.id === value) && h("option", { value }, value));
      select.value = value;
      return select;
    }

    /** The month a heating season starts with. Not January: that is the calendar year. */
    _seasonSelect(draft, name) {
      const select = h("select", {
        "data-focus": `${draft.key}:${name}`,
        onchange: (event) => {
          draft.set(name, event.target.value ? Number(event.target.value) : null);
          this._render();
        },
      },
        h("option", { value: "" }, this._t("no_season")),
        Array.from({ length: 11 }, (_, index) => h("option", { value: index + 2 }, this._month(`2000-${index + 2}`))));
      select.value = draft.get(name) ?? "";
      return select;
    }

    /** The meters of the heat pumps, to read: they are changed in the dialog of ViCare Extras. */
    _metersCard() {
      const meters = this._data.electricity.meters || [];
      if (!meters.length) return null;
      return this._card(this._t("meters"), this._t("meters_text"),
        meters.map((meter) => this._row("⚡", meter.device, [
          [meter.meter, meter.rod_in_meter && this._t("meter_rod_in")].filter(Boolean).join(" · "),
          meter.rod_meter && this._t("meter_rod", { sensor: meter.rod_meter }),
          this._t("since", { date: this._date(meter.since) }),
        ])));
    }

    _tab_electricity() {
      return [this._tariffsCard("electricity_tariff"), this._metersCard()];
    }

    async _saveTariff(draft) {
      const changes = Object.fromEntries(draft.draft);
      // A new one says its kind; a stored one has it.
      const kind = draft.kind === "electricity_tariff" ? { kind: "electricity" } : {};
      const message = { type: `${DOMAIN}/settings/save_tariff`, revision: draft.revision, changes, ...(draft.isNew ? kind : { tariff: draft.id }) };
      if (await this._store(draft, message) && draft.isNew) this._open.delete(draft.key);
    }

    async _deleteTariff(draft) {
      await this._store(draft, { type: `${DOMAIN}/settings/delete_tariff`, tariff: draft.id, revision: draft.revision });
    }

    _billsCard() {
      const gas = this._data.gas;
      const adding = this._open.has("bill:new");
      return this._card(this._t("bills"), this._t("bills_text"),
        adding ? this._billForm(this._draft("bill", null)) : h("div", { class: "row end" }, h("button", { class: "btn", "data-focus": "bill:add", disabled: !gas.tariffs.length, onclick: () => this._toggle("bill:new") }, `+ ${this._t("bill_add")}`)),
        gas.bills.map((bill) => {
          const key = `bill:${bill.key}`;
          const open = this._open.has(key);
          const text = [`${this._number(bill.kwh, 0)} kWh`, bill.factor ? this._t("factor", { factor: this._number(bill.factor, 3, 3) }) : null, this._n("tariffs_n", bill.tariffs.length)].filter(Boolean).join(" · ");
          return [
            h("div", { class: "row" },
              h("div", { class: "ic", "aria-hidden": "true" }, "🧾"),
              h("div", { class: "n" }, h("b", null, `${this._date(bill.from)} – ${this._date(bill.to)}`), h("span", null, text),
                bill.gives_factor === false && h("span", { class: "badge bad" }, this._t("no_factor_now"))),
              h("button", { class: "btn", "aria-expanded": String(open), "data-focus": key, onclick: () => this._toggle(key) }, this._t(open ? "close" : "change"))),
            open && this._billForm(this._draft("bill", bill.key)),
          ];
        }));
    }

    _billForm(draft) {
      const fields = [
        this._field(draft, "from", this._t("period"), [this._dateInput(draft, "from"), h("span", { class: "dim" }, this._t("until")), this._dateInput(draft, "to")], undefined, ["to"]),
        this._field(draft, "kwh", this._label(draft, "kwh"), this._numberInput(draft, "kwh", { unit: "kWh", width: 110, grouping: true })),
        h("div", { class: "field" }, h("div", { class: "label" }), h("div", { class: "control" }, this._billResult(draft))),
      ];
      const remove = draft.isNew ? null : this._ask(draft, this._deleteBillText(draft.id), this._t("delete_bill"), () => this._deleteBill(draft));
      return h("div", { class: "sub", "data-form": draft.key }, fields,
        draft.errors.filter((error) => error.setting === "base").map((error) => h("div", { class: "error", role: "alert" }, this._errorText(error))),
        this._foot(draft, () => this._saveBill(draft), { create: draft.isNew, remove }));
    }

    /** What the check says while a bill is typed; its place is kept, so nothing jumps. */
    _billResult(draft) {
      const check = draft.check;
      const result = { "data-result": draft.key };
      if (!check && !draft.isNew && !draft.asked) {
        // A stored bill shows what it is now: the same check, with the bill in place of itself.
        draft.asked = true;
        this._checkBillSoon(draft, 0);
      }
      // Checked again: the last answer keeps its place, dimmed, so nothing jumps.
      const shown = check ?? (draft.lastCheck && !draft.lastCheck.incomplete ? draft.lastCheck : null);
      const busy = !check && shown ? [h("span", { class: "busy" }, this._t("checking"))] : [];
      const state = busy.length ? { "aria-busy": "true", role: "status" } : { role: "status" };
      if (!shown || shown.incomplete) return h("div", { ...result, class: "res empty" }, this._t(check?.incomplete || (!draft.changes && draft.isNew) ? "bill_enter" : "checking"));
      if (shown.error) return h("div", { ...result, ...state, class: `res bad${busy.length ? " stale" : ""}` }, busy, this._errorText({ error: shown.error, placeholders: shown.placeholders }));
      const lines = [
        h("b", null, this._t("bill_factor", {
          kwh: this._number(Number(shown.kwh ?? draft.get("kwh")), 0), gas: this._number(shown.quantity, 1), factor: this._number(shown.factor, 3, 3),
        })),
        h("span", null, this._t("bill_estimated", { estimated: this._number(shown.estimated_days, 0), days: this._number(shown.days, 0) })),
        shown.tariffs?.length ? h("span", null, this._t("bill_tariffs", { dates: shown.tariffs.map((date) => this._date(date)).join(", ") })) : null,
        shown.split ? h("span", { class: "attention" }, this._t("bill_split", { date: this._date(shown.split) })) : null,
      ];
      return h("div", { ...result, ...state, class: `res${busy.length ? " stale" : ""}` }, busy, lines);
    }

    /** What was checked no longer holds: a later answer is not taken. */
    _dropCheck(draft) {
      clearTimeout(this._timers.get(draft.key));
      this._timers.delete(draft.key);
      draft.asks = (draft.asks || 0) + 1;
      draft.check = { incomplete: true };
    }

    _checkBillSoon(draft, delay = 400, again = false) {
      clearTimeout(this._timers.get(draft.key));
      this._timers.delete(draft.key);
      draft.retries = again ? (draft.retries || 0) + 1 : 0;
      const asked = draft.asks = (draft.asks || 0) + 1;
      const bill = { kwh: draft.get("kwh"), from: draft.get("from"), to: draft.get("to") };
      if (bill.kwh === null || !bill.from || !bill.to) {
        draft.check = { incomplete: true };
        return;
      }
      draft.check = null;
      this._timers.set(draft.key, setTimeout(async () => {
        this._timers.delete(draft.key);
        let check;
        try {
          const answer = await this._hass.callWS({ type: `${DOMAIN}/settings/check_bill`, bill, ...(draft.isNew ? {} : { replaces: draft.id }) });
          check = answer.errors ? { error: answer.errors[0].error, placeholders: answer.errors[0].placeholders } : answer;
          // Not running, or loading again: that passes.
          if (RETRY.has(check.error)) check.failed = true;
        } catch (err) {
          // Asked again when ViCare Extras answers again.
          check = { error: err?.message || String(err), failed: true };
        }
        // Only the newest, and only if nothing was typed in the meantime.
        if (draft.asks !== asked || !same(bill, { kwh: draft.get("kwh"), from: draft.get("from"), to: draft.get("to") })) return;
        // ViCare Extras loading again, most likely: asked again in a moment, a few times.
        if (check.failed && draft.retries < RETRIES) {
          this._checkBillSoon(draft, 1500, true);
          this._render();
          return;
        }
        draft.check = { ...check, kwh: bill.kwh };
        draft.lastCheck = draft.check;
        this._render();
      }, delay));
    }

    /** What its tariffs take instead, said before deleting. */
    _deleteBillText(key) {
      const after = this._data.gas.bills.find((bill) => bill.key === key)?.if_deleted;
      if (!after) return this._t("delete_bill_text");
      if (after.refused.length) return this._errorText({ error: "bill_needed", placeholders: { tariffs: after.refused.join(", ") } });
      if (!after.others.length) return this._t("delete_bill_text");
      // One sentence per bill, with all the tariffs that take it.
      const byBill = new Map();
      for (const other of after.others) {
        const bill = `${other.from}/${other.to}`;
        if (!byBill.has(bill)) byBill.set(bill, { ...other, tariffs: [] });
        byBill.get(bill).tariffs.push(other.tariff);
      }
      const list = new Intl.ListFormat(this._language, { type: "conjunction" });
      const each = [...byBill.values()].map((bill) => bill.tariffs.length === 1
        ? this._t("delete_bill_each", { date: this._date(bill.tariffs[0]), from: this._date(bill.from), to: this._date(bill.to) })
        : this._t("delete_bill_each_n", { dates: list.format(bill.tariffs.map((day) => this._date(day))), from: this._date(bill.from), to: this._date(bill.to) }));
      return `${each.join(" ")} ${this._t("delete_bill_ask")}`;
    }

    async _saveBill(draft) {
      const bill = { kwh: draft.get("kwh"), from: draft.get("from"), to: draft.get("to") };
      const message = { type: `${DOMAIN}/settings/save_bill`, revision: draft.revision, bill, ...(draft.isNew ? {} : { replaces: draft.id }) };
      if (await this._store(draft, message)) this._open.delete(draft.key);
    }

    async _deleteBill(draft) {
      if (await this._store(draft, { type: `${DOMAIN}/settings/delete_bill`, revision: draft.revision, bill: draft.id })) this._open.delete(draft.key);
    }

    // Old months

    get _device() {
      const devices = this._data.gas.devices;
      return devices.find((device) => device.id === this._deviceId) || devices[0];
    }

    /** The months entered for a device, as the page edits them: "2021-08:heating" -> value. */
    _entered(device) {
      const out = {};
      for (const year of device.years) {
        for (const month of year.months) {
          for (const circuit of ["heating", "hot_water"]) {
            if (month[circuit]?.entered !== null && month[circuit]?.entered !== undefined) out[`${month.month}:${circuit}`] = month[circuit].entered;
          }
        }
      }
      return out;
    }

    _tab_months() {
      const devices = this._data.gas.devices;
      if (!devices.length) return [this._card(this._t("months"), this._t("no_device_yet"))];
      return [
        devices.length > 1 && h("div", { class: "card" }, h("div", { class: "row top" }, h("div", { class: "n" }, h("b", null, this._t("device"))),
          (() => {
            const select = h("select", { "data-focus": "device", "aria-label": this._t("device"), onchange: (event) => {
              this._deviceId = event.target.value;
              // A check was for the device before.
              if (this._paste) this._paste.check = null;
              this._render();
            } },
              devices.map((device) => h("option", { value: device.id }, device.name)));
            select.value = this._device.id;
            return select;
          })())),
        this._pasteCard(),
        this._knownCard(),
      ];
    }

    _pasteCard() {
      const paste = this._paste || (this._paste = { text: "", table: null, check: null, busy: false, reading: 0 });
      const device = this._device;
      const draft = this._draft("import", device.id);
      const table = paste.table;
      const area = h("textarea", {
        rows: 5, "data-focus": "paste", "aria-label": this._t("paste_title"), placeholder: "2021-08\t12,4\t31,6", value: paste.text,
        oninput: (event) => {
          paste.text = event.target.value;
          // What was read and checked was another text.
          paste.check = null;
          const reading = paste.reading = (paste.reading || 0) + 1;
          clearTimeout(this._timers.get("paste"));
          this._timers.set("paste", setTimeout(async () => {
            let read = null;
            try {
              read = paste.text.trim() ? await this._hass.callWS({ type: `${DOMAIN}/settings/read_table`, text: paste.text }) : null;
            } catch (err) {
              read = { months: [], problems: [], error: err?.message || String(err) };
            }
            if (paste.reading !== reading || this._paste !== paste) return;
            paste.table = read;
            paste.reading = 0;
            this._render();
          }, 300));
          this._redrawSoon();
        },
      });
      const found = table ? this._n("months_found", table.months.length) : "";
      const problems = (table?.problems || []).slice(0, 5).map((problem) =>
        h("div", { class: "error" }, this._t("table_problem", { line: problem.line, text: this._t(problem.error, { cell: problem.cell }) })));
      return this._card(this._t("paste_title"), this._t("paste_text"),
        h("div", { class: "form", "data-form": draft.key }, area,
          h("div", { class: "foot" },
            h("span", { class: "l dim" }, found),
            h("button", { class: "btn full", "data-focus": "paste:check", disabled: paste.busy || paste.reading || !table?.months.length, onclick: () => this._checkMonths() }, this._t("check"))),
          table?.error && h("div", { class: "error", role: "alert" }, this._errorText({ error: table.error })),
          problems,
          paste.check?.device === device.id && this._checkResult(paste, draft)));
    }

    /** The check is of these months for this device; an answer for anything else is not taken. */
    async _checkMonths() {
      const paste = this._paste;
      if (!paste || paste.reading || !paste.table?.months.length) return;
      const asked = { device: this._device.id, months: paste.table.months, text: paste.text };
      paste.busy = true;
      paste.asked = asked;
      this._render();
      let check;
      try {
        check = await this._hass.callWS({ type: `${DOMAIN}/settings/check_months`, device_id: asked.device, months: asked.months });
      } catch (err) {
        check = { errors: [{ error: err?.message || String(err) }] };
      }
      paste.busy = false;
      if (this._paste === paste && paste.asked === asked && paste.text === asked.text && this._device.id === asked.device) {
        paste.check = { ...check, device: asked.device, entered: asked.months };
      }
      this._render();
    }

    _checkResult(paste, draft) {
      const check = paste.check;
      const errors = [...draft.errors, ...(check.errors || [])];
      const shown = errors.map((error) => h("div", { class: "row" }, h("span", { class: "dot w" }), h("div", { class: "n error", role: "alert" }, this._errorText(error))));
      if (check.errors) return shown;
      const counts = { whole_month: 0, missing_days: 0, not_needed: 0 };
      for (const month of check.months) {
        const uses = ["heating", "hot_water"].map((circuit) => month[circuit]?.use).filter(Boolean);
        counts[uses.includes("whole_month") ? "whole_month" : uses.includes("missing_days") ? "missing_days" : "not_needed"] += 1;
      }
      return [
        this._row(h("span", { class: "dot" }), this._n("months_checked", check.months.length),
          this._t("months_use", { whole: counts.whole_month, rest: counts.missing_days, known: counts.not_needed })),
        ...check.differences.map((difference) => this._row(h("span", { class: "dot w" }),
          this._t("difference", { month: this._month(difference.month, true), circuit: this._t(difference.circuit), difference: this._number(difference.difference, 1) }),
          this._t(difference.viessmann !== null ? "difference_viessmann" : "difference_measured", {
            value: this._number(difference.value, 1), known: this._number(difference.viessmann ?? difference.measured, 1),
          }))),
        ...shown,
        draft.message && h("div", { class: `message${draft.message.bad ? " bad" : ""}`, role: draft.message.bad ? "alert" : "status" }, draft.message.text),
        h("div", { class: "row end" },
          h("button", { class: "btn", "data-focus": "paste:discard", onclick: () => { this._paste = null; this._drafts.delete(draft.key); this._render(); } }, this._t("discard")),
          h("button", { class: "btn full", "data-focus": "paste:save", disabled: paste.busy || draft.saving, onclick: () => this._enterPasted(draft) }, this._t("enter_months"))),
      ];
    }

    /** Exactly the months that were checked, for the device they were checked for. */
    async _enterPasted(draft) {
      const paste = this._paste;
      const check = paste?.check;
      if (!check || check.errors || check.device !== draft.id) return;
      paste.busy = true;
      const message = { type: `${DOMAIN}/settings/save_months`, device_id: check.device, revision: draft.revision, months: check.entered, removed: {} };
      // The months typed into the table of the same device stay as they are.
      const saved = await this._store(draft, message, [`months:${check.device}`]);
      paste.busy = false;
      if (saved && this._paste === paste) this._paste = null;
      this._render();
    }

    /** What was changed in the table of known months, as it is when Save is pressed. */
    async _saveKnown(draft) {
      const removed = {};
      const months = {};
      for (const [cell, value] of draft.draft) {
        const [month, circuit] = cell.split(":");
        if (value === null) (removed[month] ||= []).push(circuit);
        else (months[month] ||= { month })[circuit] = value;
      }
      const message = { type: `${DOMAIN}/settings/save_months`, device_id: draft.id, revision: draft.revision, months: Object.values(months), removed };
      await this._store(draft, message);
    }

    _knownCard() {
      const device = this._device;
      const draft = this._draft("months", device.id);
      const unit = device.unit;
      const years = device.years.map((year) => {
        const key = `year:${device.id}:${year.year}`;
        const open = this._open.has(key);
        // What the device counts: its total, or heating and hot water; never both.
        const counted = device.total ? ["total"] : ["heating", "hot_water"];
        const known = (values) => values.filter((value) => value !== null && value !== undefined);
        const sums = known(counted.map((circuit) => year[circuit]));
        const viessmann = known(counted.map((circuit) => year.viessmann[circuit]));
        const text = [
          sums.length ? `${this._number(sums.reduce((a, b) => a + b, 0), 1)} ${unit}` : null,
          viessmann.length ? this._t("viessmann_year", { value: this._number(viessmann.reduce((a, b) => a + b, 0), 1) }) : null,
        ].filter(Boolean).join(" · ");
        return [
          h("div", { class: `row${this._yearWrong(draft, year) ? " wrong" : ""}` },
            h("button", { class: "head", "aria-expanded": String(open), "data-focus": key, onclick: () => this._toggle(key) },
              h("div", { class: "n" }, h("b", null, year.year), h("span", null, text)),
              year.missing_days > 0 && h("span", { class: "badge bad" }, this._n("missing_days", year.missing_days)),
              h("span", { class: "chev", "aria-hidden": "true" }, open ? "▴" : "▾"))),
          open && this._monthsTable(device, draft, year),
        ];
      });
      // Errors of the whole table, or of a month that is not unfolded, are said below it.
      const general = draft.errors.filter((error) => !this._cellOf(draft, error));
      return this._card(this._t("known_months"), this._t("known_months_text", { unit }),
        h("div", { "data-form": draft.key }, years,
          general.map((error) => h("div", { class: "error", role: "alert" }, this._errorText(error))),
          draft.changes > 0 || draft.message ? this._foot(draft, () => this._saveKnown(draft)) : null));
    }

    /** The cell an error belongs to, if it is shown: a typed one, or a month ViCare Extras names. */
    _cellOf(draft, error) {
      const [month] = (error.setting || "").split(":");
      const named = /^\d{4}-\d\d$/.test(month) ? month : error.placeholders?.month;
      if (!named) return null;
      return this._open.has(`year:${draft.id}:${named.slice(0, 4)}`) ? named : null;
    }

    _yearWrong(draft, year) {
      return draft.errors.some((error) => {
        const [month] = (error.setting || "").split(":");
        return (/^\d{4}-\d\d$/.test(month) ? month : error.placeholders?.month || "").startsWith(year.year);
      });
    }

    _monthsTable(device, draft, year) {
      const circuits = ["heating", "hot_water", ...(device.total ? ["total"] : [])];
      return h("div", { class: "wide" }, h("table", null,
        h("tr", null, h("th", null, this._t("month")), circuits.map((circuit) => h("th", null, this._t(circuit)))),
        year.months.map((month) => h("tr", null,
          (() => {
            // What ViCare Extras says about the month as a whole is said at its name.
            const errors = draft.errors.filter((error) => !error.setting?.includes(":") && this._cellOf(draft, error) === month.month);
            return h("td", { class: errors.length ? "wrong" : "" }, this._month(month.month), month.missing_days > 0 && h("span", { class: "badge bad" }, this._n("missing_days", month.missing_days)),
              errors.map((error) => h("div", { class: "error", role: "alert" }, this._errorText(error))));
          })(),
          circuits.map((circuit) => {
            const cell = month[circuit] || {};
            const value = cell.value === null || cell.value === undefined ? "–" : this._number(cell.value, 1);
            const badge = cell.source && h("span", { class: "badge" }, this._t(`source_${cell.source}`));
            if (cell.entered === null || cell.entered === undefined || circuit === "total") return h("td", null, value, badge);
            const name = `${month.month}:${circuit}`;
            const gone = draft.draft.has(name) && draft.get(name) === null && !draft.typed.has(name);
            const error = draft.errors.find((other) => other.setting === name);
            const input = gone ? null : this._numberInput(draft, name, { width: 80, grouping: true });
            if (input) input[0].setAttribute("aria-label", `${this._month(month.month, true)} ${this._t(circuit)}`);
            return h("td", { class: [gone ? "gone" : "", error ? "wrong" : ""].join(" ").trim() },
              gone ? h("s", null, this._number(cell.entered, 1)) : input,
              badge,
              h("button", { class: "x", "aria-label": this._t(gone ? "keep" : "remove"), "data-focus": `${name}:remove`, onclick: () => { draft.typed.delete(name); draft.set(name, gone ? cell.entered : null); this._render(); } }, gone ? "↺" : "×"),
              error && h("div", { class: "error" }, this._errorText(error)));
          })))));
    }

    // More

    _tab_more() {
      const draft = this._draft("options", null);
      return [
        this._card(this._t("statistics"), null, h("div", { class: "form", "data-form": draft.key },
          this._field(draft, "import_gas_statistics", this._label(draft, "import_gas_statistics"), this._switch("import_gas_statistics", draft.get("import_gas_statistics"), () => draft.set("import_gas_statistics", !draft.get("import_gas_statistics")), this._label(draft, "import_gas_statistics"))),
          this._field(draft, "import_electricity_statistics", this._label(draft, "import_electricity_statistics"), this._switch("import_electricity_statistics", draft.get("import_electricity_statistics"), () => draft.set("import_electricity_statistics", !draft.get("import_electricity_statistics")), this._label(draft, "import_electricity_statistics"))))),
        this._card(this._t("gas_energy"), null, h("div", { class: "form", "data-form": draft.key },
          this._field(draft, "calorific_value", this._label(draft, "calorific_value"), this._numberInput(draft, "calorific_value", { unit: "kWh/m³" })))),
        this._card(this._t("costs"), null, h("div", { class: "form", "data-form": draft.key },
          this._field(draft, "season_start", this._label(draft, "season_start"), this._seasonSelect(draft, "season_start")))),
        this._card(this._t("advanced"), null, h("div", { class: "form", "data-form": draft.key },
          this._field(draft, "allow_raw_commands", this._label(draft, "allow_raw_commands"), this._switch("allow_raw_commands", draft.get("allow_raw_commands"), () => draft.set("allow_raw_commands", !draft.get("allow_raw_commands")), this._label(draft, "allow_raw_commands")))),
          this._row(null, this._t("diagnostics"), this._t("diagnostics_text"), h("button", { class: "btn", "data-focus": "diagnostics", onclick: () => this._diagnostics() }, this._t("download")))),
        h("p", { class: "note" }, this._t("dialog_note")),
        h("p", { class: "note" }, `ViCare Extras · ${this._t("page_version", { version: PAGE_VERSION })}`),
      ];
    }

    async _diagnostics() {
      const path = `/api/diagnostics/config_entry/${this._data.entry_id}`;
      const signed = await this._hass.callWS({ type: "auth/sign_path", path });
      window.open(signed.path, "_self");
    }

    /** The bar of the options at the bottom; the other forms have their own buttons. */
    _optionsBar() {
      const draft = this._drafts.get("options:new");
      if (!draft || (!draft.changes && !draft.message)) return null;
      return h("div", { class: "bar", "data-form": draft.key },
        this._foot(draft, () => this._store(draft, { type: `${DOMAIN}/settings/save_options`, revision: draft.revision, changes: Object.fromEntries(draft.draft) })));
    }

    _style() {
      const style = document.createElement("style");
      style.textContent = `
        :host {
          --line: var(--divider-color, #ccc); --card: var(--card-background-color, #fff);
          --text: var(--primary-text-color, #212121); --dim: var(--secondary-text-color, #727272);
          --pri: var(--primary-color, #03a9f4); --soft: color-mix(in srgb, var(--secondary-background-color, #e5e5e5) 50%, var(--card));
          --warn: var(--warning-color, #ffa600); --bad: var(--error-color, #db4437); --ok: var(--success-color, #43a047);
          display: flex; flex-direction: column; min-height: 100vh; box-sizing: border-box;
          background: var(--primary-background-color, #fafafa); color: var(--text);
          font-family: var(--ha-font-family-body, Roboto, "Noto Sans", sans-serif); font-size: 14px; line-height: 1.45;
          --top: var(--safe-area-inset-top, 0px); --bottom: var(--safe-area-inset-bottom, 0px);
        }
        *, *::before { box-sizing: border-box; }
        /* Status bar and home indicator of a phone. Older versions of Home Assistant leave no room for them. */
        :host([bare]) { padding-top: var(--top); padding-bottom: var(--bottom); }
        header::before, .bar::after { content: ""; position: absolute; left: 0; right: 0; background: inherit; }
        header::before { bottom: 100%; height: var(--top); } .bar::after { top: 100%; height: var(--bottom); }
        header { position: sticky; top: var(--top); z-index: 3; display: flex; align-items: center; gap: 4px; height: var(--header-height, 56px); padding: 0 12px;
          background: var(--app-header-background-color, var(--pri)); color: var(--app-header-text-color, #fff); border-bottom: var(--app-header-border-bottom, none); }
        h1 { font-size: 20px; font-weight: 400; margin: 0 8px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .icon { all: unset; cursor: pointer; width: 44px; height: 44px; display: grid; place-items: center; font-size: 20px; border-radius: 50%; flex: none; }
        nav { position: sticky; top: calc(var(--header-height, 56px) + var(--top)); z-index: 2; display: flex; gap: 4px; padding: 0 12px; overflow-x: auto; scrollbar-width: none; background: var(--primary-background-color, #fafafa); border-bottom: 1px solid var(--line); }
        nav button { all: unset; cursor: pointer; padding: 12px 14px; color: var(--dim); white-space: nowrap; border-bottom: 2px solid transparent; }
        nav button[aria-selected="true"] { color: var(--pri); border-color: var(--pri); }
        nav button.wrong::after { content: " ●"; color: var(--bad); }
        main { flex: 1; width: 100%; max-width: 980px; margin: 0 auto; padding: 18px 16px 32px; }
        .outdated { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; padding: 10px 16px; border-bottom: 1px solid var(--warn); background: color-mix(in srgb, var(--warn) 18%, var(--card)); }
        .outdated p { margin: 0; flex: 1 1 260px; max-width: 80ch; } .outdated p + p { order: 1; flex-basis: 100%; font-weight: 500; }
        .card { background: var(--card); border: 1px solid var(--line); border-radius: var(--ha-card-border-radius, 12px); margin-bottom: 14px; overflow: hidden; }
        .card > h2 { font-size: 16px; font-weight: 500; margin: 0; padding: 14px 16px 4px; }
        .card > p { margin: 0; padding: 0 16px 12px; color: var(--dim); }
        .note-card { border-color: var(--pri); } .note-card p { padding: 12px 16px; color: var(--text); }
        .row { display: flex; align-items: center; gap: 12px; padding: 11px 16px; border-top: 1px solid var(--line); }
        .row.top { border-top: 0; } .row.end { justify-content: flex-end; flex-wrap: wrap; }
        .n { flex: 1; min-width: 0; } .n b { font-weight: 500; display: block; overflow-wrap: anywhere; }
        .n span { color: var(--dim); font-size: 12.5px; display: block; overflow-wrap: anywhere; } .n span.badge { display: inline-block; margin-top: 4px; }
        .head { all: unset; box-sizing: border-box; cursor: pointer; display: flex; align-items: center; gap: 12px; flex: 1; min-width: 0; }
        .chev { color: var(--dim); width: 20px; text-align: center; flex: none; }
        .ic { width: 34px; height: 34px; border-radius: 50%; background: var(--soft); display: grid; place-items: center; flex: none; font-size: 16px; }
        .sum { font-variant-numeric: tabular-nums; font-weight: 500; white-space: nowrap; text-align: right; } .sum small { display: block; font-weight: 400; color: var(--dim); font-size: 12px; }
        .dot { width: 10px; height: 10px; border-radius: 50%; flex: none; background: var(--ok); } .dot.w { background: var(--warn); }
        .badge { font-size: 12px; color: var(--dim); border: 1px solid var(--line); border-radius: 99px; padding: 2px 8px; white-space: nowrap; margin-inline-start: 6px; }
        .badge.bad { color: var(--text); border-color: var(--warn); background: color-mix(in srgb, var(--warn) 25%, transparent); }
        .attention { color: var(--text) !important; font-weight: 500; } .attention::before { content: "⚠️ "; }
        .btn { all: unset; cursor: pointer; color: var(--pri); padding: 8px 12px; border-radius: 99px; white-space: nowrap; text-align: center; }
        .btn.full { background: var(--pri); color: var(--text-primary-color, #fff); font-weight: 500; }
        .btn.red { color: var(--bad); } .btn.red.full { background: var(--bad); color: #fff; }
        .btn:disabled { opacity: .5; cursor: default; }
        .x { all: unset; cursor: pointer; color: var(--dim); padding: 4px 8px; }
        .sub { background: var(--soft); border-top: 1px solid var(--line); padding: 8px 16px 12px; }
        .form { border-top: 1px solid var(--line); padding: 8px 16px 14px; }
        .field { display: grid; grid-template-columns: 210px 1fr; gap: 4px 16px; padding: 8px 0; align-items: start; }
        .label { display: flex; align-items: center; gap: 6px; min-height: 36px; color: var(--dim); }
        .control { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; min-height: 36px; min-width: 0; }
        .help { all: unset; cursor: pointer; width: 20px; height: 20px; border-radius: 50%; border: 1px solid var(--line); display: grid; place-items: center; font-size: 12px; color: var(--dim); flex: none; }
        .explain { flex-basis: 100%; color: var(--dim); font-size: 12.5px; max-width: 62ch; }
        .error { flex-basis: 100%; color: var(--bad); } .field.wrong input, td.wrong input { border-color: var(--bad); } td .error { font-size: 12px; }
        .dim, .unit { color: var(--dim); } .note { color: var(--dim); font-size: 12.5px; margin: 4px 4px 14px; }
        input, select, textarea { font: inherit; color: var(--text); background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: 8px 11px; min-height: 38px; max-width: 100%; }
        .form input, .form textarea, .form select { background: var(--soft); border-color: transparent; }
        textarea { width: 100%; resize: vertical; font-family: ui-monospace, monospace; } option { background: var(--card); color: var(--text); }
        .seg { display: inline-flex; flex-wrap: wrap; border: 1px solid var(--line); border-radius: 8px; overflow: hidden; background: var(--card); }
        .seg label { cursor: pointer; position: relative; } .seg input { position: absolute; opacity: 0; inset: 0; min-height: 0; margin: 0; width: 100%; }
        .seg span { display: block; padding: 8px 11px; font-size: 13px; color: var(--dim); } .seg input:checked + span { background: color-mix(in srgb, var(--pri) 22%, var(--card)); color: var(--text); }
        .sw { all: unset; cursor: pointer; width: 40px; height: 24px; border-radius: 99px; background: var(--disabled-color, #9e9e9e); position: relative; flex: none; }
        .sw::before { content: ""; position: absolute; width: 18px; height: 18px; border-radius: 50%; background: #fff; top: 3px; left: 3px; transition: left .15s; }
        .sw[aria-checked="true"] { background: var(--pri); } .sw[aria-checked="true"]::before { left: 19px; }
        .res { flex-basis: 100%; min-height: 64px; background: color-mix(in srgb, var(--ok) 12%, var(--card)); border-radius: 8px; padding: 10px 12px; display: flex; flex-direction: column; gap: 2px; }
        .res { position: relative; } .res.stale > :not(.busy) { opacity: .5; } .res .busy { position: absolute; top: 8px; inset-inline-end: 12px; font-size: 12px; }
        .res b { font-weight: 500; } .res span { color: var(--dim); } .res.empty { background: var(--card); color: var(--dim); } .res.bad { background: color-mix(in srgb, var(--warn) 18%, var(--card)); }
        .foot { display: flex; align-items: center; gap: 8px; justify-content: flex-end; border-top: 1px solid var(--line); margin-top: 10px; padding-top: 12px; flex-wrap: wrap; }
        .foot .l { margin-inline-end: auto; } .confirm { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 6px; }
        .message { flex: 1 1 200px; outline: none; } .message.bad { color: var(--bad); font-weight: 500; }
        .bar { position: sticky; bottom: var(--bottom); z-index: 3; padding: 0 16px 10px; background: var(--card); border-top: 1px solid var(--line); }
        .wide { overflow-x: auto; } table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }
        th { font-weight: 500; color: var(--dim); font-size: 12.5px; text-align: right; padding: 8px 16px; } td { padding: 7px 16px; border-top: 1px solid var(--line); text-align: right; white-space: nowrap; }
        th:first-child, td:first-child { text-align: left; } td input { text-align: right; min-height: 34px; padding: 5px 9px; } td.gone s { color: var(--dim); }
        button:focus-visible, a:focus-visible, input:focus-visible, select:focus-visible, textarea:focus-visible, .seg input:focus-visible + span { outline: 2px solid var(--pri); outline-offset: 1px; }
        header :focus-visible { outline-color: currentColor; }
        @media (max-width: 640px) {
          main { padding: 12px 8px 24px; } .row { flex-wrap: wrap; } .field { grid-template-columns: 1fr; gap: 0; }
          th, td { padding-left: 6px; padding-right: 6px; } td .badge { display: block; margin: 2px 0 0; width: max-content; } h1 { font-size: 18px; }
          td input { width: 62px !important; padding: 5px 6px; } td .x { padding: 4px 4px; }
          td .badge { font-size: 11px; padding: 1px 5px; } th { font-size: 12px; } td .badge.bad { white-space: normal; width: auto; }
        }
      `;
      return style;
    }
  }

  // A name stays with its page until the browser loads everything again, so every
  // version has its own: the one Home Assistant asks for with the address of this
  // file, even if the browser got another version of it.
  const asked = new URL(import.meta.url).searchParams.get("v") || PAGE_VERSION;
  const name = `vicare-extras-settings-${asked}`;
  if (!customElements.get(name)) customElements.define(name, class extends ViCareExtrasSettings {});
})();
