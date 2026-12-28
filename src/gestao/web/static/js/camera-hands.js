// As mãos do modo câmera: dos 21 pontos que o rastreador devolve para cada mão, tira-se o
// gesto, o ponto que ela aponta, o tamanho (a distância da câmera), o giro do pulso e a
// velocidade. Aqui não há câmera nem tela: é só conta, para ser testada com pontos inventados.
//
// Os gestos:
//   apontar  só o indicador esticado: é o cursor. Dobrar o dedo e voltar (um toque no ar)
//            é o CLIQUE, no lugar para onde ele apontava antes de dobrar.
//   pinça    polegar no indicador, os outros dedos abertos: aperta e segura, para arrastar
//            e girar o que está dentro do quadro.
//   punho    todos os dedos fechados: agarra a janela inteira.
//   aberta   não faz nada; só mostra onde a mão está.

// A tela é mais larga que alta e os pontos vêm em frações dela: sem corrigir, a mão
// "mudaria de tamanho" só de girar o pulso.
let aspect = 1;
export const setAspect = (value) => (aspect = value > 0 ? value : 1);

const dist = (a, b) => Math.hypot((a.x - b.x) * aspect, a.y - b.y);

// As ligações entre os 21 pontos, para desenhar o esqueleto da mão.
export const BONES = [
  [0, 1], [1, 2], [2, 3], [3, 4], [0, 5], [5, 6], [6, 7], [7, 8], [5, 9], [9, 10], [10, 11], [11, 12],
  [9, 13], [13, 14], [14, 15], [15, 16], [13, 17], [17, 18], [18, 19], [19, 20], [0, 17],
];

// O que os pontos dizem, sem memória, em tamanhos de mão: `pinch` é a distância
// polegar–indicador; `curl`, o quanto médio, anelar e mínimo estão longe do pulso; `reach`,
// o quanto o indicador está longe do pulso; `ext`, o quanto ele está esticado (ponta até a
// própria base). `roll` é o ângulo do pulso até a base do dedo médio, em radianos.
//
// Com `points.world` (a mão em 3D, em metros, que o rastreador também devolve) os dedos
// são lidos pelo ângulo da junta, e não pelo tamanho na imagem: um dedo apontado para a
// câmera aparece curto na imagem sem estar dobrado, e era isso que confundia os gestos.
// Os números saem na mesma escala das medidas pela imagem, para os limites valerem igual.
const sub = (a, b) => [a.x - b.x, a.y - b.y, a.z - b.z];
const len = (v) => Math.hypot(v[0], v[1], v[2]) || 1e-9;
// 1 = dedo reto, 0 = dobrado em ângulo reto, negativo = fechado sobre a palma.
function straight(world, base, knuckle, tip) {
  const [a, b] = [sub(world[knuckle], world[base]), sub(world[tip], world[knuckle])];
  return (a[0] * b[0] + a[1] * b[1] + a[2] * b[2]) / (len(a) * len(b));
}

export function measure(points) {
  const size = dist(points[0], points[9]) || 1e-6;
  const world = points.world;
  let fingers;
  if (world) {
    const index = straight(world, 5, 6, 8);
    const others = (straight(world, 9, 10, 12) + straight(world, 13, 14, 16) + straight(world, 17, 18, 20)) / 3;
    fingers = {
      pinch: (len(sub(world[4], world[8])) / len(sub(world[0], world[9]))) * 0.85,
      curl: 1 + 0.9 * others,
      reach: 1 + 0.9 * index,
      ext: (index + 1) / 2,
    };
  } else {
    fingers = {
      pinch: dist(points[4], points[8]) / size,
      curl: (dist(points[12], points[0]) + dist(points[16], points[0]) + dist(points[20], points[0])) / 3 / size,
      reach: dist(points[8], points[0]) / size,
      ext: dist(points[8], points[5]) / size,
    };
  }
  return {
    size,
    ...fingers,
    roll: Math.atan2(points[9].y - points[0].y, (points[9].x - points[0].x) * aspect),
    tip: { x: (points[4].x + points[8].x) / 2, y: (points[4].y + points[8].y) / 2 },
    index: { x: points[8].x, y: points[8].y },
    palm: { x: points[9].x, y: points[9].y },
  };
}

