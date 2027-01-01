// Prints every HTML file of a folder to PDF with Chromium (see evaluation/scripts/anypdf.py).
//   docker run --rm -v <repo>/evaluation:/work -w /app askdesk-playwright node /work/scripts/render.mjs /work/anypdf/11
import { readdirSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";

const { chromium } = createRequire(process.cwd() + "/")("@playwright/test");
const folder = process.argv[2];
const browser = await chromium.launch();
const page = await browser.newPage();
for (const file of readdirSync(folder).filter((f) => f.endsWith(".html"))) {
  await page.goto("file://" + join(folder, file));
  await page.pdf({ path: join(folder, file.replace(/html$/, "pdf")), preferCSSPageSize: true, printBackground: true });
}
await browser.close();
