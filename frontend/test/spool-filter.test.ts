import { render } from "lit";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LitElement } from "lit";
import { TdmmSpoolsCard } from "../src/dark/ams/tdmm-spools-card.ts";
import { TdmmPrinterPopupCard } from "../src/dark/printer/tdmm-printer-popup-card.ts";
import { renderMainView } from "../src/dark/printer/main-view.ts";
import { TdmmCardEditor } from "../src/editor/tdmm-card-editor.ts";
import { editorSchema } from "../src/editor/schema.ts";
import { TdmmBlockList } from "../src/editor/tdmm-block-list.ts";
import { normalizeConfig, serializeConfig, type CardKind } from "../src/config.ts";
import { resolveEntities } from "../src/entities.ts";
import { makeHass } from "./fixtures/hass.js";

if (!customElements.get("tdmm-spools-card")) customElements.define("tdmm-spools-card", TdmmSpoolsCard);
if (!customElements.get("tdmm-printer-popup-card")) customElements.define("tdmm-printer-popup-card", TdmmPrinterPopupCard);
if (!customElements.get("ha-form")) customElements.define("ha-form", class extends LitElement {});
if (!customElements.get("tdmm-block-list")) customElements.define("tdmm-block-list", TdmmBlockList);
if (!customElements.get("tdmm-card-editor")) customElements.define("tdmm-card-editor", TdmmCardEditor);

afterEach(() => { document.body.innerHTML = ""; vi.restoreAllMocks(); });
const S = "custom:tdmm-spools-card";
const P = "custom:tdmm-printer-popup-card";

async function spools(extra: Record<string, unknown> = {}, units = 2) {
  const el = document.createElement("tdmm-spools-card") as TdmmSpoolsCard;
  el.setConfig({ type: S, device_id: "dev_p1", ...extra } as never);
  el.hass = makeHass({ amsUnits: units });
  document.body.append(el);
  await el.updateComplete;
  return el;
}
const heads = (el: HTMLElement) => [...el.shadowRoot!.querySelectorAll(".olp-unit-head .grow")].map((n) => n.textContent);
const labels = (el: HTMLElement) => [...el.shadowRoot!.querySelectorAll("button.olp-spool")].map((b) => b.getAttribute("aria-label")!);

describe("config", () => {
  it("round-trips non-defaults for spools and popup only", () => {
    for (const t of [S, P]) {
      const out = serializeConfig(normalizeConfig({ type: t, device_id: "d", ams_devices: ["a", "b", "a"], show_external: false }));
      expect(out.ams_devices).toEqual(["a", "b"]);
      expect(out.show_external).toBe(false);
      expect(serializeConfig(normalizeConfig({ type: t, device_id: "d" }))).toEqual(expect.not.objectContaining({ ams_devices: expect.anything() }));
    }
    const o = serializeConfig(normalizeConfig({ type: "custom:tdmm-ams-card", device_id: "d", ams_devices: ["a"], show_external: false }));
    expect(o.ams_devices).toBeUndefined();
    expect(o.show_external).toBeUndefined();
  });
  it("validates", () => {
    const n = normalizeConfig({ type: S, device_id: "d", ams_devices: ["a", 1, null, ""], show_external: "no" });
    expect(n.ams_devices).toEqual(["a"]);
    expect(n.show_external).toBe(true);
    expect(normalizeConfig({ type: S, device_id: "d", ams_devices: "a" }).ams_devices).toEqual([]);
    expect(normalizeConfig({ type: S, device_id: "d", show_external: false }).show_external).toBe(false);
  });
});

describe("entities", () => {
  it("resolves device id and name, stripping the printer prefix", () => {
    const h = makeHass({ amsUnits: 2 });
    h.devices.dev_ams1 = { ...h.devices.dev_ams1!, name: "X1C Garage AMS Lite" };
    h.devices.dev_ams2 = { ...h.devices.dev_ams2!, name: "Foo", name_by_user: "X1C Garage Shelf" };
    const [a, b] = resolveEntities(h, "dev_p1").ams;
    expect(a).toMatchObject({ deviceId: "dev_ams1", name: "AMS Lite" });
    expect(b).toMatchObject({ deviceId: "dev_ams2", name: "Shelf" });
  });
});

describe("spools card filter", () => {
  it("shows all by default", async () => {
    const el = await spools();
    expect(heads(el)).toEqual(["AMS 1", "AMS 2"]);
    expect(labels(el).at(-1)).toBe("External spool");
  });
  it("subset and hidden external", async () => {
    const el = await spools({ ams_devices: ["dev_ams2"], show_external: false });
    expect(heads(el)).toEqual(["AMS 2"]);
    expect(labels(el).every((l) => l.startsWith("AMS 2 Tray"))).toBe(true);
    expect(labels(el)).not.toContain("External spool");
  });
  it("external only when no unit matches", async () => {
    const el = await spools({ ams_devices: ["nope"] });
    expect(heads(el)).toEqual([]);
    expect(labels(el)).toEqual(["External spool"]);
  });
  it("empty state when nothing remains", async () => {
    const el = await spools({ ams_devices: ["nope"], show_external: false });
    expect(el.shadowRoot!.querySelector(".olp-empty")!.textContent).toBe("No AMS found");
  });
  it("clears hidden selection", async () => {
    const el = await spools();
    (el.shadowRoot!.querySelectorAll("button.olp-spool")[0] as HTMLButtonElement).click();
    await el.updateComplete;
    expect(el.shadowRoot!.querySelector("button[aria-pressed=true]")).toBeTruthy();
    el.setConfig({ type: S, device_id: "dev_p1", ams_devices: ["dev_ams2"] } as never);
    await el.updateComplete;
    expect(el.shadowRoot!.querySelector("button[aria-pressed=true]")).toBeNull();
    expect(el.shadowRoot!.querySelector(".olp-detail")!.textContent).toBe("");
  });
});

