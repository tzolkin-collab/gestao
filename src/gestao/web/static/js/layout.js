// O dono das medidas da tela: a largura da lateral, do painel e do painel de detalhes,
// a altura do painel encaixado embaixo e se o painel está escondido. É o único lugar que
// lê e grava essas preferências e o único que escreve as variáveis --*-width no <html>.
//
// Script comum (não módulo) de propósito: o base.html o carrega no <head>, antes do CSS
// desenhar, para a primeira pintura já sair com as medidas certas. Os módulos usam o
// mesmo objeto, `window.tzLayout`. Antes eram quatro escritores (o <head>, resize.js,
// ai-work.js e ai-dock.js), cada um com um limite diferente, e o último a rodar vencia.
(function (global) {
  "use strict";

  var CENTER_MIN = 360; // o meio da tela nunca fica com menos que isto (o mesmo de tokens.css)
  var WIDE = 1180; // acima disto o painel fica ao lado; até aqui, é gaveta (o corte do CSS)
  var BARS = {
    sidebar: { min: 200, max: 440, initial: 240 },
    panel: { min: 260, max: 560, initial: 300, work: 600 }, // `work`: a inicial das abas de trabalho
    peek: { min: 380, max: 900, initial: 560 },
  };

  var store = function () {
    return global.localStorage;
  };
  var root = function () {
    return global.document.documentElement;
  };
  var body = function () {
    return global.document.body;
  };
  var mode = function () {
    return global.location.pathname.indexOf("/ia") === 0 ? "ai" : "app";
  };
  var get = function (key) {
    try {
      return store().getItem(key);
    } catch (e) {
      return null; // armazenamento bloqueado: vale o padrão
    }
  };
  var put = function (key, value) {
    try {
      if (value === null) store().removeItem(key);
      else store().setItem(key, value);
    } catch (e) {}
  };

  // O painel da IA mostra uma aba de trabalho (arquivos, terminal…)? Ela tem largura
  // própria, maior que a da aba Ambiente. Depois que a página montou, quem sabe é o
  // <body>; antes disso, o arranjo guardado (o mesmo que ai-dock.js lê).
  function workPane() {
    if (mode() !== "ai") return false;
    var live = body() && body().dataset.pane;
    if (live) return live !== "env";
    try {
      var dock = JSON.parse(get("ai-dock") || "{}");
      var active = dock.active || {};
      var split = (dock.split === "row" || dock.split === "col") && (dock.b || []).length;
      var a = active.a || get("ai-pane") || "env";
      return a !== "env" || Boolean(split && active.b && active.b !== "env");
    } catch (e) {
      return false;
    }
  }

  function key(name) {
    return "ui-" + name + "-width-" + mode() + (name === "panel" && workPane() ? "-work" : "");
  }

  // O que foi guardado, se for um número de verdade; senão null (vale o padrão).
  function number(raw, low, high) {
    var n = Number(raw);
    return raw !== null && raw !== "" && isFinite(n) && n >= low && n <= high ? Math.round(n) : null;
  }

  function sidebarWidth() {
    var el = global.document.querySelector && global.document.querySelector(".sidebar");
    var seen = el ? el.getBoundingClientRect().width : 0;
    return seen || number(get("ui-sidebar-width-" + mode()), 120, 4000) || BARS.sidebar.initial;
  }

  // Até onde cada barra pode ir nesta janela. Na IA o painel vira bancada e pode tomar
  // quase a tela, desde que sobre o meio.
  function limits(name) {
    var bar = BARS[name];
    var max = bar.max;
    if (name === "panel" && mode() === "ai") max = Math.max(bar.min, global.innerWidth - Math.min(sidebarWidth(), BARS.sidebar.max) - CENTER_MIN);
    return { min: bar.min, max: max };
  }

  function clamp(name, width) {
    var lim = limits(name);
    return Math.round(Math.max(lim.min, Math.min(lim.max, width)));
  }

  function initial(name) {
    return name === "panel" && workPane() ? BARS.panel.work : BARS[name].initial;
  }

  /** A largura que vale agora: a guardada (dentro do limite desta janela) ou a inicial. */
  function width(name) {
    var saved = number(get(key(name)), 120, 4000);
    return clamp(name, saved === null ? initial(name) : saved);
  }

  /** Mostra a barra com esta largura (sem guardar): é o que o arrasto chama a cada passo. */
  function set(name, value) {
    var px = clamp(name, value);
    root().style.setProperty("--" + name + "-width", px + "px");
    return px;
  }

  /** Mostra e guarda. */
  function save(name, value) {
    var px = set(name, value);
    put(key(name), String(px));
    return px;
  }

  /** Volta ao padrão (duplo clique na alça). */
  function reset(name) {
    put(key(name), null);
    return set(name, initial(name));
  }

  var height = {
    limit: function (value) {
      return Math.round(Math.max(160, Math.min(Math.max(160, global.innerHeight - 200), value)));
    },
    current: function () {
      var saved = number(get("ui-panel-height-ai"), 80, 4000);
      return height.limit(saved === null ? 320 : saved);
    },
    set: function (value) {
      var px = height.limit(value);
      root().style.setProperty("--panel-height", px + "px");
      return px;
    },
    save: function (value) {
      var px = height.set(value);
      put("ui-panel-height-ai", String(px));
      return px;
    },
    reset: function () {
      put("ui-panel-height-ai", null);
      root().style.removeProperty("--panel-height");
    },
  };

  var hidden = {
    get: function () {
      return mode() === "ai" && Boolean(get("ai-panel-hidden"));
    },
    set: function (on) {
      put("ai-panel-hidden", on ? "1" : null);
      if (body()) body().classList.toggle("panel-hidden", Boolean(on));
    },
  };

  /** Lê tudo o que está guardado e aplica. Roda no <head>, de novo quando o <body>
   * existe, quando a aba do painel muda e quando a janela muda de tamanho. */
  function apply() {
    for (var name in BARS) set(name, width(name));
    if (mode() === "ai" && get("ui-panel-height-ai") !== null) height.set(height.current());
    if (!body()) return;
    body().classList.toggle("panel-hidden", hidden.get());
    // O painel à esquerda já nasce à esquerda (embaixo depende de ai-dock.js mover o painel).
    if (mode() === "ai" && !body().dataset.dock && global.innerWidth > WIDE) {
      try {
        if (JSON.parse(get("ai-dock") || "{}").side === "left") body().dataset.dock = "left";
      } catch (e) {}
    }
  }

  global.tzLayout = { BARS: BARS, CENTER_MIN: CENTER_MIN, WIDE: WIDE, apply: apply, width: width, set: set, save: save, reset: reset, clamp: clamp, limits: limits, height: height, hidden: hidden, workPane: workPane };

  apply();
  if (global.addEventListener) {
    // A janela encolheu ou cresceu: o que estava no limite acompanha.
    var pending = 0;
    global.addEventListener("resize", function () {
      if (pending) return;
      pending = (global.requestAnimationFrame || global.setTimeout)(function () {
        pending = 0;
        apply();
      });
    });
  }
})(typeof window !== "undefined" ? window : globalThis);
