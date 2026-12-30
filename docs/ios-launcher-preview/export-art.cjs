// Render just the three static layers. All text, controls and layout are native.
const { chromium } = require("playwright-core");
const { join } = require("node:path");
const { homedir } = require("node:os");
const { pathToFileURL } = require("node:url");
const { mkdir, access } = require("node:fs/promises");

async function render() {
  const out = process.env.GOW3_LAUNCHER_ART || join(homedir(), "Library/Application Support/GOW3/Launcher");
  for (const name of ["menu.png"]) await access(join(__dirname, name));
  await mkdir(out, { recursive: true });
  const browser = await chromium.launch({ channel: "chrome" });
  try {
    const page = await browser.newPage({ viewport: {width: 1280, height: 589}, deviceScaleFactor: 2 });
    const errors = [];
    page.on("requestfailed", request => errors.push(request.url()));
    await page.goto(pathToFileURL(join(__dirname, "index.html")).href);
    await page.addStyleTag({content: "main {visibility:hidden}"});
    await page.screenshot({path: join(out, "Backdrop.jpg"), quality: 93});
    await page.addStyleTag({content: `
      body {background:transparent}
      .backdrop {display:none}
      .title, #play {visibility:visible}
      #play {color:transparent; text-shadow:none}
      #play::before, #play::after {visibility:hidden}
    `});
    await page.locator(".title").screenshot({path: join(out, "Title.png"), omitBackground: true});
    await page.locator("#play").screenshot({path: join(out, "Stroke.png"), omitBackground: true});
    if (errors.length) throw new Error(errors.join(", "));
    console.log(out);
  } finally {
    await browser.close();
  }
}
render().catch(error => { console.error(error); process.exitCode = 1; });
