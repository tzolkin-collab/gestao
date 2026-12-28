// O rastreador das mãos, fora da página (um Worker): ler as mãos leva de 20 a 160 ms por
// vez e, rodando na página, travava a janela inteira a cada leitura. Aqui ele recebe um
// quadro do vídeo, devolve os 21 pontos de cada mão (na imagem e em 3D) e avisa quando
// está livre para o próximo. É um Worker clássico: a biblioteca carrega o próprio wasm
// com importScripts, que não existe em Worker de módulo.
var exports = {};
const VENDOR = "/static/vendor/mediapipe";
let tracker = null;

async function start() {
  importScripts(`${VENDOR}/vision_classic.js`);
  const { FilesetResolver, HandLandmarker } = exports;
  const files = await FilesetResolver.forVisionTasks(`${VENDOR}/wasm`);
  const options = (delegate) => ({
    baseOptions: { modelAssetPath: `${VENDOR}/hand_landmarker.task`, delegate },
    runningMode: "VIDEO",
    numHands: 2,
    minHandDetectionConfidence: 0.5,
    minHandPresenceConfidence: 0.4,
    minTrackingConfidence: 0.4,
  });
  // `?placa=CPU` ou `?placa=GPU` na URL do Worker escolhe onde o modelo roda.
  const first = new URLSearchParams(self.location.search).get("placa") === "CPU" ? "CPU" : "GPU";
  const second = first === "GPU" ? "CPU" : "GPU";
  try {
    tracker = await HandLandmarker.createFromOptions(files, options(first));
    return first;
  } catch {
    tracker = await HandLandmarker.createFromOptions(files, options(second));
    return second;
  }
}

const ready = start().then(
  (delegate) => postMessage({ ready: true, delegate }),
  (error) => postMessage({ failed: String(error) }),
);

onmessage = async (event) => {
  const { bitmap, time } = event.data;
  await ready;
  let hands = [];
  let world = [];
  const began = performance.now();
  try {
    if (tracker) {
      const read = tracker.detectForVideo(bitmap, time);
      [hands, world] = [read.landmarks || [], read.worldLandmarks || []];
    }
  } catch (error) {
    postMessage({ error: String(error) });
  }
  bitmap.close();
  postMessage({ time, hands, world, cost: performance.now() - began });
};
