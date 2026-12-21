import {readFile, writeFile} from 'node:fs/promises';
import {join} from 'node:path';
const [port, url, directory] = process.argv.slice(2);
const {frames} = JSON.parse(await readFile(join(directory, 'selection.json'), 'utf8'));
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
const ws = new WebSocket(targets[0].webSocketDebuggerUrl);
await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
let seq = 0; const pending = new Map(); const errors = [];
const note = text => { if (text && errors.length < 5) errors.push(String(text).slice(0, 500)); };
ws.onmessage = event => {
  const message = JSON.parse(event.data);
  if (pending.has(message.id)) { pending.get(message.id)(message); pending.delete(message.id); }
  if (message.method === 'Runtime.exceptionThrown') note(message.params.exceptionDetails.exception?.description ?? message.params.exceptionDetails.text);
  if (message.method === 'Runtime.consoleAPICalled' && message.params.type === 'error') note(message.params.args.map(arg => arg.value ?? arg.description ?? '').join(' '));
};
const send = (method, params = {}) => new Promise((resolve, reject) => { const id = ++seq; pending.set(id, m => m.error ? reject(Error(m.error.message)) : resolve(m.result)); ws.send(JSON.stringify({id, method, params})); });
const read = async expression => (await send('Runtime.evaluate', {expression, returnByValue: true})).result.value;
const fail = message => { console.error(errors.length ? `${message}; browser errors: ${errors.join(' | ')}` : message); process.exit(1); };
const wait = async (expression, tries, message) => {
  for (let i = 0; i < tries; i++) {
    const error = await read('window.godotReviewError || null');
    if (error) fail(`Godot: ${error}`);
    const value = await read(expression);
    if (value) return value;
    await delay(100);
  }
  fail(message);
};
await send('Page.enable'); await send('Runtime.enable'); await send('Page.navigate', {url});
const scene = await wait('window.godotReviewReady || null', 600, 'The Godot scene did not start within 60 seconds');
await delay(500);
for (const [index, {name}] of frames.entries()) {
  await send('Runtime.evaluate', {expression: `window.godotReviewFrame = null; window.godotReviewShow(${index});`});
  const state = await wait(`window.godotReviewFrame?.name === ${JSON.stringify(name)} ? window.godotReviewFrame : null`, 100, `Godot did not draw ${name} within 10 seconds`);
  const screenshot = await send('Page.captureScreenshot', {format: 'png'});
  await writeFile(join(directory, `${name}.png`), Buffer.from(screenshot.data, 'base64'));
  await writeFile(join(directory, `${name}.json`), JSON.stringify(state));
}
await writeFile(join(directory, 'scene.json'), JSON.stringify(scene));
ws.close();
