/* MediQA — transcripción de la teleconsulta con AssemblyAI.
 *
 * Solo corre en la pantalla del médico y solo si el paciente autorizó la grabación
 * y la transcripción (atributo data-grabar en .video-stage). Trabaja con DOS pistas
 * de audio por separado, así cada frase ya sabe quién la dijo:
 *   - "medico":   el micrófono del médico (window.MediQAStream)
 *   - "paciente": el audio que llega del paciente por WebRTC (window.MediQARemoteStream)
 *
 * 1. EN VIVO (principal): cada pista se envía a AssemblyAI Universal-Streaming por
 *    WebSocket (PCM 16 kHz). Las frases aparecen en el panel «Transcripción en vivo»
 *    mientras se habla y cada frase terminada se guarda en el servidor.
 * 2. RESPALDO: además se graba el audio. Si la transcripción en vivo no produjo
 *    nada (sin internet, clave inválida…), al finalizar se sube el audio y el
 *    servidor lo transcribe por lotes. */
(function () {
  "use strict";

  var stage = document.querySelector(".video-stage[data-grabar]");
  var form = document.getElementById("form-finalizar");
  if (!stage || !form) return;

  var urlAudio = stage.getAttribute("data-grabar");
  var panel = document.getElementById("tr-vivo");
  var estadoPanel = document.querySelector("[data-tr-estado]");
  var etiqueta = document.querySelector("[data-grabacion-estado]");
  var NOMBRE = { medico: "Médico", paciente: "Paciente" };

  function aviso(t) { if (etiqueta) etiqueta.textContent = t; }
  function estado(t, clase) {
    if (!estadoPanel) return;
    estadoPanel.textContent = t;
    estadoPanel.className = "badge " + (clase || "");
  }

  // ======================================================================
  // 1 · Transcripción en vivo
  // ======================================================================
  var sesiones = [];        // StreamingSession activas
  var finales = 0;          // frases terminadas recibidas
  var guardados = [];       // promesas de POST de frases
  var envivoDesactivado = !panel;

  // El procesador de audio corre en un AudioWorklet (hilo de audio); se carga desde un Blob.
  var WORKLET = "registerProcessor('mediqa-pcm', class extends AudioWorkletProcessor {" +
    "process(inputs){var c=inputs[0]&&inputs[0][0];if(c)this.port.postMessage(c.slice(0));return true;}});";
  var workletUrl = URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" }));

  function pedirToken() {
    return fetch(panel.getAttribute("data-token"), { credentials: "same-origin" })
      .then(function (r) { return r.json(); });
  }

  function lineaDe(rol, sesion, orden) {
    var id = "tr-" + rol + "-" + sesion + "-" + orden;
    var el = document.getElementById(id);
    if (!el) {
      el = document.createElement("div");
      el.id = id;
      el.className = "tr-linea " + rol;
      el.innerHTML = '<b></b><span></span>';
      el.querySelector("b").textContent = NOMBRE[rol] + ": ";
      var vacio = panel.querySelector(".tr-vacio");
      if (vacio) vacio.remove();
      panel.appendChild(el);
    }
    return el;
  }

  function mostrar(rol, sesion, orden, texto, final) {
    var el = lineaDe(rol, sesion, orden);
    el.querySelector("span").textContent = texto;
    el.classList.toggle("parcial", !final);
    panel.scrollTop = panel.scrollHeight;
  }

  function guardar(rol, sesion, orden, t, texto) {
    finales++;
    guardados.push(fetch(panel.getAttribute("data-turno"), {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rol: rol, sesion: sesion, orden: orden, t: t, texto: texto })
    }).catch(function () {}));
  }

  function StreamingSession(rol, stream) {
    var self = this;
    self.rol = rol; self.stream = stream; self.cerrando = false;
    self.id = Math.random().toString(36).slice(2, 8);

    pedirToken().then(function (d) {
      if (!d.ok) throw new Error(d.error || "sin token");
      if (self.cerrando) return;
      self.inicio = Date.now();
      self.ws = new WebSocket(d.url + "&token=" + encodeURIComponent(d.token));
      self.ws.binaryType = "arraybuffer";
      self.ws.onopen = function () { self.audio(); actualizarEstado(); };
      self.ws.onmessage = function (e) { self.mensaje(JSON.parse(e.data)); };
      self.ws.onclose = function () {
        self.apagarAudio();
        if (self.alCerrar) self.alCerrar();
        if (!self.cerrando) {  // se cayó: reintentar con un token nuevo
          estado("Reconectando…", "warn");
          setTimeout(function () { reemplazar(self, new StreamingSession(rol, stream)); }, 2000);
        }
      };
    }).catch(function (err) {
      envivoDesactivado = true;
      estado("No disponible", "danger");
      if (panel) {
        var v = panel.querySelector(".tr-vacio");
        if (v) v.textContent = "La transcripción en vivo no está disponible: " + err.message +
          " Se transcribirá el audio grabado al finalizar.";
      }
    });
  }

  StreamingSession.prototype.audio = function () {
    var self = this;
    var pistas = self.stream.getAudioTracks();
    if (!pistas.length) return;
    // AudioContext a 16 kHz: el navegador remuestrea el micrófono (48 kHz) automáticamente.
    self.ctx = new AudioContext({ sampleRate: 16000 });
    self.ctx.audioWorklet.addModule(workletUrl).then(function () {
      var fuente = self.ctx.createMediaStreamSource(new MediaStream(pistas));
      var nodo = new AudioWorkletNode(self.ctx, "mediqa-pcm");
      var buffer = new Int16Array(1600), n = 0;  // 1600 muestras = 100 ms por envío
      nodo.port.onmessage = function (e) {
        var datos = e.data;
        for (var i = 0; i < datos.length; i++) {
          var s = Math.max(-1, Math.min(1, datos[i]));
          buffer[n++] = s < 0 ? s * 0x8000 : s * 0x7fff;
          if (n === buffer.length) {
            if (self.ws && self.ws.readyState === 1) self.ws.send(buffer.buffer.slice(0));
            n = 0;
          }
        }
      };
      fuente.connect(nodo);
      // Silencio hacia la salida: el nodo debe estar conectado para procesar, sin oírse.
      var mudo = self.ctx.createGain(); mudo.gain.value = 0;
      nodo.connect(mudo); mudo.connect(self.ctx.destination);
    });
  };

  StreamingSession.prototype.mensaje = function (m) {
    if (m.type === "Turn") {
      var texto = (m.transcript || "").trim();
      if (!texto) return;
      var t = this.inicio + (m.words && m.words.length ? m.words[0].start : 0);
      mostrar(this.rol, this.id, m.turn_order, texto, m.end_of_turn);
      if (m.end_of_turn) guardar(this.rol, this.id, m.turn_order, t, texto);
    }
  };

  StreamingSession.prototype.apagarAudio = function () {
    if (this.ctx && this.ctx.state !== "closed") this.ctx.close();
  };

  StreamingSession.prototype.terminar = function () {
    var self = this;
    self.cerrando = true;
    return new Promise(function (ok) {
      if (!self.ws || self.ws.readyState > 1) { self.apagarAudio(); return ok(); }
      self.alCerrar = ok;
      try { self.ws.send(JSON.stringify({ type: "Terminate" })); } catch (e) { ok(); }
      setTimeout(function () { try { self.ws.close(); } catch (e) {} ok(); }, 5000);
    });
  };

  function reemplazar(vieja, nueva) {
    var i = sesiones.indexOf(vieja);
    if (i >= 0) sesiones[i] = nueva; else sesiones.push(nueva);
  }

  function actualizarEstado() {
    var abiertas = sesiones.filter(function (s) { return s.ws && s.ws.readyState === 1; })
      .map(function (s) { return NOMBRE[s.rol].toLowerCase(); });
    if (abiertas.length) estado("Escuchando · " + abiertas.join(" y "), "ok");
  }

  function vivo(rol, stream) {
    if (envivoDesactivado || !stream || !stream.getAudioTracks().length) return;
    var actual = sesiones.filter(function (s) { return s.rol === rol && !s.cerrando; })[0];
    if (actual && actual.stream === stream) return;
    if (actual) actual.terminar();  // p. ej. el paciente se reconectó
    estado("Conectando…", "");
    sesiones.push(new StreamingSession(rol, stream));
  }

  // Al recargar la página a media consulta se recupera lo ya transcrito.
  if (panel && panel.getAttribute("data-vivo")) {
    fetch(panel.getAttribute("data-vivo"), { credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        (d.texto || "").split("\n").forEach(function (l, i) {
          var m = l.match(/^(MÉDICO|PACIENTE):\s*(.*)$/);
          if (m) mostrar(m[1] === "MÉDICO" ? "medico" : "paciente", "previo", i, m[2], true);
        });
      }).catch(function () {});
  }

  // ======================================================================
  // 2 · Grabación de respaldo
  // ======================================================================
  var t0 = null, pistas = [];
  var tipo = window.MediaRecorder ? (["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus"]
    .filter(function (t) { return MediaRecorder.isTypeSupported(t); })[0] || "") : "";

  function grabar(rol, stream) {
    if (!window.MediaRecorder) return;
    var audio = stream && stream.getAudioTracks ? stream.getAudioTracks() : [];
    if (!audio.length) return;
    var activa = pistas.filter(function (p) { return p.rol === rol && p.recorder.state === "recording"; })[0];
    if (activa && activa.stream === stream) return;
    if (activa) activa.recorder.stop();
    if (t0 === null) t0 = Date.now();
    var p = { rol: rol, offset_ms: Date.now() - t0, partes: [], stream: stream };
    p.recorder = new MediaRecorder(new MediaStream(audio), tipo ? { mimeType: tipo } : undefined);
    p.recorder.ondataavailable = function (e) { if (e.data && e.data.size) p.partes.push(e.data); };
    p.recorder.start(1000);
    pistas.push(p);
    aviso("Grabando y transcribiendo · " + (pistas.some(function (x) { return x.rol === "paciente"; })
      ? "médico y paciente" : "médico (esperando al paciente)"));
  }

  // La videollamada publica los streams en window; se revisa cada segundo.
  setInterval(function () {
    if (window.MediQAStream) { grabar("medico", window.MediQAStream); vivo("medico", window.MediQAStream); }
    if (window.MediQARemoteStream && stage.classList.contains("conectado")) {
      grabar("paciente", window.MediQARemoteStream);
      vivo("paciente", window.MediQARemoteStream);
    }
  }, 1000);

  function detenerGrabacion() {
    return Promise.all(pistas.map(function (p) {
      return new Promise(function (ok) {
        if (p.recorder.state === "inactive") return ok();
        p.recorder.addEventListener("stop", function () { ok(); }, { once: true });
        p.recorder.stop();
      });
    }));
  }

  function subirAudio() {
    var datos = new FormData(), meta = [];
    pistas.forEach(function (p) {
      if (!p.partes.length) return;
      datos.append("pista" + meta.length, new Blob(p.partes, { type: tipo || "audio/webm" }), p.rol + ".webm");
      meta.push({ rol: p.rol, offset_ms: p.offset_ms });
    });
    if (!meta.length) return Promise.resolve();
    datos.append("meta", JSON.stringify(meta));
    return fetch(urlAudio, { method: "POST", body: datos, credentials: "same-origin" });
  }

  // ======================================================================
  // Finalizar: cerrar la transcripción en vivo, y subir audio solo si hace falta
  // ======================================================================
  var enviando = false;
  form.addEventListener("submit", function (e) {
    if (e.defaultPrevented || enviando) return;
    if (!pistas.length && !sesiones.length) return;
    e.preventDefault();
    enviando = true;
    var boton = form.querySelector("button");
    if (boton) { boton.disabled = true; boton.textContent = "Cerrando la transcripción…"; }
    aviso("Cerrando la transcripción…");
    Promise.all(sesiones.map(function (s) { return s.terminar(); }))
      .then(function () { return Promise.all(guardados); })
      .then(detenerGrabacion)
      .then(function () {
        if (finales > 0) return;  // ya hay transcripción en vivo: no hace falta subir el audio
        if (boton) boton.textContent = "Subiendo audio…";
        return subirAudio();
      })
      .catch(function (err) { console.warn("[MediQA] transcripción:", err); })
      .then(function () { form.submit(); });
  });
})();
