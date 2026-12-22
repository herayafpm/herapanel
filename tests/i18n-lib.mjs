// Finds translatable text in ui/*.ts(x) using prettier's TypeScript parser (no extra dependency).
// Source text is Indonesian and doubles as the translation key: t("Simpan") -> en["Simpan"].
import * as ts from "../ui/node_modules/prettier/plugins/typescript.mjs";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const uiDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../ui");
export const sources = () => fs.readdirSync(uiDir).filter((f) => /\.tsx?$/.test(f) && !["en.ts", "i18n.ts"].includes(f)).sort();
const TEXT_ATTRS = new Set(["placeholder", "aria-label", "title", "alt", "label"]);
const hasLetters = (s) => /\p{L}/u.test(s);
/** Strings that look like text but are data or names that read the same in both languages. */
export const neutral = new Set(JSON.parse(fs.readFileSync(path.join(uiDir, "../tests/i18n-neutral.json"), "utf8")));

function walk(node, ancestors, visit) {
  if (!node || typeof node.type !== "string") return;
  visit(node, ancestors);
  ancestors.push(node);
  for (const [key, value] of Object.entries(node)) {
    if (key === "parent" || key === "loc" || key === "range") continue;
    if (Array.isArray(value)) value.forEach((v) => walk(v, ancestors, visit));
    else if (value && typeof value === "object") walk(value, ancestors, visit);
  }
  ancestors.pop();
}

export function scan(file) {
  const src = fs.readFileSync(path.join(uiDir, file), "utf8");
  const ast = ts.parsers.typescript.parse(src, { filepath: file });
  const keys = [], raw = [], topLevel = [], dynamic = [];
  const line = (n) => src.slice(0, n.range[0]).split("\n").length;
  walk(ast, [], (node, anc) => {
    const parent = anc[anc.length - 1];
    const inFunction = anc.some((n) => /Function/.test(n.type));
    const inT = anc.some((n) => n.type === "CallExpression" && n.callee.type === "Identifier" && n.callee.name === "t");
    if (node.type === "CallExpression" && node.callee.type === "Identifier" && node.callee.name === "t") {
      const arg = node.arguments[0];
      if (arg?.type === "Literal" && typeof arg.value === "string") {
        keys.push({ key: arg.value, line: line(node) });
        if (!inFunction) topLevel.push({ key: arg.value, line: line(node) });
      } else if (arg && ["TemplateLiteral", "BinaryExpression"].includes(arg.type)) dynamic.push({ line: line(node) });
    }
    if (inT) return;
    const add = (kind, text, n) => raw.push({ kind, text, line: line(n), range: n.range, inFunction });
    if (node.type === "JSXText" && hasLetters(node.value)) add("text", node.value.replace(/\s+/g, " ").trim(), node);
    if (node.type === "JSXAttribute" && TEXT_ATTRS.has(node.name.name) && node.value?.type === "Literal" && hasLetters(node.value.value))
      add("attr", node.value.value, node.value);
    if (node.type === "Literal" && typeof node.value === "string" && parent) {
      const p = parent.type;
      if (["ImportDeclaration", "ExportAllDeclaration", "ExportNamedDeclaration", "JSXAttribute", "TSLiteralType", "SwitchCase", "MemberExpression", "TSEnumMember"].includes(p)) return;
      if (p === "Property" && parent.key === node && !parent.computed) return;
      if (p === "BinaryExpression" && /^[!=]==?$/.test(parent.operator)) return;
      const s = node.value;
      if (hasLetters(s) && /[A-Z]|\s/.test(s) && /\p{L}{3}/u.test(s) && !/^[a-z0-9_.:/#-]+$/.test(s)) add("string", s, node);
    }
    if (node.type === "TemplateLiteral" && parent?.type !== "TaggedTemplateExpression") {
      const text = node.quasis.map((q) => q.value.cooked).join("{}");
      if (/\p{L}{3}/u.test(text) && !/^[a-z0-9_.:/#{}?=&-]+$/.test(text)) add("template", text, node);
    }
  });
  // Text outside any function is label data (translated where it is shown), so it only needs a dictionary entry.
  // monitoringLogic.ts returns labels that the screen translates; noticeAudit.ts builds CSV exports,
  // which stay Indonesian on purpose so files from different users stay comparable.
  const pending = file === "noticeAudit.ts" ? raw.filter((r) => !r.inFunction) : raw.filter((r) => !neutral.has(r.text));
  if (file === "monitoringLogic.ts") for (const r of pending) r.inFunction = false;
  for (const r of pending) if (!r.inFunction && r.kind === "string") keys.push({ key: r.text, line: r.line, label: true });
  return { src, keys, raw: pending.filter((r) => r.inFunction || r.kind !== "string"), topLevel, dynamic };
}
