"""Explorador de bloques del nodo: páginas HTML de sólo lectura.

Qué responde: ¿cómo ver (y proyectar) qué hay en la cadena de este nodo?

  /            estado de las concesiones, pares con su altura, alertas y bloques
  /bloques     todos los bloques
  /bloque/N    un bloque: sus comprobaciones y cada transacción con sus firmas
  /estado.json lo mismo que «/» en JSON

Cada vez que se carga una página, las firmas, el hash, la raíz de Merkle y la
prueba de trabajo se VUELVEN A VERIFICAR: lo que se ve en verde se acaba de
comprobar, no es un dato guardado.

Sólo biblioteca estándar; el HTML se arma en Python y la página se recarga
sola. No acepta ninguna orden (para eso están la consola y el panel).
Abre http://127.0.0.1:PUERTO en la misma computadora del nodo.
"""

import html
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import bloques, cripto
from .config import nombre_de

SEGUNDOS_RECARGA = 3
BLOQUES_EN_PORTADA = 12

COLORES = {"EN_REGLA_CERRADA": "#5fe08a", "EXTRAYENDO": "#39c6ff", "CUOTA_AGOTADA": "#ffb547",
           "ALERTA_INTEGRIDAD": "#ff5d6c", "SUSPENDIDA": "#9b8cff"}

ESTILO = """body{font-family:system-ui,sans-serif;margin:22px;background:#07090d;color:#e7ebf2}
h1{font-size:20px;margin:0 0 12px} h2{font-size:14px;margin:18px 0 6px}
a{color:#39c6ff;text-decoration:none} a:hover{text-decoration:underline}
.caja{background:#0d1117;border:1px solid #1c2330;border-radius:14px;padding:13px 15px;margin-bottom:10px;overflow-x:auto}
.estado{display:inline-block;color:#06080b;padding:3px 11px;border-radius:12px;font-weight:700}
.barra{background:#161c27;border-radius:6px;height:14px;overflow:hidden;margin:6px 0}
.barra div{height:14px;background:#39c6ff}
table{border-collapse:collapse;width:100%;font-size:13px}
td,th{border-bottom:1px solid #1c2330;padding:5px 8px;text-align:left;vertical-align:top}
th{color:#7d8798;font-weight:500}
code{font-size:12px;word-break:break-all;color:#c9d3e2}
.ok{color:#5fe08a;font-weight:600} .mal,.ALERTA,.INFRACCION{color:#ff5d6c;font-weight:600}
.AVISO{color:#ffb547} .nota{color:#7d8798;font-size:12px}
.fila{display:flex;gap:10px;flex-wrap:wrap} .fila>.caja{flex:1;min-width:300px}"""


def _e(valor):
    """Todo texto que venga de la cadena se escapa antes de ponerlo en el HTML."""
    return html.escape(str(valor))


def _hora(t):
    return time.strftime("%H:%M:%S", time.localtime(t))


def _marca(bien):
    return "<span class='ok'>✔ válida</span>" if bien else "<span class='mal'>✘ INVÁLIDA</span>"


def _pagina(titulo, cuerpo, recargar=True):
    refresco = f"<meta http-equiv='refresh' content='{SEGUNDOS_RECARGA}'>" if recargar else ""
    return (f"<!doctype html><html lang='es'><head><meta charset='utf-8'>{refresco}"
            f"<title>{_e(titulo)}</title><style>{ESTILO}</style></head><body>"
            f"{cuerpo}</body></html>")


def _tabla_bloques(lista, contexto):
    """Filas de bloques: altura, hash, hash previo, nonce, transacciones."""
    p = ["<table><tr><th>Altura</th><th>Hash</th><th>Hash previo</th><th>Nonce</th>"
         "<th>Tx</th><th>Minero</th><th>Hora</th></tr>"]
    for b in lista:
        p.append(f"<tr><td><a href='/bloque/{b['idx']}'><b>{b['idx']}</b></a></td>"
                 f"<td><code>{_e(b['hash'][:20])}…</code></td>"
                 f"<td><code>{_e(b['hash_anterior'][:20])}…</code></td>"
                 f"<td>{_e(b['nonce'])}</td><td>{len(b['txs'])}</td>"
                 f"<td>{_e(nombre_de(contexto, b['minero']))}</td><td>{_hora(b['t'])}</td></tr>")
    p.append("</table>")
    return "".join(p)


