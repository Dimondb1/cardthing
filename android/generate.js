// Write the Android project for the Play app from twa-manifest.json (build.sh runs this).
//   node generate.js <twa-manifest.json> <folder to write> [where to fetch the pictures from]
// The project is Bubblewrap's own template for a Trusted Web Activity, the kind of app Google documents for a site
// opened full screen from its icon: nothing of ours to maintain but the settings in twa-manifest.json. The pictures
// are fetched from the live site, or from the third argument (a local copy of the site, before a first deploy).
const path = require("path");
const fs = require("fs");
const { TwaGenerator, TwaManifest, ConsoleLog } = require("@bubblewrap/core");

(async () => {
  const [source, target, pictures] = process.argv.slice(2);
  if (!source || !target) throw new Error("usage: node generate.js <twa-manifest.json> <folder> [pictures from]");
  const settings = JSON.parse(fs.readFileSync(source, "utf8"));
  if (pictures) {
    const local = (url) => url && url.replace(`https://${settings.host}`, pictures.replace(/\/$/, ""));
    for (const key of ["iconUrl", "maskableIconUrl"]) settings[key] = local(settings[key]);
    for (const shortcut of settings.shortcuts || []) shortcut.chosenIconUrl = local(shortcut.chosenIconUrl);
  }
  const manifest = new TwaManifest(settings);
  const problem = manifest.validate();
  if (problem) throw new Error(`twa-manifest.json: ${problem}`);
  fs.mkdirSync(target, { recursive: true });
  const generator = new TwaGenerator();
  await generator.removeTwaProject(target);
  await generator.createTwaProject(path.resolve(target), manifest, new ConsoleLog("generate"));
  console.log(`Android project written to ${path.resolve(target)}`);
})().catch((error) => { console.error(error.message || error); process.exit(1); });
