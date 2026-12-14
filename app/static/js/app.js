/* MediQA — interacciones de cliente.
   Sin dependencias: todo flujo funciona con formularios normales y esto sólo
   añade mejoras progresivas. Los endpoints que devuelven fragmentos HTML están
   pensados para sustituirse por htmx (hx-post / hx-target) sin cambiar el backend. */

(function () {
  "use strict";

  // ---------------------------------------------------------------- toasts
  function toast(texto) {
    var zona = document.getElementById("toasts");
    if (!zona) return;
    var t = document.createElement("div");
    t.className = "toast";
    t.textContent = texto;
    zona.appendChild(t);
    setTimeout(function () {
      t.style.opacity = "0";
      setTimeout(function () { t.remove(); }, 250);
    }, 2600);
  }
  window.mediqaToast = toast;

  // ------------------------------------------------- selección de horarios
  document.addEventListener("click", function (e) {
    var slot = e.target.closest(".slot[data-valor]");
    if (!slot || slot.disabled) return;
    var grupo = slot.closest("[data-slots]");
    if (!grupo) return;
    grupo.querySelectorAll(".slot").forEach(function (s) { s.classList.remove("selected"); });
    slot.classList.add("selected");
    var campo = document.getElementById(grupo.getAttribute("data-slots"));
    if (campo) campo.value = slot.getAttribute("data-valor");
    var boton = document.querySelector("[data-requiere-slot]");
    if (boton) boton.disabled = false;
  });

  // ------------------------------------------------- cronómetro de consulta
  document.querySelectorAll("[data-timer-desde]").forEach(function (el) {
    var desde = parseInt(el.getAttribute("data-timer-desde"), 10);
    function tick() {
      var s = Math.max(0, Math.floor(Date.now() / 1000) - desde);
      var m = Math.floor(s / 60);
      el.textContent = String(m).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
    }
    tick();
    setInterval(tick, 1000);
  });

  // ------------------------------- checklist en vivo (guardado automático)
  document.querySelectorAll("[data-checklist-url]").forEach(function (lista) {
    var url = lista.getAttribute("data-checklist-url");
    lista.addEventListener("change", function (e) {
      var input = e.target;
      if (input.type !== "checkbox") return;
      var fila = input.closest(".item");
      fila.classList.toggle("done", input.checked);
      actualizarContador(lista);
      var datos = new FormData();
      datos.append("item_id", input.value);
      datos.append("marcado", input.checked ? "1" : "0");
      fetch(url, { method: "POST", body: datos }).catch(function () {
        toast("No se pudo guardar la marca; se reintentará al finalizar la consulta.");
      });
    });
    actualizarContador(lista);
  });

  function actualizarContador(lista) {
    var destino = document.querySelector(lista.getAttribute("data-contador") || "#checklist-contador");
    if (!destino) return;
    var todos = lista.querySelectorAll('input[type="checkbox"]');
    var hechos = lista.querySelectorAll('input[type="checkbox"]:checked');
    destino.textContent = hechos.length + " de " + todos.length;
  }

  // -------------------------------------------- guardado de notas clínicas
  document.querySelectorAll("[data-autosave]").forEach(function (form) {
    var estado = document.querySelector(form.getAttribute("data-autosave-estado") || "#estado-guardado");
    var pendiente = null;
    form.addEventListener("input", function () {
      if (estado) estado.textContent = "Cambios sin guardar";
      clearTimeout(pendiente);
      pendiente = setTimeout(function () {
        fetch(form.getAttribute("data-autosave"), { method: "POST", body: new FormData(form) })
          .then(function (r) {
            if (estado) estado.textContent = r.ok ? "Guardado " + hora() : "Error al guardar";
          })
          .catch(function () { if (estado) estado.textContent = "Sin conexión"; });
      }, 900);
    });
  });

  function hora() {
    var d = new Date();
    return String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
  }

  // ------------------------------------------------------ controles de video
  document.querySelectorAll("[data-toggle-control]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      btn.classList.toggle("off");
      var on = btn.getAttribute("data-on"), off = btn.getAttribute("data-off");
      if (on && off) toast(btn.classList.contains("off") ? off : on);
    });
  });

  // ------------------------------------------- confirmación antes de enviar
  document.querySelectorAll("[data-confirmar]").forEach(function (el) {
    el.addEventListener("submit", function (e) {
      if (!window.confirm(el.getAttribute("data-confirmar"))) e.preventDefault();
    });
  });
  document.querySelectorAll("a[data-confirmar-link]").forEach(function (el) {
    el.addEventListener("click", function (e) {
      if (!window.confirm(el.getAttribute("data-confirmar-link"))) e.preventDefault();
    });
  });

  // --------------------------------------- credenciales demo en el login
  document.querySelectorAll(".demo-user").forEach(function (b) {
    b.addEventListener("click", function () {
      var f = b.closest("form") || document.querySelector("form");
      f.querySelector('[name="correo"]').value = b.getAttribute("data-correo");
      f.querySelector('[name="password"]').value = b.getAttribute("data-password");
    });
  });

  // ----------------------------------- filas dinámicas (medicamentos, criterios)
  document.querySelectorAll("[data-repetir]").forEach(function (contenedor) {
    var boton = document.querySelector(contenedor.getAttribute("data-repetir-boton"));
    if (!boton) return;
    var plantilla = contenedor.querySelector("[data-fila]").cloneNode(true);
    boton.addEventListener("click", function (e) {
      e.preventDefault();
      var nueva = plantilla.cloneNode(true);
      nueva.querySelectorAll("input, select, textarea").forEach(function (i) { i.value = ""; });
      contenedor.appendChild(nueva);
    });
    contenedor.addEventListener("click", function (e) {
      var quitar = e.target.closest("[data-quitar-fila]");
      if (!quitar) return;
      e.preventDefault();
      if (contenedor.querySelectorAll("[data-fila]").length > 1) quitar.closest("[data-fila]").remove();
    });
  });

  // ---------------------------------------------------------- buscador local
  document.querySelectorAll("[data-filtra]").forEach(function (input) {
    input.addEventListener("input", function () {
      var q = input.value.toLowerCase().trim();
      document.querySelectorAll(input.getAttribute("data-filtra")).forEach(function (fila) {
        fila.style.display = !q || fila.textContent.toLowerCase().indexOf(q) !== -1 ? "" : "none";
      });
    });
  });
})();
