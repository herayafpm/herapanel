import { build } from "esbuild";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.dirname(fileURLToPath(import.meta.url));
const assets = path.join(root, "assets");
fs.rmSync(assets, { recursive: true, force: true });
await build({
  absWorkingDir: root,
  entryPoints: [path.join(root, "src.tsx")],
  outdir: root,
  entryNames: "app",
  chunkNames: "assets/chunks/[name]-[hash]",
  assetNames: "assets/[name]-[hash]",
  publicPath: "/",
  bundle: true,
  splitting: true,
  minify: true,
  format: "esm",
  jsx: "automatic",
  logLevel: "info",
});
const publicDir = path.join(root, "public");
if (fs.existsSync(publicDir)) fs.cpSync(publicDir, assets, { recursive: true });
