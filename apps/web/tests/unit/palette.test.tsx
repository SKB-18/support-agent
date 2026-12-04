import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { CommandPalette } from "@/components/shell/CommandPalette";
import { useUi } from "@/lib/ui";

const open = () => act(() => { window.dispatchEvent(new KeyboardEvent("keydown", { key: "k", ctrlKey: true })); });
beforeEach(() => useUi.setState({ mode: "chat", drawerOpen: false, draft: "", theme: "system" }));

describe("CommandPalette", () => {
  it("is hidden until Ctrl/Cmd+K, toggles, and closes on Escape", async () => {
    render(<CommandPalette />);
    expect(screen.queryByRole("dialog")).toBeNull();
    open();
    expect(screen.getByRole("dialog", { name: /command palette/i })).toBeInTheDocument();
    await userEvent.setup().keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    open(); open();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("filters, shows an empty state, and runs the selected command with Enter", async () => {
    const u = userEvent.setup();
    render(<CommandPalette />);
    open();
    await u.keyboard("zzzz");
    expect(screen.getByText(/no matching command/i)).toBeInTheDocument();
    await u.clear(screen.getByLabelText("Search commands"));
    await u.keyboard("drawer{Enter}");
    expect(useUi.getState().drawerOpen).toBe(true);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("arrow keys move the selection; a scenario fills the composer draft instead of sending", async () => {
    const u = userEvent.setup();
    render(<CommandPalette />);
    open();
    await u.keyboard("human");
    expect(screen.getAllByRole("option")).toHaveLength(1);
    await u.keyboard("{ArrowDown}{ArrowUp}{Enter}");
    expect(useUi.getState().draft).toMatch(/talk to a human/i);
  });

  it("click selects; clicking the backdrop closes", async () => {
    const u = userEvent.setup();
    render(<CommandPalette />);
    open();
    await u.click(screen.getByRole("option", { name: /dark theme/i }));
    expect(useUi.getState().theme).toBe("dark");
    open();
    await u.click(screen.getByTestId("palette-backdrop"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
