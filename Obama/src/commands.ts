import { isSpeechEmotion, type SpeechEmotion } from "./speech-options.js";

export type BotCommand =
  | { name: "dm"; userId: string; text: string }
  | { name: "text"; prompt: string }
  | { name: "speak"; prompt: string }
  | { name: "image"; prompt: string; recreate?: boolean }
  | { name: "shortcuts"; action: "toggle" | "on" | "off" | "status" }
  | { name: "join" }
  | { name: "leave" }
  | { name: "help" }
  | { name: "status" }
  | { name: "global-status" }
  | { name: "phone"; action: "show" | "reset" | "help" }
  | { name: "phone"; action: "greeting" | "personality" | "voice"; value: string }
  | { name: "restart" }
  | { name: "privacy" }
  | { name: "voice"; action: "model"; mode: "current" | "worst" | "toggle" | "status" }
  | { name: "voice"; action: "engine"; engine: "cartesia" | "piper" | "status" }
  | { name: "voice"; action: "piper"; voice: string }
  | { name: "voice"; action: "emotion"; emotion: SpeechEmotion | "auto" | "list" }
  | { name: "voice"; action: "list" }
  | { name: "voice"; action: "reset" }
  | { name: "voice"; action: "set" | "remove"; alias: string }
  | { name: "voice"; action: "add"; alias: string; voiceId: string }
  | { name: "instructions"; action: "show" }
  | { name: "instructions"; action: "reset" }
  | { name: "instructions"; action: "set"; instructions: string }
  | { name: "memory"; action: "on" | "off" | "status" | "clear" }
  | {
      name: "conversation";
      action: "on";
      chancePercent?: number;
      cooldownSeconds?: number;
    }
  | { name: "conversation"; action: "off" }
  | { name: "conversation"; action: "status" }
  | { name: "dm-all"; action: "send"; text: string }
  | { name: "dm-all"; action: "status" }
  | { name: "dm-all"; action: "cancel" };

export type ParseResult =
  | { kind: "none" }
  | { kind: "error"; message: string }
  | { kind: "command"; command: BotCommand };

const exactCommands: Record<string, BotCommand> = {
  obamastatus: { name: "status" },
  obamaglobalstatus: { name: "global-status" },
  obamauniversalstatus: { name: "global-status" },
  obamarestart: { name: "restart" },
  obamahelp: { name: "help" },
  obamaprivacy: { name: "privacy" },
  obamajoin: { name: "join" },
  obamaleave: { name: "leave" },
};

// Common commands keep the first letter; collisions try the second letter,
// then two letters when that letter is already reserved (e.g. Text vs Status).
export const COMMAND_SHORTCUTS: Readonly<Record<string, string>> = Object.freeze({
  ot: "obamatext", os: "obamaspeak", oim: "obamaimage",
  oi: "obamainstructions", ost: "obamastatus", og: "obamaglobalstatus",
  or: "obamarestart", ohe: "obamahelp", op: "obamaprivacy",
  oj: "obamajoin", ol: "obamaleave", ov: "obamavoice",
  om: "obamamemory", oc: "obamaconversation", odm: "obamadm",
  oda: "obamadmall", osh: "obamashortcuts",
});

export const SHORTCUT_HELP = Object.entries(COMMAND_SHORTCUTS)
  .map(([alias, command]) => `${alias.toUpperCase()}=${command.slice(5)}`).join(", ");

export function parseCommand(content: string, shortcutsEnabled = false): ParseResult {
  let trimmed = content.trim();
  const first = trimmed.split(/\s+/, 1)[0] ?? "";
  if (shortcutsEnabled && Object.hasOwn(COMMAND_SHORTCUTS, first.toLowerCase())) {
    trimmed = COMMAND_SHORTCUTS[first.toLowerCase()] + trimmed.slice(first.length);
  }
  if (!trimmed.toLowerCase().startsWith("obama")) {
    return { kind: "none" };
  }

  const [head = "", ...tail] = trimmed.split(/\s+/);
  const exact = exactCommands[head.toLowerCase()];
  if (exact) {
    return tail.length === 0
      ? { kind: "command", command: exact }
      : { kind: "error", message: `${head} does not take any arguments.` };
  }

  const prompt = trimmed.slice(head.length).trim();
  switch (head.toLowerCase()) {
    case "obamatext":
      return prompt
        ? { kind: "command", command: { name: "text", prompt } }
        : { kind: "error", message: "Usage: `ObamaText <message>`" };
    case "obamashortcuts": {
      const action = (tail[0] ?? "toggle").toLowerCase();
      if (tail.length <= 1 && (action === "toggle" || action === "on" || action === "off" || action === "status")) {
        return { kind: "command", command: { name: "shortcuts", action } };
      }
      return { kind: "error", message: "Usage: `ObamaShortcuts [on|off|status|toggle]`" };
    }
    case "obamaimage":
      if (/^(?:--)?recreate(?:\s|$)/i.test(prompt)) {
        return { kind: "command", command: { name: "image", recreate: true, prompt: prompt.replace(/^(?:--)?recreate/i, "").trim() } };
      }
      return prompt
        ? { kind: "command", command: { name: "image", prompt } }
        : { kind: "error", message: "Usage: `ObamaImage <prompt>`" };
    case "obamaspeak":
      return prompt
        ? { kind: "command", command: { name: "speak", prompt } }
        : { kind: "error", message: "Usage: `ObamaSpeak <message>`" };
    case "obamavoice":
      return parseVoice(tail);
    case "obamaphone": {
      const action = tail[0]?.toLowerCase() ?? "help";
      if ((action === "show" || action === "reset" || action === "help") && tail.length <= 1) return { kind: "command", command: { name: "phone", action } };
      if ((action === "greeting" || action === "personality" || action === "voice") && tail.length > 1) {
        return { kind: "command", command: { name: "phone", action, value: prompt.slice(tail[0]!.length).trim() } };
      }
      return { kind: "error", message: "Invalid phone command." };
    }
    case "obamainstructions":
      return parseInstructions(trimmed, head, tail);
    case "obamamemory":
      return parseMemory(tail);
    case "obamaconversation":
    case "obamaconversationmode":
      return parseConversation(tail);
    case "obamadmall":
      return parseDmAll(prompt);
    case "obamadm":
      return parseDm(prompt);
    default:
      return {
        kind: "error",
        message: "Unknown Obama command. Type `ObamaHelp` for the command list.",
      };
  }
}

