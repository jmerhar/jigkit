import { fireEvent, render, screen } from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import { browserClipboard, copyText, type ClipboardWriter } from "../src/clipboard";
import { CopyButton } from "../src/clipboard/svelte";
import Icon from "./Icon.svelte";
import OtherIcon from "./OtherIcon.svelte";

const LABELS = { copy: "Copy", copied: "Copied", failed: "Could not copy." };

/** A clipboard that records what it is given, or refuses every copy. */
function clipboard(refuse = false): ClipboardWriter & { written: string[] } {
  const written: string[] = [];
  return {
    written,
    writeText: vi.fn(async (text: string) => {
      if (refuse) throw new Error("denied");
      written.push(text);
    }),
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("copyText", () => {
  it("copies, and says so", async () => {
    const board = clipboard();
    expect(await copyText("PT50", board)).toBe(true);
    expect(board.written).toEqual(["PT50"]);
  });

  it("says nothing was copied when the clipboard refuses or there is none", async () => {
    expect(await copyText("PT50", clipboard(true))).toBe(false);
    expect(await copyText("PT50", undefined)).toBe(false);
  });

  it("uses the browser's clipboard, which a page that is not secure is not given", async () => {
    const board = clipboard();
    vi.stubGlobal("navigator", { clipboard: board });
    expect(browserClipboard()).toBe(board);
    expect(await copyText("PT50")).toBe(true);

    vi.stubGlobal("navigator", {});
    expect(await copyText("PT50")).toBe(false);
    vi.stubGlobal("navigator", undefined);
    expect(browserClipboard()).toBeUndefined();
  });
});

describe("CopyButton", () => {
  it("copies its text and says Copied, with the icon for it", async () => {
    const board = clipboard();
    render(CopyButton, { text: "PT50", labels: LABELS, icon: Icon, copiedIcon: OtherIcon, class: "link", clipboard: board });
    const button = screen.getByRole("button", { name: "Copy" });
    expect(button).toHaveClass("link");
    expect(screen.getByTestId("icon")).toHaveAttribute("aria-hidden", "true");

    await fireEvent.click(button);

    expect(board.written).toEqual(["PT50"]);
    expect(await screen.findByRole("button", { name: "Copied" })).toHaveTextContent("Copied");
    expect(button).toHaveAttribute("data-copied");
    expect(screen.getByTestId("other-icon")).toBeInTheDocument();
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
  });

  it("keeps its icon once copied when it has no other", async () => {
    render(CopyButton, { text: "PT50", labels: LABELS, icon: Icon, clipboard: clipboard() });
    await fireEvent.click(screen.getByRole("button"));
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(screen.getByTestId("icon")).toBeInTheDocument();
  });

  it("stops saying Copied when its text changes to one not copied", async () => {
    const board = clipboard();
    const { rerender } = render(CopyButton, { text: "PT50", labels: LABELS, clipboard: board });
    await fireEvent.click(screen.getByRole("button"));
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();

    await rerender({ text: "GB82" });
    expect(screen.getByRole("button", { name: "Copy" })).not.toHaveAttribute("data-copied");

    await rerender({ text: "PT50" });
    expect(screen.getByRole("button", { name: "Copied" })).toBeInTheDocument();
  });

  it("says it could not copy when the clipboard refuses, until a copy works", async () => {
    const refusing = clipboard(true);
    const { rerender } = render(CopyButton, { text: "PT50", labels: LABELS, clipboard: refusing });
    await fireEvent.click(screen.getByRole("button"));

    expect(await screen.findByRole("status")).toHaveTextContent("Could not copy.");
    expect(screen.getByRole("button", { name: "Copy" })).toBeInTheDocument();

    await rerender({ clipboard: clipboard() });
    await fireEvent.click(screen.getByRole("button"));
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
  });

  it("is named by its label, and shows only its icon when asked", async () => {
    render(CopyButton, { text: "PT50", labels: LABELS, label: "Copy the IBAN", iconOnly: true, icon: Icon, clipboard: clipboard() });
    const button = screen.getByRole("button", { name: "Copy the IBAN" });
    expect(button).toHaveTextContent("");

    await fireEvent.click(button);
    expect(await screen.findByRole("button", { name: "Copied" })).toHaveTextContent("");
  });

  it("is named by the copy label when only its icon shows and it has no label", () => {
    render(CopyButton, { text: "PT50", labels: LABELS, iconOnly: true, icon: Icon, clipboard: clipboard() });
    expect(screen.getByRole("button", { name: "Copy" })).toHaveTextContent("");
  });
});
