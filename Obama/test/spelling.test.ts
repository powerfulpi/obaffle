import assert from "node:assert/strict";
import { it } from "node:test";
import { AttachmentBuilder, MessagePayload, MessageType, PermissionFlagsBits, PermissionsBitField } from "discord.js";
import { ObamaBot } from "../src/bot.js";
import { countSpellingMistakes } from "../src/spelling.js";

it("recognizes common English misspellings as whole words in chat", () => {
  for (const text of [
    "I made a **speling** mistake.", "TEH!", "Definately.", "I recieved it",
    "my freind", "that was embarassing", "minor mistkae", "https://example.org but thier site works",
    "> no typo here\nthis is wierd",
  ]) assert.equal(countSpellingMistakes(text), 1, text);
});

it("leaves unfamiliar words, casual chat, markup and regional spellings alone", () => {
  for (const text of [
    "minor spelling mistake", "Aiden Shantry Obaffle", "colour favourite centre", "bruh im goin rn lol",
    "youre right i didnt think theyre workin", "éteh teh42 _teh_user @teh #teh",
    "https://example.org/teh example.net/speling teh@example.net", "<:speling:1234> :teh: <@1234>",
    "`teh`\n```txt\nspeling\n```", "> teh\nokay", ">>> teh\nspeling",
  ]) assert.equal(countSpellingMistakes(text), 0, text);
});

function fixture() {
  const replies: { files: AttachmentBuilder[]; allowedMentions: unknown; content?: string }[] = [];
  const commands: string[] = [];
  let ambient = 0;
  const bot = Object.assign(Object.create(ObamaBot.prototype), {
    settings: { get: () => ({ shortcutsEnabled: false }) },
    client: { user: { id: "123" } },
    conversationMode: { async handleMessage() { ambient++; } },
    async executeCommand(_message: unknown, command: { name: string }) { commands.push(command.name); },
    logger: { warn() {} },
  });
  const permissions = new PermissionsBitField([
    PermissionFlagsBits.ViewChannel, PermissionFlagsBits.SendMessages,
    PermissionFlagsBits.ReadMessageHistory, PermissionFlagsBits.AttachFiles,
  ]);
  const message = {
    client: bot.client, author: { bot: false }, member: {}, inGuild: () => true,
    type: MessageType.Default, content: "teh", channelId: "chat",
    channel: { isThread: () => false, permissionsFor: () => permissions },
    async reply(options: typeof replies[number]) { replies.push(options); },
  };
  return { bot, message, replies, commands, permissions, ambient: () => ambient };
}

it("sends a separate JPEG for every occurrence, including repeats and back-to-back messages", async () => {
  const { bot, message, replies, ambient } = fixture();
  await bot.handleMessage({ ...message, content: "teh TEH speling https://example.org/teh" });
  assert.equal(replies.length, 3);
  await bot.handleMessage({ ...message, type: MessageType.Reply, content: "my freind" });
  assert.equal(replies.length, 4);
  assert.equal(ambient(), 0);
  for (const reply of replies) {
    assert.equal(reply.content, undefined);
    assert.deepEqual(reply.allowedMentions, { parse: [], repliedUser: false });
    assert.equal(reply.files.length, 1);
    const file = await MessagePayload.resolveFile(reply.files[0]!.attachment);
    assert.equal(file.name, "minor-spelling-mistake.jpg");
    assert.ok(Buffer.isBuffer(file.data) && file.data.readUInt16BE() === 0xffd8);
  }
});

it("stops if a reply fails without adding an ambient response after a successful upload", async () => {
  const { bot, message, ambient } = fixture();
  let attempts = 0;
  await bot.handleMessage({
    ...message, content: "teh teh teh",
    async reply() { if (++attempts === 2) throw new Error("Original message deleted"); },
  });
  assert.equal(attempts, 2);
  assert.equal(ambient(), 0);
});

it("respects ordinary command routing, human guild messages and thread permissions", async () => {
  const { bot, message, replies, commands, permissions } = fixture();
  for (const overrides of [
    { content: "ObamaText teh" }, { content: "<@123> teh" }, { author: { bot: true } },
    { webhookId: "hook" }, { system: true }, { inGuild: () => false }, { member: null },
  ]) await bot.handleMessage({ ...message, ...overrides });
  assert.deepEqual(commands, ["text", "text"]);
  permissions.remove(PermissionFlagsBits.AttachFiles);
  await bot.handleMessage(message);
  permissions.add(PermissionFlagsBits.AttachFiles);
  message.channel.isThread = () => true;
  await bot.handleMessage(message);
  assert.equal(replies.length, 0);
  permissions.remove(PermissionFlagsBits.SendMessages).add(PermissionFlagsBits.SendMessagesInThreads);
  await bot.handleMessage(message);
  assert.equal(replies.length, 1);
});

it("keeps the joke out of ObamaHelp", async () => {
  const parts: string[] = [];
  const capture = async (text: string) => { parts.push(text); };
  const methods = ObamaBot.prototype as unknown as { executeCommand(message: unknown, command: unknown): Promise<void> };
  await methods.executeCommand.call({ config: { wakeWord: "Obama" } },
    { reply: capture, channel: { send: capture } }, { name: "help" });
  assert.match(parts.join(""), /ObamaText/);
  assert.doesNotMatch(parts.join(""), /spell|typo|mistake/i);
});
