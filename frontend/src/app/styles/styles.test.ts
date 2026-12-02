import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// A source scan of the style files: the split, the tokens and the colour literals.

const stylesDir = path.dirname(fileURLToPath(import.meta.url));
const appDir = path.dirname(stylesDir);
const srcDir = path.dirname(appDir);

const STYLE_FILES = [
  "tokens",
  "base",
  "components",
  "chat",
  "people",
  "import-review",
  "library",
  "inventory",
  "dictionary",
];

/**
 * Colour literals still written outside tokens.css, per file (path relative to src/).
 * Each batch that moves an area onto the tokens removes its entries; the list ends empty.
 */
const ALLOWED_LITERALS: Record<string, string[]> = {
  "app/styles/chat.css": ["#dc2626", "#dc2626", "#dc262614", "#fff", "rgb(0 0 0 / 0.4)", "rgb(0 0 0 / 0.4)"],
  "app/styles/dictionary.css": ["#8883"],
  "app/styles/import-review.css": ["#8884", "#8886", "#d97706", "#d9770614"],
  "app/styles/library.css": ["#d64545"],
  "app/styles/people.css": ["rgb(0 0 0 / 0.12)"],
};

/** Style files already moved onto the tokens: no raw font size, padding, margin or gap. */
const MOVED_FILES = ["base", "components"];

function read(file: string): string {
  return fs.readFileSync(file, "utf8");
}

function walk(dir: string): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    return entry.isDirectory() ? walk(full) : [full];
  });
}

/** Hex, rgb() and hsl() colours in declaration values; comments and selectors are skipped. */
function colourLiterals(text: string): string[] {
  const code = text.replace(/\/\*[\s\S]*?\*\//g, "");
  const found: string[] = [];
  for (const match of code.matchAll(/#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\([^)]*\)/g)) {
    found.push(match[0]);
  }
  return found.sort();
}

/** The custom properties of the first `:root` block inside `block`. */
function rootProperties(block: string): Record<string, string> {
  const body = block.match(/:root\s*\{([^}]*)\}/)?.[1] ?? "";
  const props: Record<string, string> = {};
  for (const match of body.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) {
    props[match[1]] = match[2].trim();
  }
  return props;
}

function tokens() {
  const text = read(path.join(stylesDir, "tokens.css"));
  const darkStart = text.indexOf("@media (prefers-color-scheme: dark)");
  return { light: rootProperties(text.slice(0, darkStart)), dark: rootProperties(text.slice(darkStart)) };
}

function luminance(hex: string): number {
  const value = hex.replace("#", "");
  const full = value.length === 3 ? [...value].map((c) => c + c).join("") : value;
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16) / 255);
  const channel = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

describe("style files", () => {
  it("globals.css only imports the area files, tokens first", () => {
    const text = read(path.join(appDir, "globals.css")).replace(/\/\*[\s\S]*?\*\//g, "");
    const imports = [...text.matchAll(/@import\s+"\.\/styles\/([\w-]+)\.css";/g)].map((m) => m[1]);
    expect(imports).toEqual(STYLE_FILES);
    // Nothing else is left in globals.css.
    expect(text.replace(/@import[^;]*;/g, "").trim()).toBe("");
    const onDisk = fs
      .readdirSync(stylesDir)
      .filter((name) => name.endsWith(".css"))
      .map((name) => name.replace(/\.css$/, ""));
    expect(onDisk.sort()).toEqual([...STYLE_FILES].sort());
  });

  it("tokens.css defines the type scale, spacing, radius and control heights", () => {
    const { light } = tokens();
    expect(light).toMatchObject({
      "--fs-xs": "0.75rem",
      "--fs-sm": "0.875rem",
      "--fs-md": "1rem",
      "--fs-lg": "1.125rem",
      "--fs-xl": "1.5rem",
      "--sp-1": "0.25rem",
      "--sp-2": "0.5rem",
      "--sp-3": "0.75rem",
      "--sp-4": "1rem",
      "--sp-5": "1.5rem",
      "--radius-control": "6px",
      "--radius-notice": "8px",
      "--radius-card": "10px",
      "--control-height": "2.25rem",
      "--control-height-small": "1.75rem",
    });
  });

  it("tokens.css defines the notice colours for light and dark", () => {
    const { light, dark } = tokens();
    expect(light).toMatchObject({
      "--info": "#2563eb",
      "--warning": "#b45309",
      "--danger": "#b42323",
      "--success": "#2f6f4f",
    });
    expect(dark).toMatchObject({
      "--info": "#7aa7f7",
      "--warning": "#f5b547",
      "--danger": "#f17b7b",
      "--success": "#6cc497",
    });
  });

  it("notice colours and text on danger read at 4.5:1 or more", () => {
    for (const theme of Object.values(tokens())) {
      const all = { ...tokens().light, ...theme };
      for (const kind of ["--info", "--warning", "--danger", "--success"]) {
        for (const surface of ["--card", "--background"]) {
          expect(contrast(all[kind], all[surface]), `${kind} on ${surface}`).toBeGreaterThanOrEqual(4.5);
        }
      }
      expect(contrast(all["--danger-text"], all["--danger"])).toBeGreaterThanOrEqual(4.5);
    }
  });

  it.each(MOVED_FILES)("%s.css sizes its text and spacing only with the tokens", (name) => {
    const code = read(path.join(stylesDir, `${name}.css`)).replace(/\/\*[\s\S]*?\*\//g, "");
    const raw: string[] = [];
    const declarations = /(?:^|[;{\s])((?:font-size|padding|margin|gap|row-gap|column-gap)[\w-]*)\s*:\s*([^;}]+)/g;
    for (const match of code.matchAll(declarations)) {
      // Each part is a token, 0 or auto; -1px is the visually-hidden helper's margin.
      const parts = match[2].trim().split(/\s+/);
      if (!parts.every((part) => /^(?:var\(--(?:fs-[a-z]+|sp-\d)\)|0|auto|inherit|-1px)$/.test(part))) {
        raw.push(`${match[1]}: ${match[2].trim()}`);
      }
    }
    expect(raw).toEqual([]);
  });

  it("holds no colour literal outside tokens.css except the listed ones", () => {
    const found: Record<string, string[]> = {};
    for (const file of walk(srcDir)) {
      const rel = path.relative(srcDir, file).split(path.sep).join("/");
      const scanned = /\.css$/.test(rel) || (/\.tsx?$/.test(rel) && !/\.test\.tsx?$/.test(rel));
      if (!scanned || rel === "app/styles/tokens.css") continue;
      const literals = colourLiterals(read(file));
      if (literals.length > 0) found[rel] = literals;
    }
    const allowed = Object.fromEntries(
      Object.entries(ALLOWED_LITERALS).map(([file, list]) => [file, [...list].sort()]),
    );
    expect(found).toEqual(allowed);
  });
});
