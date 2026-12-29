import { readFile, readdir, writeFile } from "node:fs/promises";
import path from "node:path";
import yaml from "js-yaml";
import sharp from "sharp";

let source = await readFile("diario-do-explorador_novo.html", "utf8");
const stampFiles = (await readdir("assets/Stamps/countries/web"))
    .filter((name) => /^\d{3}_[^.]+\.svg$/i.test(name))
    .sort();
const stampEntries = stampFiles.map((name) => [name.slice(4, -4).toLowerCase(), name]);
const stamps = Object.fromEntries(stampEntries);
if (Object.keys(stamps).length !== stampEntries.length) {
    throw new Error("Existem carimbos com o mesmo nome de destino.");
}
const stampPattern = /const countryStamps=\{[^\n]*\};/;
if (!stampPattern.test(source)) throw new Error("Lista de carimbos não encontrada no diário.");
source = source.replace(stampPattern, () => `const countryStamps=${JSON.stringify(stamps)};`);
const start = source.indexOf("const E=") + "const E=".length;
const end = source.indexOf(", M=", start);
if (start < "const E=".length || end < 0) throw new Error("Dados do diário não encontrados");
const entries = JSON.parse(source.slice(start, end));
const existing = new Set(entries.map((entry) => entry.id));

for (const filename of await readdir("src/content/panoramas")) {
    if (!filename.endsWith(".md")) continue;
    const id = filename.slice(0, -3);
    if (existing.has(id)) continue;
    const document = await readFile(path.join("src/content/panoramas", filename), "utf8");
    const match = document.match(/^---\s*\r?\n([\s\S]*?)\r?\n---\s*(?:\r?\n|$)([\s\S]*)$/);
    if (!match) throw new Error(`Entrada inválida: ${filename}`);
    const data = yaml.load(match[1], { schema: yaml.JSON_SCHEMA });
    if (!Number.isFinite(data.latitude) || !Number.isFinite(data.longitude)) {
        throw new Error(`Entrada sem coordenadas: ${filename}`);
    }
    const imagePath = path.resolve("src/content/panoramas", data.image);
    const image = await readFile(imagePath);
    const { width, height } = await sharp(image).metadata();
    entries.push({
        id, t: [data.title, data.titleEn || data.title],
        c: [data.country, data.countryEn || data.country],
        date: String(data.date).slice(0, 10), lat: data.latitude, lon: data.longitude,
        alt: [data.alt, data.altEn || data.alt], note: [match[2].trim(), data.noteEn || match[2].trim()],
        w: width, h: height, src: `data:image/webp;base64,${image.toString("base64")}`,
        ...(data.stamp ? { stamp: data.stamp } : {}),
    });
}
entries.sort((a, b) => a.date.localeCompare(b.date));
await writeFile("dist/index.html", source.slice(0, start) + JSON.stringify(entries) + source.slice(end));
