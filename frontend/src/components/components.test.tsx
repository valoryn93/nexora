import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import PieChart, { foldSlices } from "./PieChart";
import { healthOf } from "./StatusDot";
import { confirmDialog } from "./confirm";

describe("Kreisdiagramm", () => {
  it("fasst ab dem achten Eintrag zu „Sonstige“ zusammen", () => {
    const data = Array.from({ length: 9 }, (_, i) => ({ key: `k${i}`, label: `L${i}`, value: 9 - i }));
    const folded = foldSlices(data);
    expect(folded).toHaveLength(7);
    expect(folded[6]).toMatchObject({ label: "Sonstige", value: 3 + 2 + 1 });
  });

  it("zeigt Werte und Anteile als Legende", () => {
    render(<PieChart label="Test" data={[{ key: "a", label: "Debian 13", value: 3 }, { key: "b", label: "Windows", value: 1 }]} />);
    expect(screen.getByRole("img", { name: "Test: Debian 13 3, Windows 1" })).toBeInTheDocument();
    expect(screen.getByText("75 %")).toBeInTheDocument();
    expect(screen.getByText("4")).toBeInTheDocument();
  });
});

describe("Statusampel", () => {
  const now = Date.parse("2026-12-17T12:00:00Z");
  it("folgt derselben Regel wie das Backend", () => {
    expect(healthOf({ status: "missing", last_seen_at: null }, now)).toBe("missing");
    expect(healthOf({ status: "inactive", last_seen_at: null }, now)).toBe("inactive");
    expect(healthOf({ status: "active", last_seen_at: null }, now)).toBe("unknown");
    expect(healthOf({ status: "active", last_seen_at: "2026-12-17T01:00:00Z" }, now)).toBe("ok");
    expect(healthOf({ status: "active", last_seen_at: "2026-12-15T12:00:00Z" }, now)).toBe("stale");
  });
});

describe("Bestätigungsdialog", () => {
  it("fokussiert „Abbrechen“ und bricht mit Escape ab", async () => {
    const user = userEvent.setup();
    const result = confirmDialog({ title: "Wirklich löschen?", confirmLabel: "Löschen", danger: true });
    expect(await screen.findByRole("alertdialog", { name: "Wirklich löschen?" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Abbrechen" })).toHaveFocus();
    await user.keyboard("{Escape}");
    await expect(result).resolves.toBe(false);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("liefert true nach Bestätigung", async () => {
    const user = userEvent.setup();
    const result = confirmDialog({ title: "Weiter?", confirmLabel: "Ja" });
    await user.click(await screen.findByRole("button", { name: "Ja" }));
    await expect(result).resolves.toBe(true);
  });
});