function parseVoice(args: string[]): ParseResult {
  const action = args[0]?.toLowerCase();
  const choice = args[1]?.toLowerCase();
  if (action === "piper" && args.length <= 2) {
    return { kind: "command", command: { name: "voice", action, voice: choice ?? "list" } };
  }
  if (action === "engine" && args.length <= 2) {
    const engine = choice ?? "status";
    if (engine === "cartesia" || engine === "piper" || engine === "status") {
      return { kind: "command", command: { name: "voice", action, engine } };
    }
  }
  if (action === "model" && args.length <= 2) {
    const mode = choice ?? "status";
    if (mode === "current" || mode === "worst" || mode === "toggle" || mode === "status") {
      return { kind: "command", command: { name: "voice", action, mode } };
    }
  }
  if (action === "emotion" && args.length <= 2) {
    const emotion = choice === "reset" ? "auto" : choice ?? "list";
    if (emotion === "auto" || emotion === "list" || isSpeechEmotion(emotion)) {
      return { kind: "command", command: { name: "voice", action, emotion } };
    }
  }

  if (action === "list" && args.length === 1) {
    return { kind: "command", command: { name: "voice", action: "list" } };
  }
  if (action === "reset" && args.length === 1) {
    return { kind: "command", command: { name: "voice", action: "reset" } };
  }
  if ((action === "set" || action === "remove") && args.length === 2 && args[1]) {
    return {
      kind: "command",
      command: { name: "voice", action, alias: args[1] },
    };
  }
  if (action === "add" && args.length === 3 && args[1] && args[2]) {
    return {
      kind: "command",
      command: { name: "voice", action: "add", alias: args[1], voiceId: args[2] },
    };
  }
  return {
    kind: "error",
    message:
      "Usage: `ObamaVoice engine [cartesia|piper|status]`, `ObamaVoice piper [list|<voice>]`, `ObamaVoice model [current|worst|toggle|status]`, `ObamaVoice emotion [list|auto|<emotion>]`, `ObamaVoice list`, `ObamaVoice set <name>`, `ObamaVoice add <name> <Cartesia voice ID>`, `ObamaVoice remove <name>`, or `ObamaVoice reset`.",
  };
}

function parseInstructions(content: string, head: string, args: string[]): ParseResult {
  const action = args[0]?.toLowerCase();
  if ((action === "show" || action === "reset") && args.length === 1) {
    return { kind: "command", command: { name: "instructions", action } };
  }
  if (action === "set" && args.length >= 2) {
    const prefixLength = head.length + content.slice(head.length).search(/\S/) + 3;
    const instructions = content.slice(prefixLength).trim();
    if (instructions) {
      return {
        kind: "command",
        command: { name: "instructions", action: "set", instructions },
      };
    }
  }
  return {
    kind: "error",
    message:
      "Usage: `ObamaInstructions show`, `ObamaInstructions set <instructions>`, or `ObamaInstructions reset`.",
  };
}

function parseMemory(args: string[]): ParseResult {
  const action = args[0]?.toLowerCase();
  if (
    args.length === 1 &&
    (action === "on" || action === "off" || action === "status" || action === "clear")
  ) {
    return { kind: "command", command: { name: "memory", action } };
  }
  return {
    kind: "error",
    message: "Usage: `ObamaMemory on`, `off`, `status`, or `clear`.",
  };
}

