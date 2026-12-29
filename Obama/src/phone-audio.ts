import { spawn } from "node:child_process";

export async function encodePhoneAudio(stereoPcm: Buffer): Promise<Buffer> {
  return new Promise((resolve, reject) => {
    const child = spawn("ffmpeg", [
      "-hide_banner", "-loglevel", "error",
      "-f", "s16le", "-ar", "48000", "-ac", "2", "-i", "pipe:0",
      "-af", [
        "highpass=f=150",
        "equalizer=f=1700:t=q:w=1:g=2",
        "lowpass=f=3400",
        "acompressor=threshold=0.125:ratio=2:attack=15:release=150:makeup=1.4",
        "alimiter=limit=0.9:level=false:latency=true",
      ].join(","),
      "-ar", "8000", "-ac", "1", "-c:a", "pcm_mulaw", "-f", "mulaw", "pipe:1",
    ], { signal: AbortSignal.timeout(30_000) });

    const chunks: Buffer[] = [];
    let stderr = "";
    child.stdout.on("data", (chunk: Buffer) => chunks.push(chunk));
    child.stderr.on("data", (chunk: Buffer) => {
      stderr = (stderr + chunk.toString("utf8")).slice(-2_000);
    });
    child.on("error", reject);
    child.on("close", (code, signal) => {
      if (code !== 0) {
        reject(new Error(`Phone audio conversion failed (${signal ?? code}): ${stderr.trim()}`));
      } else if (chunks.length === 0) {
        reject(new Error("Phone audio conversion returned empty audio"));
      } else {
        resolve(Buffer.concat(chunks));
      }
    });
    child.stdin.on("error", () => {});
    child.stdin.end(stereoPcm);
  });
}