def pagina_inicio(resumen, ultimos, contexto):
    """Portada: concesiones, pares, alertas y últimos bloques."""
    p = [f"<h1>Explorador · nodo {_e(resumen['nodo'])}</h1>",
         f"<div class='caja'>Altura <b>{_e(resumen['altura'])}</b> · último hash "
         f"<code>{_e(resumen['punta'])}</code><br>"
         f"<span class='nota'>en espera: {_e(resumen['en_espera'])} · propuestas sin cofirmar: "
         f"{len(resumen['propuestas'])} · minado automático: "
         f"{'sí' if resumen['minado_automatico'] else 'no'}"
         f"{' · <b class=mal>NODO AISLADO</b>' if resumen['aislado'] else ''}</span></div>",
         "<div class='fila'><div class='caja'><h2>Concesiones</h2>"]
    if not resumen["concesiones"]:
        p.append("Todavía no hay concesiones con cuota asignada.")
    for ident, c in resumen["concesiones"].items():
        porcentaje = 100 * c["saldo_m3"] / c["cuota_m3"] if c["cuota_m3"] else 0
        p.append(f"<p><b>{_e(ident)}</b> "
                 f"<span class='estado' style='background:{COLORES.get(c['estado'], '#555')}'>"
                 f"{_e(c['estado'])}</span><br>"
                 f"Saldo <b>{c['saldo_m3']:.1f}</b> de {c['cuota_m3']:.0f} m³ ({_e(c['periodo'])})"
                 f"<div class='barra'><div style='width:{porcentaje:.1f}%'></div></div>"
                 f"Válvula <b>{_e(c['valvula'])} %</b> · Infracciones <b>{_e(c['infracciones'])}</b>")
        for alerta in c["alertas"]:
            p.append(f"<br><span class='ALERTA'>ALERTA: {_e(alerta)}</span>")
        p.append("</p>")
    p.append("</div><div class='caja'><h2>Pares conectados</h2><table>"
             "<tr><th>Nodo</th><th>Altura</th><th>Último hash</th><th>¿Igual a la mía?</th></tr>")
    for par in resumen["pares_detalle"]:
        altura = "?" if par["altura"] is None else par["altura"]
        igual = ("<span class='ok'>✔ misma cadena</span>" if par["misma_punta"]
                 else "<span class='AVISO'>distinta (sincronizando o bifurcación)</span>")
        p.append(f"<tr><td><b>{_e(par['nombre'])}</b></td><td>{_e(altura)}</td>"
                 f"<td><code>{_e(par['punta'][:20])}…</code></td><td>{igual}</td></tr>")
    if not resumen["pares_detalle"]:
        p.append("<tr><td colspan='4'>Ningún par conectado.</td></tr>")
    p.append("</table>")
    for propuesta in resumen["propuestas"]:
        p.append(f"<p class='AVISO'>Propuesta sin cofirmar <code>{_e(propuesta['id'][:10])}</code>: "
                 f"{_e(propuesta['tipo'])} {_e(propuesta['concesion'])} "
                 f"{_e(json.dumps(propuesta['datos'], ensure_ascii=False))}</p>")
    p.append("</div></div><h2>Alertas y avisos recientes</h2><div class='caja'><table>"
             "<tr><th>Bloque</th><th>Hora</th><th>Concesión</th><th>Nivel</th><th>Detalle</th></tr>")
    for a in resumen["avisos"]:
        p.append(f"<tr><td><a href='/bloque/{_e(a['bloque'])}'>{_e(a['bloque'])}</a></td>"
                 f"<td>{_hora(a['t'])}</td><td>{_e(a['concesion'])}</td>"
                 f"<td class='{_e(a['nivel'])}'>{_e(a['nivel'])}</td><td>{_e(a['texto'])}</td></tr>")
    p.append(f"</table></div><h2>Últimos bloques · <a href='/bloques'>ver todos</a></h2>"
             f"<div class='caja'>{_tabla_bloques(ultimos, contexto)}</div>")
    if resumen["documentos"]:
        p.append("<h2>Documentos anclados (sólo su SHA-256)</h2><div class='caja'><table>")
        for d in resumen["documentos"]:
            p.append(f"<tr><td>{_e(d['concesion'])}</td><td>{_e(d['nombre'])}</td>"
                     f"<td><code>{_e(d['sha256'])}</code></td></tr>")
        p.append("</table></div>")
    return _pagina(f"Nodo {resumen['nodo']}", "".join(p))


def pagina_bloques(nombre, principal, contexto):
    cuerpo = (f"<h1><a href='/'>Explorador · nodo {_e(nombre)}</a> › todos los bloques</h1>"
              f"<div class='caja'>{_tabla_bloques(reversed(principal), contexto)}</div>")
    return _pagina("Bloques", cuerpo)


def revisar_bloque(bloque, anterior, contexto):
    """Vuelve a verificar un bloque. Devuelve [(comprobación, resultado)]."""
    if bloque["idx"] == 0:
        return [("Es el bloque génesis: su raíz es el SHA-256 del archivo génesis",
                 bloque["raiz_merkle"] == contexto["id_red"]
                 and bloque["hash"] == bloques.hash_bloque(bloque))]
    ids = [bloques.id_tx(tx) for tx in bloque["txs"]]
    ficha = contexto["autorizados"].get(bloque["minero"])
    return [
        ("El hash es SHA256(SHA256(encabezado ‖ nonce))", bloque["hash"] == bloques.hash_bloque(bloque)),
        ("Prueba de trabajo: hash ≤ objetivo", int(bloque["hash"], 16) <= contexto["objetivo"]),
        ("La raíz de Merkle corresponde a las transacciones",
         bloque["raiz_merkle"] == cripto.raiz_merkle(ids)),
        ("El minero es un nodo autorizado en el génesis", ficha is not None and ficha["rol"] == "nodo"),
        ("Firma del minero sobre el hash",
         cripto.verificar_firma(bloque["minero"], bytes.fromhex(bloque["hash"]), bloque["firma"])),
        ("Enlaza con el hash del bloque anterior",
         anterior is not None and bloque["hash_anterior"] == anterior["hash"]),
    ]


