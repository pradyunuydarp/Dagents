// Citations for the deck. A string on a slide cites with {{key}} or {{key1,key2}},
// where each key is an entry of the paper's BibTeX file. Numbers follow the order in
// which the slides cite, and slides.js ends with the reference list. An unknown key
// stops the build.

const fs = require("fs");
const path = require("path");

const BIB = path.join(__dirname, "../../reports/dagents_survey_paper/dagents_survey_paper.bib");

// Combining marks for LaTeX accents, joined to the letter by normalize("NFC").
const MARKS = { "'": "\u0301", "`": "\u0300", '"': "\u0308", "^": "\u0302", "~": "\u0303", c: "\u0327", v: "\u030C" };
const LETTERS = { l: "ł", o: "ø", ss: "ß", i: "i", S: "§", ell: "ℓ" };

function plain(tex) {
  return tex
    .replace(/\\([`'"^~])\s*\{?\\?([A-Za-z])\}?/g, (_, m, ch) => ch + MARKS[m])
    .replace(/\\([cv])\s*\{([A-Za-z])\}/g, (_, m, ch) => ch + MARKS[m])
    .replace(/\\(ss|ell|S|l|o|i)(?![A-Za-z])\s*/g, (_, n) => LETTERS[n])
    .replace(/\\(?:url|texttt|textsubscript|emph|textit)\s*/g, "")
    .replace(/\\([&%_#$])/g, "$1")
    .replace(/[{}$]/g, "")
    .replace(/---?/g, "–")
    .replace(/~/g, " ")
    .replace(/\s+/g, " ")
    .normalize("NFC")
    .trim();
}

// Read `name = {value}` pairs, following nested braces; a bare word is taken as it is.
function fields(body) {
  const out = {};
  const re = /([A-Za-z]+)\s*=\s*/g;
  let m;
  while ((m = re.exec(body))) {
    let i = re.lastIndex;
    let value;
    if (body[i] === "{" || body[i] === '"') {
      const quote = body[i] === '"';
      let depth = quote ? 0 : 1;
      const start = ++i;
      for (; i < body.length; i++) {
        if (body[i] === "\\") { i++; continue; }
        if (body[i] === "{") depth++;
        else if (body[i] === "}") { depth--; if (!quote && depth === 0) break; }
        else if (quote && body[i] === '"' && depth === 0) break;
      }
      value = body.slice(start, i);
      re.lastIndex = i + 1;
    } else {
      value = body.slice(i).match(/^[^,\s}]*/)[0];
      re.lastIndex = i + value.length;
    }
    out[m[1].toLowerCase()] = value;
  }
  return out;
}

const entries = {};
for (const part of fs.readFileSync(BIB, "utf8").split(/^(?=@[A-Za-z]+\s*\{)/m)) {
  const m = part.match(/^@[A-Za-z]+\s*\{\s*([^,\s]+)\s*,/);
  if (m) entries[m[1]] = fields(part.slice(m[0].length));
}

const order = [];

function number(key) {
  if (!entries[key]) throw new Error(`no BibTeX entry for ${key}`);
  if (!order.includes(key)) order.push(key);
  return order.indexOf(key) + 1;
}

// "{{a,b}}" becomes "[1, 2]". Text without a token is returned unchanged.
function cite(str) {
  return String(str).replace(/\{\{([^}]+)\}\}/g, (_, keys) => `[${keys.split(",").map((k) => number(k.trim())).sort((a, b) => a - b).join(", ")}]`);
}

function authors(raw) {
  if (/^\{.*\}$/.test(raw.trim())) return plain(raw);
  const names = raw.split(/\s+and\s+/).map((n) => plain(n.split(",")[0]));
  if (names.length === 1) return names[0];
  if (names.length === 2 && names[1] !== "others") return names.join(" and ");
  return `${names[0]} et al.`;
}

function locator(e) {
  if (e.doi) return `doi:${e.doi.replace(/^https?:\/\/doi\.org\//, "").replace(/\\/g, "")}`;
  if (e.eprint) return `arXiv:${e.eprint}`;
  const url = (e.url || e.howpublished || e.note || "").match(/https?:\/\/[^\s}]+/);
  return url ? url[0].replace(/\\/g, "") : "";
}

function format(key) {
  const e = entries[key];
  const venue = e.journal || e.booktitle || e.school || e.publisher || "";
  const parts = [authors(e.author || e.editor), plain(e.title), venue && plain(venue), plain(e.year), locator(e)];
  return parts.filter(Boolean).map((p) => p.replace(/\.$/, "")).join(". ");
}

const list = () => order.map((key, i) => ({ n: i + 1, key, text: format(key) }));

module.exports = { cite, list };