// Entra num gesto com folga e só sai com mais folga ainda, para não piscar na fronteira.
// Os limites vêm das mãos do usuário na câmera dele (data/camera-gestos.jsonl, 20/12/2026):
// a mão aberta e relaxada dele mede pinça 0.44–0.68 e os três dedos 1.5–1.75; a pinça de
// verdade, 0.10–0.28; o punho, dedos 0.5–1.3 e indicador até 1.4; apontando, o indicador
// mede 1.8–1.9 e os outros dedos 0.5–1.15.
const PINCH_IN = 0.24;
const PINCH_OUT = 0.42;
const FIST_IN = 1.18;
const FIST_OUT = 1.4;
const POINT_IN = 1.62;
const POINT_OUT = 1.42;
const POINT_GAP_IN = 0.5; // apontar é o indicador bem mais esticado que os outros dedos
const POINT_GAP_OUT = 0.28;
const PINCH_REACH = 1.3; // pinça com os outros dedos fechados: o indicador não está no punho
const STEADY = 2; // leituras seguidas antes de trocar de gesto
const TAP_BEND = 0.84; // o indicador dobrou: ficou abaixo disto do esticado
const TAP_BACK = 0.92; // e voltou
const TAP_MS = 520; // dobrar e voltar dentro disto é clique; mais que isso é fechar a mão

export class Hand {
  constructor() {
    this.mode = "open";
    this.x = this.y = 0.5;
    this.vx = this.vy = 0;
    this.size = 0;
    this.roll = 0;
    this.seen = 0;
    this.aim = { x: 0.5, y: 0.5 };
    this._want = "open";
    this._count = 0;
    this._at = 0;
    this._trail = [];
    this._base = 0; // o indicador esticado, enquanto aponta
    this._bent = 0; // quando ele dobrou (0 = não está dobrado)
    this._rx = this._ry = 0.5;
    this._speed = 0;
    this.m = null; // a última medida, para o registro de calibragem
  }

  // A velocidade do arremesso: a maior do último quarto de segundo. Quem joga uma janela
  // abre a mão já freando, então a velocidade do instante em que solta engana.
  fling(time = this.seen) {
    let best = { vx: 0, vy: 0 };
    for (const s of this._trail) {
      if (time - s.t <= 260 && Math.hypot(s.vx, s.vy) > Math.hypot(best.vx, best.vy)) best = s;
    }
    return { vx: best.vx, vy: best.vy };
  }

  // O toque no ar. Só vale apontando: o dedo dobra (ou avança para a câmera, o que na
  // imagem é o mesmo encurtar) e volta. Enquanto dobra, a mão continua "apontando", para
  // o meio do toque não ser lido como punho.
  _tap(m, time) {
    if (this.mode !== "point") {
      this._base = this._bent = 0;
      return false;
    }
    if (!this._base) this._base = m.ext;
    if (!this._bent) {
      this._base += (m.ext - this._base) * (m.ext > this._base ? 0.5 : 0.04);
      if (m.ext < this._base * TAP_BEND) this._bent = time;
      return false;
    }
    if (m.ext > this._base * TAP_BACK) {
      const quick = time - this._bent <= TAP_MS;
      this._bent = 0;
      return quick;
    }
    // Ficou dobrado: está fechando a mão. O dobrado passa a ser o normal, para não
    // contar como outro toque.
    if (time - this._bent > TAP_MS) [this._bent, this._base] = [0, m.ext];
    return false;
  }

