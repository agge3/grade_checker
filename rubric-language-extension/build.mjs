import { build } from "rolldown";

await build({
  input: {
    extension: "src/extension.ts",
    server: "src/server.ts",
    parser: "src/parser.ts",
    symbols: "src/symbols.ts",
  },
  output: {
    dir: "dist",
    format: "cjs",
    sourcemap: true,
  },
  external: ["vscode"],
});
