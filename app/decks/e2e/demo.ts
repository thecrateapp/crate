import type { Page } from "@playwright/test";

// The demo audio never enters git, and the e2e suite must not depend on the
// local media dir: the routes are stubbed. Chromium sniffs the container, so
// a plain WAV generated here plays whatever the file name says.
function wavBody(seconds = 2): Buffer {
  const rate = 22050;
  const frames = rate * seconds;
  const dataSize = frames * 2;
  const buffer = Buffer.alloc(44 + dataSize);
  buffer.write("RIFF", 0);
  buffer.writeUInt32LE(36 + dataSize, 4);
  buffer.write("WAVEfmt ", 8);
  buffer.writeUInt32LE(16, 16);
  buffer.writeUInt16LE(1, 20); // PCM
  buffer.writeUInt16LE(1, 22);
  buffer.writeUInt32LE(rate, 24);
  buffer.writeUInt32LE(rate * 2, 28);
  buffer.writeUInt16LE(2, 32);
  buffer.writeUInt16LE(16, 34);
  buffer.write("data", 36);
  buffer.writeUInt32LE(dataSize, 40);
  for (let i = 0; i < frames; ++i) {
    const sample = Math.round(Math.sin((i / rate) * 2 * Math.PI * 440) * 12000);
    buffer.writeInt16LE(sample, 44 + i * 2);
  }
  return buffer;
}

/// Serves every /media/demos/ request as a short synthetic tone, or as a
/// 404 when `ok` is false (the missing-audio case).
export async function stubDemoAudio(page: Page, ok = true): Promise<void> {
  await page.route("**/media/demos/**", (route) =>
    ok
      ? route.fulfill({
          status: 200,
          contentType: "audio/wav",
          body: wavBody(),
        })
      : route.fulfill({ status: 404, body: "not found" }),
  );
}

/// Loads the page with the framed transition in view, where it animates.
export async function openListen(page: Page): Promise<void> {
  await page.goto("/");
  await page.locator("#listen .demo-frame").evaluate((frame) => frame.scrollIntoView({ block: "center" }));
}

/// The transition counts its drawn frames, so the specs can tell a running loop
/// from a still one without reading pixels.
export async function drawnFrames(page: Page): Promise<number> {
  return Number(await page.locator("#listen").getAttribute("data-frames"));
}
