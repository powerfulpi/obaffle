import { spawn } from "node:child_process";
import { access, constants } from "node:fs/promises";
import { dirname, join } from "node:path";

import { pcmStereoToWav, speechText } from "./audio.js";
import type { SynthesizedSpeech } from "./cartesia.js";

const MAX_OUTPUT_BYTES = 32 * 1024 * 1024;

async function run(command: string, args: string[], input: Buffer | string): Promise<Buffer> {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { signal: AbortSignal.timeout(45_000) });
    const chunks: Buffer[] = [];
    let length = 0;
    let stderr = "";
    let failed = false;
    child.stdout.on("data", (chunk: Buffer) => {
      length += chunk.length;
      if (length > MAX_OUTPUT_BYTES) {
        failed = true;
        child.kill();
      } else {
        chunks.push(chunk);
      }
    });
    child.stderr.on("data", (chunk: Buffer) => {
      stderr = (stderr + chunk.toString("utf8")).slice(-2_000);
    });
    child.on("error", reject);
    child.on("close", (code, signal) => {
      if (failed) reject(new Error(`${command} produced too much audio`));
      else if (code !== 0) reject(new Error(`${command} failed (${signal ?? code}): ${stderr.trim()}`));
      else resolve(Buffer.concat(chunks));
    });
    child.stdin.on("error", () => {});
    child.stdin.end(input);
  });
}

export class PiperTts {
  public constructor(private readonly binary: string, private readonly model: string) {}

  private readonly additionalVoices = new Map([
    ["ryan", "en_US-ryan-medium.onnx"],
    ["lessac", "en_US-lessac-medium.onnx"],
    ["alba", "en_GB-alba-medium.onnx"],
  ]);

  private modelPath(voice: string): string {
    if (voice === "default") return this.model;
    const filename = this.additionalVoices.get(voice);
    if (!filename) throw new Error("Unknown Piper voice");
    return join(dirname(this.model), filename);
  }

  public async availableVoices(): Promise<string[]> {
    const names = ["default", ...this.additionalVoices.keys()];
    const results = await Promise.allSettled(names.map((name) => this.checkReady(name)));
    return names.filter((_, index) => results[index]?.status === "fulfilled");
  }

  public async checkReady(voice = "default"): Promise<void> {
    const model = this.modelPath(voice);
    await access(this.binary, constants.X_OK);
    await access(model, constants.R_OK);
    await access(`${model}.json`, constants.R_OK);
  }

  public async synthesize(text: string, voice = "default"): Promise<SynthesizedSpeech> {
    const transcript = speechText(text);
    if (!transcript) throw new Error("There is no speakable text in the response");
    await this.checkReady(voice);
    const sourceWav = await run(this.binary, ["--model", this.modelPath(voice), "--output_file", "-", "--quiet"], `${transcript}\n`);
    if (sourceWav.length < 44 || sourceWav.toString("ascii", 0, 4) !== "RIFF") {
      throw new Error("Piper returned invalid WAV audio");
    }
    const discordPcm = await run("ffmpeg", [
      "-hide_banner", "-loglevel", "error", "-f", "wav", "-i", "pipe:0",
      "-f", "s16le", "-ar", "48000", "-ac", "2", "pipe:1",
    ], sourceWav);
    if (!discordPcm.length) throw new Error("Piper returned empty audio");
    return { discordPcm, wav: pcmStereoToWav(discordPcm) };
  }
}
