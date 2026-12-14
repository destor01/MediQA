"""Control estadístico del proceso (SPC) para el ICP de las consultas.

Gráfica de control de valores individuales y rango móvil (I-MR), la adecuada
cuando cada observación es una sola medición (aquí: el ICP de una consulta) y no
hay subgrupos naturales.

    Gráfica I   LC = media del ICP
                LCS / LCI = LC ± 2.66 · MR̄          (2.66 = 3 / d2, d2 = 1.128)
    Gráfica MR  LC = MR̄  (promedio de |ICPᵢ − ICPᵢ₋₁|)
                LCS = 3.267 · MR̄                     (D4 para n = 2)

Los límites se fijan con las primeras PERIODO_BASE consultas (período base) y se
extienden al resto, que se vigila contra ellos. Así una racha o una tendencia
posterior no arrastra la línea central y sí se detecta.

Reglas de señal (Western Electric / Nelson), con σ = MR̄ / 1.128:

    R1  Un punto fuera de los límites de control (±3σ).
    R2  8 puntos consecutivos del mismo lado de la línea central.
    R3  6 puntos consecutivos subiendo o bajando (tendencia).
    R4  2 de 3 puntos consecutivos más allá de 2σ, del mismo lado.
    MR  Un rango móvil por encima de su límite superior (salto brusco).

El ICP está acotado entre 0 y 100: los límites se recortan a ese intervalo solo
para dibujar; las reglas usan el valor calculado.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from html import escape

E2 = 2.66
D2 = 1.128
D4 = 3.267
MIN_PUNTOS_FIABLES = 20
PERIODO_BASE = 20  # consultas con las que se fijan los límites

REGLAS = {
    "R1": "Fuera de los límites de control",
    "R2": "8 consecutivos del mismo lado de la línea central",
    "R3": "6 consecutivos en tendencia",
    "R4": "2 de 3 más allá de 2σ",
    "MR": "Salto brusco entre consultas consecutivas",
}


@dataclass
class Punto:
    n: int
    analisis_id: int
    consulta_id: int
    fecha: datetime
    medico: str
    tipo: str
    icp: float
    mr: float | None = None
    reglas: list[str] = field(default_factory=list)

    @property
    def fuera_de_control(self) -> bool:
        return bool(self.reglas)


@dataclass
class Serie:
    puntos: list[Punto]
    lc: float = 0.0
    mr_bar: float = 0.0
    lcs: float = 0.0
    lci: float = 0.0
    lcs_mr: float = 0.0

    @property
    def sigma(self) -> float:
        return self.mr_bar / D2 if self.mr_bar else 0.0

    @property
    def preliminar(self) -> bool:
        return len(self.puntos) < MIN_PUNTOS_FIABLES

    @property
    def n_base(self) -> int:
        return min(len(self.puntos), PERIODO_BASE)


def _marcar(p: Punto, regla: str) -> None:
    if regla not in p.reglas:
        p.reglas.append(regla)


def _limites(f: Serie) -> None:
    base = f.puntos[:PERIODO_BASE]
    vals = [p.icp for p in base]
    f.lc = sum(vals) / len(vals)
    mrs = [p.mr for p in base if p.mr is not None]
    f.mr_bar = sum(mrs) / len(mrs) if mrs else 0.0
    f.lcs = f.lc + E2 * f.mr_bar
    f.lci = f.lc - E2 * f.mr_bar
    f.lcs_mr = D4 * f.mr_bar


def _reglas(f: Serie) -> None:
    pts, s = f.puntos, f.sigma
    if s == 0:
        return
    for p in pts:  # R1 y MR
        if p.icp > f.lcs + 1e-9 or p.icp < f.lci - 1e-9:
            _marcar(p, "R1")
        if p.mr is not None and p.mr > f.lcs_mr + 1e-9:
            _marcar(p, "MR")

    lado = [(1 if p.icp > f.lc else -1 if p.icp < f.lc else 0) for p in pts]
    racha = 0
    for i, l in enumerate(lado):  # R2
        racha = racha + 1 if l != 0 and i > 0 and l == lado[i - 1] else (1 if l != 0 else 0)
        if racha >= 8:
            for j in range(i - racha + 1, i + 1):
                _marcar(pts[j], "R2")

    sube = baja = 1
    for i in range(1, len(pts)):  # R3: 6 puntos = 5 cambios en la misma dirección
        d = pts[i].icp - pts[i - 1].icp
        sube = sube + 1 if d > 0 else 1
        baja = baja + 1 if d < 0 else 1
        for cuenta in (sube, baja):
            if cuenta >= 6:
                for j in range(i - cuenta + 1, i + 1):
                    _marcar(pts[j], "R3")

    for i in range(2, len(pts)):  # R4
        ventana = pts[i - 2:i + 1]
        for signo in (1, -1):
            lejos = [p for p in ventana if signo * (p.icp - f.lc) > 2 * s]
            if len(lejos) >= 2:
                for p in lejos:
                    _marcar(p, "R4")


def calcular(filas: list[dict]) -> Serie:
    """`filas` ordenadas por fecha: dict(analisis_id, consulta_id, fecha, medico, tipo, icp)."""
    puntos = [Punto(n=i + 1, **f) for i, f in enumerate(filas)]
    for i, p in enumerate(puntos):
        p.mr = abs(p.icp - puntos[i - 1].icp) if i > 0 else None
    serie = Serie(puntos=puntos)
    if len(puntos) >= 2:
        _limites(serie)
        _reglas(serie)
    elif puntos:
        serie.lc = puntos[0].icp
    return serie


# --------------------------------------------------------------------------
# Dibujo (SVG en el servidor: sin librerías externas, funciona sin Internet)
# --------------------------------------------------------------------------

ANCHO, ML, MR_, MT, MB = 1000, 52, 128, 18, 44


def _svg(series: list[Serie], valor, lcs, lc, lci, titulo_y: str, alto: int,
         y_min: float, y_max: float) -> str:
    puntos = [p for f in series for p in f.puntos]
    if not puntos:
        return ""
    total = len(puntos)
    ancho_util = ANCHO - ML - MR_
    alto_util = alto - MT - MB

    def x(n: int) -> float:
        return ML + (ancho_util * (n - 1) / (total - 1) if total > 1 else ancho_util / 2)

    def y(v: float) -> float:
        v = max(y_min, min(y_max, v))
        return MT + alto_util * (1 - (v - y_min) / (y_max - y_min))

    o = [f'<svg viewBox="0 0 {ANCHO} {alto}" class="spc-svg" role="img" '
         f'aria-label="{escape(titulo_y)}">']
    paso = 10 if y_max - y_min > 40 else 5
    v = (int(y_min) // paso) * paso
    while v <= y_max:
        if v >= y_min:
            o.append(f'<line x1="{ML}" x2="{ANCHO - MR_}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="spc-grid"/>'
                     f'<text x="{ML - 8}" y="{y(v) + 4:.1f}" class="spc-tick" text-anchor="end">{v:g}</text>')
        v += paso
    o.append(f'<text x="14" y="{MT + alto_util / 2:.0f}" class="spc-axis" '
             f'transform="rotate(-90 14 {MT + alto_util / 2:.0f})" text-anchor="middle">{escape(titulo_y)}</text>')

    for f in series:
        if len(f.puntos) < 2:
            continue
        x0, x1 = x(f.puntos[0].n), x(f.puntos[-1].n)
        etiquetas = [(lcs(f), "LCS", "spc-lim"), (lc(f), "LC", "spc-lc")]
        if lci(f) is not None:
            etiquetas.append((lci(f), "LCI", "spc-lim"))
        for val, nombre, cls in etiquetas:
            yy = y(val)
            o.append(f'<line x1="{x0:.1f}" x2="{x1:.1f}" y1="{yy:.1f}" y2="{yy:.1f}" class="{cls}"/>')
            if f is series[-1]:
                o.append(f'<text x="{ANCHO - MR_ + 8}" y="{yy + 4:.1f}" class="spc-limtxt">'
                         f'{nombre} = {val:.1f}</text>')

    for f in series:
        serie = [(p, valor(p)) for p in f.puntos if valor(p) is not None]
        if len(serie) > 1:
            d = " ".join(f"{x(p.n):.1f},{y(v):.1f}" for p, v in serie)
            o.append(f'<polyline points="{d}" class="spc-line"/>')
        for p, v in serie:
            alerta = bool(p.reglas) if titulo_y.startswith("ICP") else ("MR" in p.reglas)
            info = (f"#{p.n} · {p.fecha:%d/%m/%Y} · {p.medico} · {p.tipo} · "
                    f"{titulo_y.split(' ')[0]} {v:.1f}"
                    + (f" · {', '.join(p.reglas)}" if p.reglas else ""))
            o.append(f'<circle cx="{x(p.n):.1f}" cy="{y(v):.1f}" r="{5 if alerta else 3.6}" '
                     f'class="{"spc-pt-alerta" if alerta else "spc-pt"}"><title>{escape(info)}</title></circle>')

    salto = max(1, total // 20)
    for p in puntos:
        if (p.n - 1) % salto == 0 or (p.n == total and (p.n - 1) % salto > salto // 2):
            o.append(f'<text x="{x(p.n):.1f}" y="{alto - 24}" class="spc-tick" text-anchor="middle">{p.n}</text>')
    o.append(f'<text x="{ML + ancho_util / 2:.0f}" y="{alto - 4}" class="spc-axis" '
             f'text-anchor="middle">Consulta (orden cronológico)</text>')
    o.append("</svg>")
    return "".join(o)


def svg_individuales(serie: Serie) -> str:
    series = [serie]
    vals = [p.icp for f in series for p in f.puntos] + [f.lci for f in series] + [f.lcs for f in series]
    y_min = max(0.0, (min(vals) // 10) * 10 - 5)
    y_max = min(105.0, max(vals) + 5)
    return _svg(series, lambda p: p.icp, lambda f: min(f.lcs, 100.0), lambda f: f.lc,
                lambda f: max(f.lci, 0.0), "ICP (%)", 330, y_min, y_max)


def svg_rangos(serie: Serie) -> str:
    series = [serie]
    vals = [p.mr for f in series for p in f.puntos if p.mr is not None] + [f.lcs_mr for f in series]
    if not vals:
        return ""
    return _svg(series, lambda p: p.mr, lambda f: f.lcs_mr, lambda f: f.mr_bar,
                lambda f: None, "MR (puntos de ICP)", 220, 0.0, max(vals) * 1.1 + 1)