function parseConversation(args: string[]): ParseResult {
  const action = args[0]?.toLowerCase();
  if ((action === "off" || action === "status") && args.length === 1) {
    return { kind: "command", command: { name: "conversation", action } };
  }
  if (action === "on" && args.length >= 1 && args.length <= 3) {
    const command: Extract<BotCommand, { name: "conversation"; action: "on" }> = {
      name: "conversation",
      action: "on",
    };
    const chance = args[1];
    const cooldown = args[2];
    if (chance !== undefined) {
      const value = Number(chance);
      if (!/^(?:\d+(?:\.\d*)?|\.\d+)$/.test(chance) || value <= 0 || value > 100) {
        return { kind: "error", message: "Conversation chance must be greater than 0 and at most 100 percent." };
      }
      command.chancePercent = value;
    }
    if (cooldown !== undefined) {
      const value = Number(cooldown);
      if (!/^\d+$/.test(cooldown) || !Number.isSafeInteger(value) || value > 86_400) {
        return { kind: "error", message: "Conversation cooldown must be a whole number from 0 through 86400 seconds." };
      }
      command.cooldownSeconds = value;
    }
    return { kind: "command", command };
  }
  return {
    kind: "error",
    message: "Usage: `ObamaConversation on [chance-percent] [cooldown-seconds]`, `ObamaConversation off`, or `ObamaConversation status`.",
  };
}

function parseDm(prompt: string): ParseResult {
  const match = /^(?:<@!?(\d{17,20})>|(\d{17,20}))\s+([\s\S]+)$/.exec(prompt);
  const text = match?.[3]?.trim();
  if (!match || !text) {
    return { kind: "error", message: "Usage: `ObamaDM <@person or user ID> <message>`" };
  }
  if (text.length > 2_000) {
    return { kind: "error", message: "DM messages must be 2000 characters or fewer." };
  }
  return { kind: "command", command: { name: "dm", userId: (match[1] ?? match[2])!, text } };
}

function parseDmAll(text: string): ParseResult {
  const action = text.toLowerCase();
  if (action === "status" || action === "cancel") {
    return { kind: "command", command: { name: "dm-all", action } };
  }
  if (!text) {
    return {
      kind: "error",
      message: "Usage: `ObamaDMAll <message>`, `ObamaDMAll status`, or `ObamaDMAll cancel`.",
    };
  }
  if (text.length > 1_800) {
    return { kind: "error", message: "DM announcements must be 1800 characters or fewer." };
  }
  return { kind: "command", command: { name: "dm-all", action: "send", text } };
}

export interface WakeMatch {
  woke: boolean;
  prompt: string;
}

export interface MentionMatch {
  mentioned: boolean;
  prompt: string;
}

/** Matches the bot's own user mention anywhere, retaining all other message text. */
export function matchBotMention(content: string, botUserId: string): MentionMatch {
  if (!botUserId) {
    return { mentioned: false, prompt: "" };
  }
  const escapedId = botUserId.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const mention = new RegExp(`<@!?${escapedId}>`, "g");
  return mention.test(content)
    ? { mentioned: true, prompt: content.replace(mention, "").trim() }
    : { mentioned: false, prompt: "" };
}

export function matchWakeWord(transcript: string, wakeWord: string): WakeMatch {
  const name = wakeWord.trim();
  if (!name) {
    return { woke: false, prompt: "" };
  }
  const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const wordCharacters = "\\p{L}\\p{N}\\p{M}_";
  const leading = transcript.match(
    new RegExp(`^\\s*(?:(?:hey|okay|ok)\\s+)?${escaped}(?![${wordCharacters}])[\\s,.:;!?—–-]*(.*)$`, "isu"),
  );
  if (leading) {
    return { woke: true, prompt: (leading[1] ?? "").trim() };
  }

  // Keep the whole question when the name follows any meaningful speech.
  const anywhere = new RegExp(`(?:^|[^${wordCharacters}])${escaped}(?![${wordCharacters}])`, "iu");
  return anywhere.test(transcript)
    ? { woke: true, prompt: transcript.trim() }
    : { woke: false, prompt: "" };
}

/** Only an explicit, short wake-name stop request can interrupt playback. */
export function isVoiceStop(transcript: string, wakeWord: string): boolean {
  const wake = matchWakeWord(transcript, wakeWord);
  if (!wake.woke) return false;
  const escaped = wakeWord.trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const prompt = wake.prompt.replace(new RegExp(`(?:[,\\s]+)${escaped}[.!?]*$`, "iu"), "");
  return /^(?:please\s+)?(?:stop|stop talking|stop speaking|be quiet|cancel)(?:\s+please)?[.!?,]*$/i.test(prompt.trim());
}

/** Extract instructions after the spoken command, wherever it occurs. */
export function matchVoiceInstructions(transcript: string, wakeWord: string): string | null {
  const name = wakeWord.trim();
  if (!name) return null;
  const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const separator = "[\\s,.:;!?—–-]+";
  const match = new RegExp(
    `(?:^|[^\\p{L}\\p{N}\\p{M}_])${escaped}${separator}instructions${separator}set(?![\\p{L}\\p{N}\\p{M}_])[\\s,.:;!?—–-]*`,
    "iu",
  ).exec(transcript);
  return match ? transcript.slice(match.index + match[0].length).trim() : null;
}
