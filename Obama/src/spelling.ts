import { readFileSync } from "node:fs";

// Use the shared English list only. The US and GB lists flag regional variants.
function loadMisspellings(): Set<string> {
  const base = import.meta.resolve("@cspell/dict-en-common-misspellings");
  const data = readFileSync(new URL("dict/dict-en.json", base), "utf8");
  const { suggestWords, flagWords } = JSON.parse(data).dictionaryDefinitions[0];
  // Short strings in chat are often shorthand, names or acronyms.
  const words = new Set([
    "teh", "hte", "adn", "taht", "thsi", "tihs", "waht", "tehm", "wiht", "alot", "helo", "tset", "quik",
    "hlelo", "helllo", "mispeling", "msitake", "mistkae", "mistke", "misteak", "spellling",
    "discrod", "dicsord",
  ]);
  const casual = new Set(["youre", "wheres", "anddd"]);
  for (const entry of [...suggestWords, ...flagWords] as string[]) {
    const [word, correction] = entry.split("->");
    if (!word || !correction || word.length < 5 || casual.has(word)) continue;
    // Ignore omitted apostrophes, dropped final g's and stretched endings.
    if (correction.includes("'") || correction === word + "g") continue;
    if (/(.)\1$/.test(word) && correction === word.slice(0, -1)) continue;
    words.add(word);
  }
  return words;
}

const misspellings = loadMisspellings();

export function countSpellingMistakes(content: string): number {
  const prose = content
    .replace(/```[\s\S]*?(?:```|$)|`[^`\n]*`/g, " ")
    .replace(/^[ \t]*>>>\s[\s\S]*|^[ \t]*>\s.*$/gm, " ")
    .replace(/<[^<>\n]+>|:\w+:/g, " ")
    .replace(/\b(?:https?:\/\/|www\.)\S+|\b[\w.+-]+@[\w.-]+|\b[\w-]+\.[a-z]{2,}\b\S*/gi, " ");
  let count = 0;
  for (const token of prose.match(/[\p{L}\p{M}\p{N}_'’@#]+/gu) ?? []) {
    if (misspellings.has(token.toLowerCase())) count++;
  }
  return count;
}
