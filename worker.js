// Motor de dibujo: el mismo Python que usa el PC, aparte para no congelar la página.
import { loadPyodide } from 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.mjs';

const MODULES = ['__init__', 'cloud', 'font', 'protocol', 'render', 'scenes'];

function paintEmoji(char) {
  if (typeof OffscreenCanvas === 'undefined') return new Uint8Array(160000);  // iOS antiguo: el texto sale sin el emoji
  const context = new OffscreenCanvas(200, 200).getContext('2d', { willReadFrequently: true });
  context.font = '109px "Segoe UI Emoji", "Noto Color Emoji", "Apple Color Emoji", sans-serif';
  context.textBaseline = 'middle';
  context.fillStyle = 'white';
  context.fillText(char, 20, 100);
  return new Uint8Array(context.getImageData(0, 0, 200, 200).data.buffer);
}

const engine = (async () => {
  const [python, ...sources] = await Promise.all([
    loadPyodide({ packages: ['pillow', 'pydantic'] }),
    ...MODULES.map(async name => {
      const response = await fetch(new URL(`py/${name}.py`, import.meta.url), { cache: 'no-cache' });
      if (!response.ok) throw new Error(`falta ${name}.py`);
      return response.text();
    }),
  ]);
  python.FS.mkdirTree('/app/cortina');
  MODULES.forEach((name, i) => python.FS.writeFile(`/app/cortina/${name}.py`, sources[i]));
  python.runPython('import sys; sys.path.insert(0, "/app")');
  const module = python.pyimport('cortina.cloud');
  module.use_browser_emoji(paintEmoji);
  return module;
})();
engine.then(() => postMessage({ ready: true }), error => postMessage({ broken: String(error) }));

onmessage = async ({ data }) => {
  try {
    postMessage({ id: data.id, result: JSON.parse((await engine).answer(JSON.stringify(data.request))) });
  } catch (error) {
    console.error(error);
    postMessage({ id: data.id, result: { error: 'No se ha podido preparar el dibujo.' } });
  }
};
