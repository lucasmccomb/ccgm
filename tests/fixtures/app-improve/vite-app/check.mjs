// The fixture's lint and test scripts: fast, no dependencies.
import { readFileSync, readdirSync } from 'node:fs';

const mode = process.argv[2];
if (mode === 'lint') {
  for (const name of readdirSync(new URL('./src/', import.meta.url))) {
    if (readFileSync(new URL(`./src/${name}`, import.meta.url), 'utf8').includes('debugger')) {
      console.error(`lint: src/${name} contains debugger`);
      process.exit(1);
    }
  }
} else if (mode === 'test') {
  const { message } = await import('./src/message.js');
  if (typeof message !== 'string' || !message.trim()) {
    console.error('test: message must be a non-empty string');
    process.exit(1);
  }
} else {
  console.error('usage: node check.mjs lint|test');
  process.exit(2);
}
console.log(`${mode}: ok`);