  // `points` em frações da tela (0–1), `time` em ms. Devolve o gesto de agora; quando ele
  // acabou de mudar, `started` e `ended`; e `tap` no instante do clique (em `aim`).
  update(points, time) {
    const m = measure(points);
    const tap = this._tap(m, time);
    const was = this.mode;
    const curled = m.curl < (was === "fist" ? FIST_OUT : FIST_IN);
    // Apontar não exige os outros dedos bem fechados: basta o indicador sobrar acima deles.
    const pointing = m.reach > (was === "point" ? POINT_OUT : POINT_IN) && m.reach - m.curl > (was === "point" ? POINT_GAP_OUT : POINT_GAP_IN);
    const pinching = m.pinch < (was === "pinch" ? PINCH_OUT : PINCH_IN);
    let want;
    if (this._bent) want = "point";
    else if (pointing) want = "point";
    else if (pinching && (!curled || m.reach > PINCH_REACH)) want = "pinch"; // pinça natural, com os outros dedos recolhidos
    else if (curled) want = "fist";
    else want = "open";

    let started = "";
    let ended = "";
    if (want === this.mode) this._count = 0;
    else {
      this._count = want === this._want ? this._count + 1 : 1;
      this._want = want;
      if (this._count >= STEADY) {
        [ended, started] = [this.mode === "open" ? "" : this.mode, want === "open" ? "" : want];
        this.mode = want;
        this._count = 0;
        if (want === "point") [this._base, this._bent] = [m.ext, 0];
      }
    }

    // O punho aponta com a palma; o dedo que aponta, com a própria ponta (parada no lugar
    // enquanto dobra para clicar); o resto, com a ponta da pinça. Suaviza o tremor.
    const first = !this.seen;
    const dt = Math.max(1, time - this._at) / 1000;
    let point = m.tip;
    if (this.mode === "fist") point = m.palm;
    else if (this.mode === "point") {
      const straight = !this._bent && m.ext > this._base * 0.95;
      if (straight || started === "point") this.aim = { ...m.index };
      point = this.aim;
    }
    // Parada, a mão é muito suavizada (o cursor não treme); em movimento, quase nada (não
    // fica para trás). É o filtro "um euro": o corte sobe com a velocidade.
    const [px, py] = [this.x, this.y];
    const raw = first ? 0 : Math.hypot(point.x - this._rx, point.y - this._ry) / dt;
    this._speed = first ? 0 : this._speed + (raw - this._speed) * Math.min(1, dt * 12);
    [this._rx, this._ry] = [point.x, point.y];
    const cutoff = 1 + 20 * Math.max(0, this._speed - 0.3); // abaixo de 0.3 tela/s é tremor
    const ease = first ? 1 : 1 - Math.exp(-2 * Math.PI * cutoff * dt);
    this.x += (point.x - this.x) * ease;
    this.y += (point.y - this.y) * ease;
    this.m = m;
    if (!first && !started) {
      const blend = Math.min(1, dt * 10);
      this.vx += ((this.x - px) / dt - this.vx) * blend;
      this.vy += ((this.y - py) / dt - this.vy) * blend;
    } else this.vx = this.vy = 0;
    // O tamanho e o giro tremem mais que a posição: suaviza mais.
    const slow = first ? 1 : Math.min(1, dt * 9);
    this.size += (m.size - this.size) * slow;
    let turn = m.roll - this.roll;
    turn = Math.atan2(Math.sin(turn), Math.cos(turn));
    this.roll += turn * slow;
    this._at = time;
    this.seen = time;
    this._trail.push({ t: time, vx: this.vx, vy: this.vy });
    while (this._trail.length > 24 || time - this._trail[0].t > 400) this._trail.shift();
    return {
      x: this.x,
      y: this.y,
      mode: this.mode,
      started,
      ended,
      tap,
      aim: { x: this.x, y: this.y },
      vx: this.vx,
      vy: this.vy,
      size: this.size,
      roll: this.roll,
    };
  }
}

// Casa as mãos de um quadro com as do quadro anterior pela proximidade (o rastreador não
// promete a ordem). Mão que some por mais de `gone` ms solta o que segurava.
export class Hands {
  constructor(gone = 700) {
    this.list = [];
    this.gone = gone;
  }

  update(found, time) {
    const free = [...this.list];
    const out = [];
    for (const points of found.slice(0, 2)) {
      const m = measure(points);
      let best = null;
      for (const hand of free) {
        const d = Math.hypot(hand.x - m.palm.x, hand.y - m.palm.y);
        if (d < 0.35 && (!best || d < best.d)) best = { hand, d };
      }
      const hand = best ? best.hand : new Hand();
      if (best) free.splice(free.indexOf(hand), 1);
      out.push({ hand, points, ...hand.update(points, time) });
    }
    const lost = [];
    for (const hand of free) {
      if (time - hand.seen > this.gone) lost.push(hand);
      else out.push({ hand, points: null, x: hand.x, y: hand.y, mode: hand.mode, started: "", ended: "", tap: false, vx: 0, vy: 0, size: hand.size, roll: hand.roll, away: true });
    }
    this.list = out.map((o) => o.hand);
    return { hands: out, lost };
  }
}
