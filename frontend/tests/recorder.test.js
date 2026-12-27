import { expect, test } from "vitest";
import { encodeWav } from "../src/recorder.js";

test("encodeWav writes a correct WAV file", async () => {
  const blob = encodeWav(Float32Array.from([0, 1, -1, 2]));
  const buffer = await new Promise((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.readAsArrayBuffer(blob);
  });
  const view = new DataView(buffer);
  const text = (start, end) => String.fromCharCode(...new Uint8Array(buffer).slice(start, end));

  expect(text(0, 4) + text(8, 16)).toBe("RIFFWAVEfmt ");
  expect(view.getUint32(24, true)).toBe(16000);
  expect(view.getUint32(40, true)).toBe(8);
  expect([44, 46, 48, 50].map((at) => view.getInt16(at, true))).toEqual([0, 32767, -32767, 32767]);
});
