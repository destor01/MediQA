/* Bandeja de Telegram — panel de administración de MediQA */
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };
  var inicial = JSON.parse($("tg-inicial").textContent);

  var S = {
    chats: inicial.chats, archivados: inicial.archivados, bot: inicial.bot,
    vista: "activos", abierto: null, ultimoId: 0, ultimaFecha: null, busqueda: "", enviando: false,
  };

  function el(tag, cls, texto) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (texto != null) n.textContent = texto;   // textContent: nunca HTML crudo
    return n;
  }

  function json(url, opciones) {
    return fetch(url, Object.assign({ credentials: "same-origin" }, opciones || {})).then(function (r) {
      if (r.status === 401 || r.status === 307 || r.redirected) { window.location.href = "/entrar"; throw new Error("sesion"); }
      return r.json().then(function (d) { d._status = r.status; return d; });
    });
  }

  // ------------------------------------------------------------------ estado del bot
  function pintarBot() {
    var b = S.bot, badge = $("tg-bot-badge"), zona = $("tg-alerta");
    zona.textContent = "";
    if (!b.configurado) {
      badge.className = "badge warn"; badge.textContent = "Sin configurar";
      var a = el("div", "alert warn mb16");
      a.appendChild(el("div", null,
        "Falta el token del bot. Define TELEGRAM_BOT_TOKEN en el archivo .env (o como variable de entorno) y reinicia el servidor."));
      zona.appendChild(a);
    } else if (b.error) {
      badge.className = "badge danger"; badge.textContent = "Sin conexión";
      var e = el("div", "alert danger mb16");
      e.appendChild(el("div", null, "Problema con Telegram: " + b.error + ". Se reintenta automáticamente."));
      zona.appendChild(e);
    } else if (b.bot_username) {
      badge.className = "badge ok"; badge.textContent = "@" + b.bot_username + " · conectado";
    } else {
      badge.className = "badge"; badge.textContent = "Conectando…";
    }
    if (b.bot_username) $("tg-vacio-bot").textContent = "@" + b.bot_username;
  }

  // ------------------------------------------------------------------ lista de chats
  function pintarLista() {
    var fuente = S.vista === "activos" ? S.chats : S.archivados;
    var q = S.busqueda.toLowerCase();
    var lista = fuente.filter(function (c) {
      return !q || (c.nombre + " " + (c.username || "") + " " + c.ultimo_texto).toLowerCase().indexOf(q) !== -1;
    });
    var noLeidos = S.chats.reduce(function (n, c) { return n + (c.no_leidos ? 1 : 0); }, 0);
    $("tg-n-act").textContent = S.chats.length ? "(" + S.chats.length + (noLeidos ? " · " + noLeidos + " nuevas" : "") + ")" : "";
    $("tg-n-arch").textContent = S.archivados.length ? "(" + S.archivados.length + ")" : "";

    var cont = $("tg-chats");
    cont.textContent = "";
    if (!lista.length) {
      cont.appendChild(el("div", "tg-lista-vacia",
        fuente.length ? "Sin resultados." : (S.vista === "activos" ? "Aún no hay conversaciones." : "No hay conversaciones archivadas.")));
      return;
    }
    lista.forEach(function (c) {
      var b = el("button", "tg-chat" + (S.abierto === c.id ? " activo" : "") + (c.no_leidos ? " nuevo" : ""));
      b.type = "button";
      b.appendChild(el("div", "avatar cyan", c.iniciales));
      var cuerpo = el("div", "cuerpo");
      var fila = el("div", "fila");
      fila.appendChild(el("div", "nombre", c.nombre));
      fila.appendChild(el("div", "hora", c.ultimo_hora));
      var pie = el("div", "pie");
      pie.appendChild(el("div", "previo", c.ultimo_texto));
      if (c.no_leidos) pie.appendChild(el("span", "tg-punto", String(c.no_leidos)));
      cuerpo.appendChild(fila); cuerpo.appendChild(pie);
      b.appendChild(cuerpo);
      b.addEventListener("click", function () { abrir(c.id); });
      cont.appendChild(b);
    });
  }

  // ------------------------------------------------------------------ hilo
  function cercaDelFinal() {
    var m = $("tg-msgs");
    return m.scrollHeight - m.scrollTop - m.clientHeight < 120;
  }

  function agregarMensaje(m) {
    if (m.id <= S.ultimoId) return;            // ya pintado
    S.ultimoId = m.id;
    var cont = $("tg-msgs");
    if (m.fecha !== S.ultimaFecha) {
      S.ultimaFecha = m.fecha;
      cont.appendChild(el("div", "tg-dia", m.fecha));
    }
    var cls = "tg-msg " + m.direccion + (m.automatico ? " automatico" : "") + (m.error ? " fallido" : "");
    var caja = el("div", cls);
    caja.appendChild(el("div", "burbuja", m.texto));
    var meta = el("div", "meta");
    var quien = m.direccion === "saliente" ? (m.automatico ? "Bot (automático)" : (m.autor || "Equipo")) : null;
    meta.appendChild(document.createTextNode((quien ? quien + " · " : "") + m.hora));
    if (m.error) {
      meta.appendChild(document.createTextNode(" · "));
      meta.appendChild(el("span", "err", "No enviado: " + m.error));
    }
    caja.appendChild(meta);
    cont.appendChild(caja);
  }

  function pintarCabecera(c) {
    $("tg-h-avatar").textContent = c.iniciales;
    $("tg-h-nombre").textContent = c.nombre;
    $("tg-h-sub").textContent = c.username ? "@" + c.username : "Sin nombre de usuario";
    $("tg-archivar").textContent = c.archivado ? "Desarchivar" : "Archivar";
  }

  function abrir(id) {
    S.abierto = id;
    $("tg").classList.add("abierto");
    $("tg-vacio").hidden = true;
    $("tg-hilo").hidden = false;
    $("tg-error").hidden = true;
    history.replaceState(null, "", "#chat=" + id);
    json("/admin/telegram/" + id + "/mensajes.json").then(function (d) {
      if (S.abierto !== id) return;             // el usuario cambió de chat mientras cargaba
      if (d._status !== 200 || !d.chat) { cerrar(); return; }   // chat inexistente (p. ej. enlace viejo)
      $("tg-msgs").textContent = "";
      S.ultimoId = 0; S.ultimaFecha = null;
      pintarCabecera(d.chat);
      d.mensajes.forEach(agregarMensaje);
      $("tg-msgs").scrollTop = $("tg-msgs").scrollHeight;
      $("tg-texto").focus();
      var c = S.chats.concat(S.archivados).filter(function (x) { return x.id === id; })[0];
      if (c) c.no_leidos = 0;
      pintarLista();
    });
  }

  function cerrar() {
    S.abierto = null;
    $("tg").classList.remove("abierto");
    $("tg-hilo").hidden = true;
    $("tg-vacio").hidden = false;
    history.replaceState(null, "", location.pathname);
    pintarLista();
  }

  // ------------------------------------------------------------------ sondeo
  function sondear() {
    if (document.hidden) return;
    var url = "/admin/telegram/estado.json" + (S.abierto ? "?chat=" + S.abierto + "&despues=" + S.ultimoId : "");
    json(url).then(function (d) {
      S.chats = d.chats; S.archivados = d.archivados; S.bot = d.bot;
      pintarBot(); pintarLista();
      if (S.abierto && d.mensajes && d.mensajes.length) {
        var abajo = cercaDelFinal();
        d.mensajes.forEach(agregarMensaje);
        if (abajo) $("tg-msgs").scrollTop = $("tg-msgs").scrollHeight;
      }
    }).catch(function () { /* se reintenta en el siguiente ciclo */ });
  }

  // ------------------------------------------------------------------ acciones
  function enviar(ev) {
    ev.preventDefault();
    if (S.enviando || !S.abierto) return;
    var texto = $("tg-texto").value.trim();
    if (!texto) return;
    S.enviando = true; $("tg-enviar").disabled = true; $("tg-error").hidden = true;
    var fd = new FormData(); fd.append("texto", texto);
    json("/admin/telegram/" + S.abierto + "/enviar", { method: "POST", body: fd }).then(function (d) {
      if (d.mensaje) {
        agregarMensaje(d.mensaje);
        $("tg-msgs").scrollTop = $("tg-msgs").scrollHeight;
      }
      if (d.ok) {
        $("tg-texto").value = "";
      } else {
        $("tg-error").textContent = d.error || "No se pudo enviar el mensaje.";
        $("tg-error").hidden = false;
      }
      sondear();
    }).catch(function () {
      $("tg-error").textContent = "No se pudo contactar con el servidor."; $("tg-error").hidden = false;
    }).then(function () {
      S.enviando = false; $("tg-enviar").disabled = false; $("tg-texto").focus();
    });
  }

  function archivar() {
    if (!S.abierto) return;
    json("/admin/telegram/" + S.abierto + "/archivar", { method: "POST" }).then(function () {
      cerrar(); sondear();
    });
  }

  // ------------------------------------------------------------------ arranque
  document.querySelectorAll(".tg-tabs button").forEach(function (b) {
    b.addEventListener("click", function () {
      S.vista = b.getAttribute("data-vista");
      document.querySelectorAll(".tg-tabs button").forEach(function (x) { x.classList.toggle("on", x === b); });
      pintarLista();
    });
  });
  $("tg-buscar").addEventListener("input", function (e) { S.busqueda = e.target.value; pintarLista(); });
  $("tg-form").addEventListener("submit", enviar);
  $("tg-texto").addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); enviar(e); }
  });
  $("tg-archivar").addEventListener("click", archivar);
  $("tg-volver").addEventListener("click", cerrar);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) sondear(); });

  pintarBot(); pintarLista();
  var m = /#chat=(\d+)/.exec(location.hash);
  if (m) abrir(parseInt(m[1], 10));
  setInterval(sondear, 4000);
})();