describe("popup filter", () => {
  async function main(extra: Record<string, unknown>, selected: unknown = undefined) {
    const el = document.createElement("tdmm-printer-popup-card") as TdmmPrinterPopupCard;
    el.setConfig({ type: P, device_id: "dev_p1", ...extra } as never);
    el.hass = makeHass({ amsUnits: 2 });
    document.body.append(el);
    await el.updateComplete;
    const ctx = (el as unknown as { buildCtx(): Parameters<typeof renderMainView>[0] }).buildCtx();
    const host = document.createElement("div");
    render(renderMainView(ctx, { wide: false, pausedFor: "", hold: { kind: "idle" }, selected, onPick() {}, onView() {}, onCam() {} } as unknown as Parameters<typeof renderMainView>[1]), host);
    return host;
  }
  const lab = (h: HTMLElement) => [...h.querySelectorAll("button.olp-spool")].map((b) => b.getAttribute("aria-label")!);
  it("subset without external", async () => {
    const l = lab(await main({ ams_devices: ["dev_ams1"], show_external: false }));
    expect(l).toHaveLength(4);
    expect(l.every((x) => x.startsWith("AMS 1 Tray"))).toBe(true);
  });
  it("external only keeps the row", async () => {
    expect(lab(await main({ ams_devices: ["nope"] }))).toEqual(["External spool"]);
  });
  it("nothing left hides the row", async () => {
    expect((await main({ ams_devices: ["nope"], show_external: false })).querySelector(".o-spools")).toBeNull();
  });
  it("hidden selection is not pressed", async () => {
    const h = await main({ ams_devices: ["dev_ams2"] }, { unit: 1, slot: 1 });
    expect(h.querySelector("button.olp-spool[aria-pressed=true]")).toBeNull();
    expect(h.querySelector(".olp-detail")!.textContent).toBe("");
  });
});

describe("editor schema", () => {
  it("has the fields for spools and popup only", () => {
    const names = (k: CardKind) => editorSchema(k).map((s) => s.name);
    for (const k of ["spools", "printer-popup"] as CardKind[]) expect(names(k)).toEqual(expect.arrayContaining(["ams_devices", "show_external"]));
    for (const k of ["printer", "ams", "camera", "progress", "printer-tile"] as CardKind[]) {
      expect(names(k)).not.toContain("ams_devices");
      expect(names(k)).not.toContain("show_external");
    }
  });
  it("lists this printer's AMS devices as name · model", async () => {
    const el = document.createElement("tdmm-card-editor") as TdmmCardEditor;
    el.hass = makeHass({ amsUnits: 2 });
    el.setConfig({ type: S, device_id: "dev_p1" } as never);
    document.body.append(el);
    await el.updateComplete;
    await new Promise((r) => setTimeout(r, 0));
    await el.updateComplete;
    const form = el.shadowRoot!.querySelector("ha-form") as unknown as { schema: { name: string; selector: { select: { options: unknown } } }[] };
    expect(form.schema.find((s) => s.name === "ams_devices")!.selector.select.options).toEqual([
      { value: "dev_ams1", label: "AMS 1 · AMS" }, { value: "dev_ams2", label: "AMS 2 · AMS" },
    ]);
  });
  it("drops stale ams_devices ids and clears them when the printer changes", async () => {
    const el = document.createElement("tdmm-card-editor") as TdmmCardEditor;
    el.hass = makeHass({ amsUnits: 2 });
    el.setConfig({ type: S, device_id: "dev_p1", ams_devices: ["dev_gone"] } as never);
    document.body.append(el);
    await el.updateComplete;
    const got: Record<string, unknown>[] = [];
    el.addEventListener("config-changed", (e) => got.push((e as CustomEvent).detail.config));
    const form = el.shadowRoot!.querySelector("ha-form")!;
    const send = async (value: Record<string, unknown>) => {
      form.dispatchEvent(new CustomEvent("value-changed", { detail: { value }, bubbles: true }));
      await el.updateComplete;
    };
    await send({ device_id: "dev_p1", ams_devices: ["dev_gone", "dev_ams2"] });
    expect(got.at(-1)!.ams_devices).toEqual(["dev_ams2"]);
    await send({ device_id: "dev_p1", ams_devices: ["dev_gone"] });
    expect(got.at(-1)!.ams_devices).toBeUndefined();
    await send({ device_id: "dev_other", ams_devices: ["dev_ams2"] });
    expect(got.at(-1)!.ams_devices).toBeUndefined();
  });
});