def pagina_bloque(nombre, bloque, anterior, es_ultimo, contexto):
    """Detalle de un bloque: comprobaciones y transacciones con sus firmas."""
    n = bloque["idx"]
    navegacion = []
    if n > 0:
        navegacion.append(f"<a href='/bloque/{n - 1}'>← bloque {n - 1}</a>")
    if not es_ultimo:
        navegacion.append(f"<a href='/bloque/{n + 1}'>bloque {n + 1} →</a>")
    p = [f"<h1><a href='/'>Explorador · nodo {_e(nombre)}</a> › bloque {n}</h1>",
         f"<div class='caja'>{' · '.join(navegacion)}<table>"]
    campos = [("Altura", n), ("Hash", bloque["hash"]), ("Hash previo", bloque["hash_anterior"]),
              ("Raíz de Merkle", bloque["raiz_merkle"]), ("Nonce", bloque["nonce"]),
              ("Objetivo", bloque["objetivo"]),
              ("Minero", nombre_de(contexto, bloque["minero"])),
              ("Hora", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(bloque["t"]))),
              ("Transacciones", len(bloque["txs"]))]
    for etiqueta, valor in campos:
        p.append(f"<tr><th>{etiqueta}</th><td><code>{_e(valor)}</code></td></tr>")
    p.append("</table></div><h2>Comprobaciones (recalculadas al cargar esta página)</h2>"
             "<div class='caja'><table>")
    for texto, bien in revisar_bloque(bloque, anterior, contexto):
        p.append(f"<tr><td>{_e(texto)}</td><td>{_marca(bien)}</td></tr>")
    p.append("</table></div><h2>Transacciones</h2>")
    for posicion, tx in enumerate(bloque["txs"]):
        mensaje = bloques.mensaje_tx(tx)
        p.append(f"<div class='caja'><b>{posicion + 1}. {_e(tx['tipo'])}</b> · concesión "
                 f"{_e(tx['concesion'])} · emisor <b>{_e(nombre_de(contexto, tx['emisor']))}</b> · "
                 f"{_hora(tx['t'])}<br>"
                 f"<span class='nota'>id <code>{_e(bloques.id_tx(tx))}</code> · nonce "
                 f"{_e(tx['nonce'])}</span><br>"
                 f"Datos: <code>{_e(json.dumps(tx['datos'], ensure_ascii=False))}</code><table>"
                 "<tr><th>Firmante</th><th>Firma ECDSA (r ‖ s)</th><th>¿Válida?</th></tr>")
        for firma in tx["firmas"]:
            bien = cripto.verificar_firma(firma["firmante"], mensaje, firma["firma"])
            p.append(f"<tr><td>{_e(nombre_de(contexto, firma['firmante']))}</td>"
                     f"<td><code>{_e(firma['firma'])}</code></td><td>{_marca(bien)}</td></tr>")
        p.append("</table></div>")
    if not bloque["txs"]:
        p.append("<div class='caja'>El génesis no lleva transacciones: lleva la lista de llaves "
                 "autorizadas.</div>")
    return _pagina(f"Bloque {n}", "".join(p))


def iniciar(nodo, puerto):
    """Levanta el explorador en 127.0.0.1 (sólo visible desde la propia computadora)."""
    contexto = nodo.contexto

    class Manejador(BaseHTTPRequestHandler):
        def do_GET(self):
            ruta = self.path.split("?", 1)[0]
            tipo = "text/html; charset=utf-8"
            if ruta == "/estado.json":
                cuerpo = json.dumps(nodo.resumen(), ensure_ascii=False)
                tipo = "application/json; charset=utf-8"
            elif ruta == "/":
                resumen = nodo.resumen()
                with nodo.candado:
                    principal = nodo.cadena.principal()
                ultimos = list(reversed(principal[-BLOQUES_EN_PORTADA:]))
                cuerpo = pagina_inicio(resumen, ultimos, contexto)
            elif ruta == "/bloques":
                with nodo.candado:
                    principal = nodo.cadena.principal()
                cuerpo = pagina_bloques(nodo.nombre, principal, contexto)
            elif ruta.startswith("/bloque/") and ruta[8:].isdigit() and len(ruta) < 20:
                n = int(ruta[8:])
                with nodo.candado:
                    principal = nodo.cadena.principal()
                if n >= len(principal):
                    self.send_error(404, "No existe ese bloque")
                    return
                anterior = principal[n - 1] if n > 0 else None
                cuerpo = pagina_bloque(nodo.nombre, principal[n], anterior,
                                       n == len(principal) - 1, contexto)
            else:
                self.send_error(404)
                return
            datos = cuerpo.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(datos)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(datos)

        def log_message(self, formato, *argumentos):
            pass                    # sin ruido en la consola del nodo

    servidor = ThreadingHTTPServer(("127.0.0.1", puerto), Manejador)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    return servidor
