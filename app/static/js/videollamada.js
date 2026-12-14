/* MediQA — videollamada integrada (WebRTC punto a punto).
 *
 * Se activa en cualquier .video-stage con data-sala="<cita_id>".
 * El médico crea la oferta cuando ambos están en la sala; el paciente responde.
 * Sin dependencias externas. */
(function () {
  "use strict";

  var stage = document.querySelector(".video-stage[data-sala]");
  if (!stage) return;

  var citaId = stage.getAttribute("data-sala");
  var rol = stage.getAttribute("data-rol");
  var iceServers = [];
  try { iceServers = JSON.parse(stage.getAttribute("data-ice") || "[]"); } catch (e) {}

  var remoteVideo = stage.querySelector("video.remote-video");
  var localVideo = stage.querySelector("video.self-video");
  var placeholder = stage.querySelector(".remote");
  var estadoTxt = stage.querySelector(".remote .s");
  var btnMic = document.querySelector("[data-vc-mic]");
  var btnCam = document.querySelector("[data-vc-cam]");
  var btnColgar = document.querySelector("[data-vc-colgar]");

  var ws = null, pc = null, local = null, pendientes = [], cerrado = false, reintento = 0;

  function estado(t) { if (estadoTxt) estadoTxt.textContent = t; }
  function toast(t) { if (window.mediqaToast) window.mediqaToast(t); }

  function mostrarRemoto(on) {
    stage.classList.toggle("conectado", !!on);
    if (placeholder) placeholder.style.display = on ? "none" : "";
  }

  // ---------------------------------------------------------------- medios
  function obtenerMedios() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      estado("Este navegador no permite usar cámara/micrófono aquí (se requiere https o localhost).");
      return Promise.resolve(null);
    }
    return navigator.mediaDevices.getUserMedia({ video: { width: 1280, height: 720 }, audio: true })
      .catch(function () { return navigator.mediaDevices.getUserMedia({ audio: true }); })
      .catch(function () {
        estado("No se pudo acceder a la cámara ni al micrófono. Revise los permisos del navegador.");
        return null;
      })
      .then(function (s) {
        local = s;
        if (s && localVideo) { localVideo.srcObject = s; stage.classList.add("con-camara"); }
        window.MediQAStream = s;  // queda disponible para la captura de audio (Fase 6)
        return s;
      });
  }

  // --------------------------------------------------------- conexión P2P
  function nuevaConexion() {
    if (pc) { try { pc.close(); } catch (e) {} }
    pc = new RTCPeerConnection({ iceServers: iceServers });
    pendientes = [];
    if (local) local.getTracks().forEach(function (t) { pc.addTrack(t, local); });
    pc.onicecandidate = function (e) { if (e.candidate) enviar({ tipo: "ice", candidate: e.candidate }); };
    pc.ontrack = function (e) {
      if (remoteVideo && remoteVideo.srcObject !== e.streams[0]) {
        remoteVideo.srcObject = e.streams[0];
        window.MediQARemoteStream = e.streams[0];
      }
      // El video remoto se muestra hasta que la conexión quede establecida (ver abajo).
      if (pc.connectionState === "connected") mostrarRemoto(true);
    };
    pc.oniceconnectionstatechange = function () {
      console.log("[MediQA] ICE:", pc.iceConnectionState);
      if (pc.iceConnectionState === "checking") estado("Estableciendo la conexión de audio y video…");
    };
    pc.onconnectionstatechange = function () {
      var s = pc.connectionState;
      console.log("[MediQA] conexión:", s);
      if (s === "connected") {
        toast("Videollamada conectada"); reintento = 0; mostrarRemoto(true);
        diagnosticoRuta();
      }
      if (s === "failed") {
        var hayTurn = iceServers.some(function (x) { return x.credential; });
        estado(hayTurn
          ? "No se pudo establecer la conexión de audio y video. Reintentando…"
          : "Las redes no permiten conexión directa (falta configurar un servidor TURN). Reintentando…");
        mostrarRemoto(false);
        if (rol === "paciente") enviar({ tipo: "reiniciar" });
      }
      if (s === "disconnected" || s === "closed") mostrarRemoto(false);
    };
    return pc;
  }

  // Registra en la consola si la llamada va directa (host/srflx) o retransmitida (relay).
  function diagnosticoRuta() {
    if (!pc || !pc.getStats) return;
    pc.getStats().then(function (r) {
      var par = null, loc = {};
      r.forEach(function (s) {
        if (s.type === "transport" && s.selectedCandidatePairId) par = r.get(s.selectedCandidatePairId);
        if (s.type === "local-candidate") loc[s.id] = s;
      });
      if (par && loc[par.localCandidateId]) console.log("[MediQA] ruta:", loc[par.localCandidateId].candidateType);
    }).catch(function () {});
  }

  function aplicarPendientes() {
    pendientes.forEach(function (c) { pc.addIceCandidate(c).catch(function () {}); });
    pendientes = [];
  }

  function iniciarOferta() {
    nuevaConexion();
    estado("Conectando con el paciente…");
    pc.createOffer()
      .then(function (o) { return pc.setLocalDescription(o); })
      .then(function () { enviar({ tipo: "offer", sdp: pc.localDescription }); });
  }

  function recibirOferta(sdp) {
    nuevaConexion();
    estado("Conectando con el profesional…");
    pc.setRemoteDescription(sdp)
      .then(function () { aplicarPendientes(); return pc.createAnswer(); })
      .then(function (a) { return pc.setLocalDescription(a); })
      .then(function () { enviar({ tipo: "answer", sdp: pc.localDescription }); });
  }

  // --------------------------------------------------------- señalización
  function enviar(m) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(m)); }

  function conectar() {
    var proto = location.protocol === "https:" ? "wss://" : "ws://";
    ws = new WebSocket(proto + location.host + "/ws/sala/" + citaId);
    ws.onmessage = function (ev) {
      var m = JSON.parse(ev.data);
      if (m.tipo === "estado") {
        if (!m.otro) {
          mostrarRemoto(false);
          estado(rol === "medico" ? "Esperando a que el paciente entre a la sala…"
                                  : "Esperando a que el profesional se conecte…");
        }
      } else if (m.tipo === "iniciar" && rol === "medico") {
        iniciarOferta();
      } else if (m.tipo === "offer") {
        recibirOferta(m.sdp);
      } else if (m.tipo === "answer" && pc) {
        pc.setRemoteDescription(m.sdp).then(aplicarPendientes);
      } else if (m.tipo === "ice") {
        if (pc && pc.remoteDescription) pc.addIceCandidate(m.candidate).catch(function () {});
        else pendientes.push(m.candidate);
      } else if (m.tipo === "salio") {
        mostrarRemoto(false);
        if (pc) { pc.close(); pc = null; }
        estado(rol === "medico" ? "El paciente salió de la sala." : "El profesional salió de la sala.");
      } else if (m.tipo === "reemplazado") {
        cerrado = true;
        estado("La sala se abrió en otra pestaña.");
      }
    };
    ws.onclose = function (ev) {
      if (cerrado) return;
      if (ev.code === 4403) { estado("Esta sala no está disponible (cita finalizada o sin permiso)."); return; }
      reintento = Math.min(reintento + 1, 6);
      estado("Reconectando…");
      setTimeout(conectar, 1000 * reintento);
    };
  }

  // ------------------------------------------------------------ controles
  function alternar(btn, tipo, msgOn, msgOff) {
    if (!btn) return;
    btn.addEventListener("click", function () {
      if (!local) return;
      var pistas = tipo === "audio" ? local.getAudioTracks() : local.getVideoTracks();
      if (!pistas.length) { toast(tipo === "audio" ? "Sin micrófono" : "Sin cámara"); return; }
      var on = !pistas[0].enabled;
      pistas.forEach(function (t) { t.enabled = on; });
      btn.classList.toggle("off", !on);
      toast(on ? msgOn : msgOff);
    });
  }
  alternar(btnMic, "audio", "Micrófono activado", "Micrófono silenciado");
  alternar(btnCam, "video", "Cámara activada", "Cámara desactivada");

  function colgar() {
    cerrado = true;
    if (pc) pc.close();
    if (ws) ws.close();
    if (local) local.getTracks().forEach(function (t) { t.stop(); });
  }
  if (btnColgar) btnColgar.addEventListener("click", colgar);
  window.addEventListener("beforeunload", colgar);
  // El médico cuelga automáticamente al finalizar la consulta.
  document.querySelectorAll("form[action$='/finalizar']").forEach(function (f) {
    f.addEventListener("submit", function () { setTimeout(colgar, 0); });
  });

  // ----------------------------------------------------------------- inicio
  obtenerMedios().then(conectar);
})();
