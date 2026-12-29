'use strict';

// Command-line entry for generating an OpenHarmony project from a CardSpec
// file and a normalized telemetry parameter dictionary.

const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const { GenerationPipeline } = require('./generator/pipeline');

async function main() {
  const [command, specPath, dictionaryPath, outputPath] = process.argv.slice(2);
  if (command !== 'generate' || !specPath || !dictionaryPath || !outputPath) {
    console.error('用法：node src/cli.js generate <CardSpec.json> <param-dict.json> <输出目录>');
    process.exitCode = 2;
    return;
  }
  const [spec, dictionary] = await Promise.all([
    fs.readFile(path.resolve(specPath), 'utf8').then(JSON.parse),
    fs.readFile(path.resolve(dictionaryPath), 'utf8').then(JSON.parse)
  ]);
  const temporaryRoot = await fs.mkdtemp(path.join(os.tmpdir(), 'ohcg-cli-'));
  try {
    const pipeline = new GenerationPipeline({ rootDirectory: temporaryRoot, templateDirectory: path.resolve(__dirname, 'templates') });
    const result = await pipeline.generate({ projectId: 'cli-project', spec, dictionary, sdkVersion: '12' });
    const destination = path.resolve(outputPath);
    await fs.rm(destination, { recursive: true, force: true });
    await fs.mkdir(path.dirname(destination), { recursive: true });
    await fs.cp(result.outputDirectory, destination, { recursive: true });
    console.log(JSON.stringify({ outputDirectory: destination, checksum: result.checksum, files: result.manifest.files.length }, null, 2));
  } finally {
    await fs.rm(temporaryRoot, { recursive: true, force: true });
  }
}

main().catch((error) => { console.error(error.message); if (error.details) console.error(JSON.stringify(error.details, null, 2)); process.exitCode = 1; });
