import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { render, screen, waitFor, cleanup } from "@testing-library/react";
import App from "../App";

// The saved preferences are not used anywhere yet, so the UI must not offer them.
describe("unused settings are hidden", () => {
  const requested: string[] = [];

  beforeEach(() => {
    requested.length = 0;
    localStorage.setItem("token", "valid");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        requested.push(url);
        return new Response(
          JSON.stringify({ documents: [], total: 0, limit: 5, offset: 0 }),
        );
      }),
    );
  });

  afterEach(() => {
    cleanup();
    localStorage.clear();
    vi.unstubAllGlobals();
  });

  it("has no Settings link", () => {
    window.history.pushState({}, "", "/");
    render(<App />);

    expect(screen.getByText("Documents", { selector: "nav a" })).toBeTruthy();
    expect(screen.queryByText("Settings")).toBeNull();
  });

  it("sends the old settings address to the dashboard", async () => {
    window.history.pushState({}, "", "/preferences");
    render(<App />);

    await waitFor(() => expect(window.location.pathname).toBe("/"));
    expect(screen.queryByText("LLM Settings")).toBeNull();
    expect(requested.some((url) => url.includes("preferences"))).toBe(false);
  });
});
