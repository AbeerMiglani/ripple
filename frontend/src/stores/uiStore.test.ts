import { afterEach, describe, expect, it, vi } from "vitest";

/**
 * The theme starts from the OS preference, follows it until the user picks
 * Light or Dark, and is never stored. Tests run in Node, which has no
 * window.matchMedia, so each test installs a fake one before it imports the
 * store (the store reads the preference when it is created).
 */

type Listener = (e: { matches: boolean }) => void;

function fakeMedia(dark: boolean) {
  const listeners = new Set<Listener>();
  const media = {
    matches: dark,
    addEventListener: (_: string, l: Listener) => listeners.add(l),
    removeEventListener: (_: string, l: Listener) => listeners.delete(l),
  };
  vi.stubGlobal("window", { matchMedia: () => media });
  return {
    listeners,
    change(next: boolean) {
      media.matches = next;
      listeners.forEach((l) => l({ matches: next }));
    },
  };
}

async function loadStore() {
  vi.resetModules();
  return import("./uiStore");
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("uiStore theme", () => {
  it("starts light where matchMedia is unavailable", async () => {
    const { useUIStore } = await loadStore();
    expect(useUIStore.getState().theme).toBe("light");
  });

  it("starts from the OS preference", async () => {
    fakeMedia(true);
    const { useUIStore } = await loadStore();
    expect(useUIStore.getState().theme).toBe("dark");
    expect(useUIStore.getState().themeChosen).toBe(false);
  });

  it("follows OS changes until the user picks a theme", async () => {
    const os = fakeMedia(false);
    const { useUIStore, watchSystemTheme } = await loadStore();
    const stop = watchSystemTheme(useUIStore.getState().setSystemTheme);

    os.change(true);
    expect(useUIStore.getState().theme).toBe("dark");

    useUIStore.getState().setTheme("light");
    expect(useUIStore.getState().themeChosen).toBe(true);
    os.change(true);
    os.change(false);
    os.change(true);
    expect(useUIStore.getState().theme).toBe("light");

    stop();
    expect(os.listeners.size).toBe(0);
  });
});
