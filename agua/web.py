"""Página de estado del nodo: sólo lectura, con la biblioteca estándar.

Qué responde: ¿cómo ver de un vistazo la válvula, el saldo, el estado de la
concesión, los últimos bloques y las alertas?

Abre http://127.0.0.1:PUERTO en el navegador de la misma computadora. La
página se recarga sola cada 2 segundos. No acepta ninguna orden: todo se
opera desde la consola.
"""

import html
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

COLORES = {"EN_REGLA_CERRADA": "#1b7f3b", "EXTRAYENDO": "#1565c0", "CUOTA_AGOTADA": "#b26a00",
           "ALERTA_INTEGRIDAD": "#c62828", "SUSPENDIDA": "#4a148c"}

ESTILO = """body{font-family:system-ui,sans-serif;margin:24px;background:#f4f6f8;color:#1c2733}
h1{font-size:20px} h2{font-size:15px;margin:22px 0 6px}
.caja{background:#fff;border:1px solid #d5dbe1;border-radius:8px;padding:14px;margin-bottom:12px}
.estado{display:inline-block;color:#fff;padding:3px 10px;border-radius:12px;font-weight:600}
.barra{background:#e3e8ed;border-radius:6px;height:16px;overflow:hidden;margin:6px 0}
.barra div{height:16px;background:#1565c0}
table{border-collapse:collapse;width:100%;font-size:13px}
td,th{border-bottom:1px solid #e3e8ed;padding:4px 8px;text-align:left}
code{font-size:12px} .ALERTA,.INFRACCION{color:#c62828;font-weight:600} .AVISO{color:#b26a00}"""


def _e(valor):
    return html.escape(str(valor))


def pagina(resumen):
    """Arma el HTML a partir del resumen del nodo. Todo texto se escapa."""
    p = [f"<!doctype html><html lang='es'><head><meta charset='utf-8'>"
         f"<meta http-equiv='refresh' content='2'><title>Nodo {_e(resumen['nodo'])}</title>"
         f"<style>{ESTILO}</style></head><body>",
         f"<h1>Trazabilidad hídrica · nodo {_e(resumen['nodo'])}</h1>",
         f"<div class='caja'>Altura <b>{_e(resumen['altura'])}</b> · punta "
         f"<code>{_e(resumen['punta'][:24])}…</code> · pares: "
         f"<b>{_e(', '.join(resumen['pares']) or 'ninguno')}</b>"
         f"{' · <b>AISLADO</b>' if resumen['aislado'] else ''} · en espera: "
         f"{_e(resumen['en_espera'])} · propuestas: {len(resumen['propuestas'])}</div>"]
    if not resumen["concesiones"]:
        p.append("<div class='caja'>Todavía no hay concesiones con cuota asignada.</div>")
    for ident, c in resumen["concesiones"].items():
        porcentaje = 100 * c["saldo_m3"] / c["cuota_m3"] if c["cuota_m3"] else 0
        p.append(f"<div class='caja'><h2>Concesión {_e(ident)} "
                 f"<span class='estado' style='background:{COLORES.get(c['estado'], '#555')}'>"
                 f"{_e(c['estado'])}</span></h2>"
                 f"Saldo: <b>{c['saldo_m3']:.1f}</b> de {c['cuota_m3']:.0f} m³ ({_e(c['periodo'])})"
                 f"<div class='barra'><div style='width:{porcentaje:.1f}%'></div></div>"
                 f"Válvula: <b>{_e(c['valvula'])} %</b> · Infracciones: <b>{_e(c['infracciones'])}</b>")
        for alerta in c["alertas"]:
            p.append(f"<div class='ALERTA'>ALERTA: {_e(alerta)}</div>")
        p.append("</div>")
    p.append("<h2>Alertas y avisos recientes</h2><div class='caja'><table>"
             "<tr><th>Bloque</th><th>Hora</th><th>Concesión</th><th>Nivel</th><th>Detalle</th></tr>")
    for a in resumen["avisos"]:
        hora = time.strftime("%H:%M:%S", time.localtime(a["t"]))
        p.append(f"<tr><td>{_e(a['bloque'])}</td><td>{hora}</td><td>{_e(a['concesion'])}</td>"
                 f"<td class='{_e(a['nivel'])}'>{_e(a['nivel'])}</td><td>{_e(a['texto'])}</td></tr>")
    p.append("</table></div><h2>Últimos bloques</h2><div class='caja'><table>"
             "<tr><th>#</th><th>Hash</th><th>Minero</th><th>Tx</th><th>Hora</th></tr>")
    for b in resumen["bloques"]:
        hora = time.strftime("%H:%M:%S", time.localtime(b["t"]))
        p.append(f"<tr><td>{_e(b['idx'])}</td><td><code>{_e(b['hash'][:32])}…</code></td>"
                 f"<td>{_e(b['minero'])}</td><td>{_e(b['txs'])}</td><td>{hora}</td></tr>")
    p.append("</table></div>")
    if resumen["documentos"]:
        p.append("<h2>Documentos anclados</h2><div class='caja'><table>")
        for d in resumen["documentos"]:
            p.append(f"<tr><td>{_e(d['concesion'])}</td><td>{_e(d['nombre'])}</td>"
                     f"<td><code>{_e(d['sha256'])}</code></td></tr>")
        p.append("</table></div>")
    p.append("</body></html>")
    return "".join(p)


def iniciar(nodo, puerto):
    """Levanta la página en 127.0.0.1 (sólo visible desde la propia computadora)."""

    class Manejador(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/estado.json":
                cuerpo = json.dumps(nodo.resumen(), ensure_ascii=False).encode("utf-8")
                tipo = "application/json; charset=utf-8"
            elif self.path == "/":
                cuerpo = pagina(nodo.resumen()).encode("utf-8")
                tipo = "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(cuerpo)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(cuerpo)

        def log_message(self, formato, *argumentos):
            pass                    # sin ruido en la consola del nodo

    servidor = ThreadingHTTPServer(("127.0.0.1", puerto), Manejador)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    return servidor
