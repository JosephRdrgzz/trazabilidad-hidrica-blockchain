"""Panel de control: los mismos mandos del simulador y de la consola, con botones.

Qué responde: ¿cómo operar la demostración sin teclear comandos?

Es una página web local (http://127.0.0.1:PUERTO) con tres grupos de mandos.
Cada grupo aparece sólo si ESTA computadora tiene las llaves para usarlo:
  - Sensores (válvula, caudal, sabotaje, energía) y transacciones alteradas:
    requieren las cuatro llaves de sensor (la computadora de la Empresa).
  - Autoridad: proponer cuota, suspender, reactivar (llave «autoridad»).
  - Auditor: cofirmar las propuestas pendientes (llave «auditor»).
En el modo de una sola computadora están los tres.

El panel no tiene poderes propios: arma y firma transacciones con las llaves
locales y se las entrega al nodo por TCP, igual que el simulador. El nodo las
valida como cualquier otra.

Seguridad: sólo escucha en 127.0.0.1 y cada formulario lleva un código
secreto que cambia en cada arranque, para que otra página abierta en el
navegador no pueda apretar los botones por nosotros.

Dos presentaciones de los mismos mandos:
  /         tablero visual: la toma de agua dibujada (SVG) y animada con el
            estado del simulador; usa JavaScript del navegador, sin librerías.
  /clasico  la misma funcionalidad con formularios HTML, sin JavaScript.
El servidor sólo usa la biblioteca estándar (http.server).
"""

import collections
import json
import secrets
import threading
import time
import urllib.parse
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import bloques, cripto
from .config import es_concesion
from .simulador import ESCENARIOS, Simulador
from .web import COLORES, ESTILO, _e

ESTILO_PANEL = ESTILO + """
form{display:inline-block;margin:3px 6px 3px 0}
input[type=number]{width:80px} input[type=text]{width:220px}
button{padding:6px 11px;border:1px solid #2b3545;border-radius:9px;background:#161c27;color:#e7ebf2;cursor:pointer}
button:hover{background:#222b3a} button.rojo{background:#2a1418;border-color:#6b2b33;color:#ffb3ba}
input{background:#0a0e14;color:#e7ebf2;border:1px solid #2b3545;border-radius:8px;padding:5px 7px}
iframe{width:100%;height:560px;border:0}"""

TITULO_EJEMPLO = Path(__file__).parent / "estatico" / "titulo_concesion_ejemplo.pdf"

# Logos de los actores: archivos opcionales en agua/estatico/logos/ (conagua,
# cocacola y profepa, en .png, .jpg o .svg). Si falta uno, el tablero muestra
# las iniciales.
CARPETA_LOGOS = Path(__file__).parent / "estatico" / "logos"
LOGOS = ("conagua", "cocacola", "profepa")
TIPOS_LOGO = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
              ".svg": "image/svg+xml"}


def buscar_logo(nombre):
    """Devuelve (bytes, tipo) del logo pedido, o None si no está en la carpeta."""
    if nombre not in LOGOS:
        return None
    for extension, tipo in TIPOS_LOGO.items():
        ruta = CARPETA_LOGOS / (nombre + extension)
        if ruta.is_file() and ruta.stat().st_size <= 2 * 1024 * 1024:
            return ruta.read_bytes(), tipo
    return None


MAX_DOCUMENTO = 20 * 1024 * 1024     # tamaño máximo de un archivo que se sella o verifica

ALTERADAS = {
    "firma": "Firma inválida",
    "monto": "Monto modificado después de firmar",
    "emisor": "Emisor no autorizado",
    "nonce": "Nonce repetido",
}


class Panel:
    def __init__(self, contexto, cliente, concesion, simulador=None, sk_autoridad=None,
                 sk_auditor=None):
        self.contexto = contexto
        self.cliente = cliente                  # conexión propia con el nodo local
        self.concesion = concesion
        self.simulador = simulador
        self.sk_autoridad = sk_autoridad
        self.sk_auditor = sk_auditor
        self.candado = threading.Lock()
        self.bitacora = collections.deque(maxlen=18)     # últimos resultados
        self.eventos = collections.deque(maxlen=60)      # transacciones enviadas (para animarlas)
        self.secuencia = 0
        self.codigo = secrets.token_urlsafe(16)          # contra peticiones de otras páginas
        self.ultimo_nonce = 0
        self.escenario_en_curso = None
        self.url_explorador = ""                 # lo fija quien arranca el panel
        self.latido_reportado = None             # último silencio que el Auditor ya reportó
        # Segundos sin latido antes de reportar: el intervalo de la cadena más
        # un margen para que el último heartbeat alcance a minarse.
        self.margen_vigilancia = (contexto["intervalo_heartbeat"]
                                  + max(5, contexto["intervalo_heartbeat"] // 3))
        self.detenido = False
        if sk_auditor is not None:
            threading.Thread(target=self._vigilar, daemon=True).start()
        if simulador is not None:
            simulador.avisar = self.anotar
            simulador.al_enviar = self.registrar_evento
            simulador.tick_automatico = True
            threading.Thread(target=simulador.ciclo_automatico, daemon=True).start()

    # ------------------------------------------------------------ utilidades

    def anotar(self, texto):
        self.bitacora.appendleft(time.strftime("%H:%M:%S ") + texto.strip())

    def registrar_evento(self, quien, tx, respuesta):
        """Guarda cada transacción enviada y la respuesta del nodo."""
        self.secuencia += 1
        self.eventos.append({
            "n": self.secuencia, "quien": quien, "tipo": tx.get("tipo", "?"),
            "datos": tx.get("datos", {}), "t": time.time(),
            "aceptada": bool(respuesta.get("aceptada")),
            "motivo": str(respuesta.get("motivo", "")),
        })

    def pedir(self, mensaje):
        with self.candado:
            return self.cliente.pedir(mensaje)

    def entregar(self, tx, descripcion, quien="intruso"):
        """Entrega una transacción al nodo y anota su respuesta."""
        respuesta = self.pedir({"tipo": "tx", "tx": tx})
        self.registrar_evento(quien, tx, respuesta)
        marca = "ok" if respuesta.get("aceptada") else "RECHAZO"
        self.anotar(f"{marca}  {descripcion} -> {respuesta.get('motivo')}")
        return respuesta

    def estado(self):
        return self.pedir({"tipo": "pedir_estado"}).get("estado", {})

    def _firmar_como(self, sk, tipo, datos):
        self.ultimo_nonce = bloques.nonce_nuevo(self.ultimo_nonce)
        return bloques.crear_tx(self.contexto, tipo, self.concesion, datos, sk,
                                nonce=self.ultimo_nonce)

    # ------------------------------------------------------------ vigilancia del Auditor

    def _vigilar(self):
        """El Auditor reporta solo la falta de heartbeat (igual que «vigilar» en la consola).

        Un sensor sin energía no puede avisar que se apagó; por eso lo reporta
        el Auditor, y la cadena comprueba que el latido de verdad falta.
        """
        while not self.detenido:
            time.sleep(min(3, self.margen_vigilancia / 2))
            margen = self.margen_vigilancia
            try:
                c = self.estado().get("concesiones", {}).get(self.concesion)
                if (c and not c["desconexion_reportada"]
                        and c["ultimo_heartbeat"] != self.latido_reportado
                        and time.time() - c["ultimo_heartbeat"] > margen):
                    self.latido_reportado = c["ultimo_heartbeat"]
                    tx = self._firmar_como(self.sk_auditor, "DesconexionSospechosa",
                                           {"ultimo_heartbeat": c["ultimo_heartbeat"]})
                    self.entregar(tx, "Auditor reporta DesconexionSospechosa", "auditor")
            except (ConnectionError, KeyError, ValueError):
                pass

    # ------------------------------------------------------------ acciones

    def ejecutar(self, accion, campos):
        """Ejecuta el botón apretado. Los errores se anotan, no se propagan."""
        try:
            self._ejecutar(accion, campos)
        except (ValueError, KeyError) as error:
            self.anotar(f"No se pudo: {error}")
        except ConnectionError as error:
            self.anotar(f"Se perdió la conexión con el nodo: {error}")

    def _entero(self, campos, nombre, minimo, maximo):
        try:
            valor = int(campos.get(nombre, ""))
        except ValueError:
            raise ValueError(f"«{nombre}» debe ser un número entero") from None
        if not minimo <= valor <= maximo:
            raise ValueError(f"«{nombre}» debe estar entre {minimo} y {maximo}")
        return valor

    def _ejecutar(self, accion, campos):
        sim = self.simulador
        if accion == "reiniciar":
            respuesta = self.pedir({"tipo": "reiniciar"})
            if not respuesta.get("aceptada"):
                raise ValueError(respuesta.get("motivo", "el nodo no aceptó el reinicio"))
            if sim is not None:
                sim.reiniciar_fisico()
            self.latido_reportado = None
            self.anotar("REINICIO: " + str(respuesta.get("motivo")))
        elif accion in ("abrir", "cerrar", "caudal", "bypass", "sabotaje", "quitar", "cortar",
                      "restaurar", "reparar", "extraer", "llenar", "escenario", "alterada"):
            if sim is None:
                raise ValueError("Esta computadora no tiene las llaves de los sensores")
            if self.escenario_en_curso:
                raise ValueError(f"Espera a que termine el escenario «{self.escenario_en_curso}»")
            if accion == "abrir":
                sim.abrir(self._entero(campos, "apertura", 1, 100))
            elif accion == "cerrar":
                sim.cerrar()
            elif accion == "caudal":
                sim.fuga(self._entero(campos, "litros", 1, 10 ** 9))
            elif accion == "bypass":
                sim.bypass()
            elif accion == "sabotaje":
                sim.sabotaje(campos.get("causa", "carcasa"))
            elif accion == "quitar":
                sim.quitar_sabotaje(campos.get("causa", "carcasa"))
            elif accion == "cortar":
                sim.cortar_energia()
            elif accion == "restaurar":
                sim.restaurar_energia()
            elif accion == "reparar":
                sim.reparar()
            elif accion == "extraer":
                sim.extraer(self._entero(campos, "extraer_m3", 1, 10 ** 9) * 1000)
            elif accion == "llenar":
                sim.llenar()
            elif accion == "escenario":
                self._lanzar_escenario(campos.get("nombre", ""))
            else:
                self._alterada(campos.get("clase", ""))
        elif accion in ("cuota", "suspender", "reactivar", "anclar"):
            if self.sk_autoridad is None:
                raise ValueError("Esta computadora no tiene la llave de la Autoridad")
            if accion == "anclar":
                # El PDF no sale de esta computadora: a la cadena sólo va su SHA-256.
                ruta = Path(campos.get("ruta", "").strip() or TITULO_EJEMPLO)
                if not ruta.is_file() or ruta.stat().st_size > 20 * 1024 * 1024:
                    raise ValueError(f"No se encontró el archivo «{ruta}» (o pesa más de 20 MB)")
                datos = {"nombre": ruta.name[:120], "sha256": cripto.sha256_hex(ruta.read_bytes())}
                tx = self._firmar_como(self.sk_autoridad, "AnclarDocumento", datos)
                self.entregar(tx, f"CONAGUA sella {datos['nombre']} ({datos['sha256'][:12]}…)",
                              "autoridad")
                return
            if accion == "cuota":
                datos = {"cuota_m3": self._entero(campos, "m3", 1, 10 ** 9),
                         "periodo": time.strftime("%Y-%m")}
                tx = self._firmar_como(self.sk_autoridad, "AsignarCuota", datos)
            else:
                tipo = "Suspender" if accion == "suspender" else "Reactivar"
                motivo = campos.get("motivo", "").strip() or "sin motivo indicado"
                tx = self._firmar_como(self.sk_autoridad, tipo, {"motivo": motivo[:200]})
            self.entregar(tx, f"Autoridad propone {tx['tipo']} {tx['datos']}", "autoridad")
        elif accion == "cofirmar":
            if self.sk_auditor is None:
                raise ValueError("Esta computadora no tiene la llave del Auditor")
            respuesta = self.pedir({"tipo": "pedir_propuesta", "id": campos.get("id", "")})
            propuesta = respuesta.get("tx")
            if not isinstance(propuesta, dict):
                raise ValueError("Esa propuesta ya no está pendiente")
            # El Auditor firma lo que el nodo le muestra; el nodo ya verificó la
            # firma de la Autoridad antes de guardarla como propuesta.
            self.entregar(bloques.cofirmar_tx(propuesta, self.sk_auditor),
                          f"Auditor cofirma {propuesta.get('tipo')}", "auditor")
        else:
            raise ValueError("Acción desconocida")

    def documento(self, accion, nombre, contenido):
        """Sella o verifica un archivo que el navegador subió a este panel.

        El archivo NO se guarda ni viaja a la red: aquí se calcula su SHA-256
        y a la cadena sólo van el nombre y esa huella (`AnclarDocumento`,
        firmada por la Autoridad). Verificar es recalcular la huella y
        buscarla entre las ya selladas: un solo byte distinto y no coincide.
        """
        try:
            nombre = Path(nombre.replace("\\", "/")).name.strip()[:120] or "documento.pdf"
            if not contenido:
                raise ValueError("El archivo está vacío")
            huella = cripto.sha256_hex(contenido)
            if accion == "sellar":
                if self.sk_autoridad is None:
                    raise ValueError("Esta computadora no tiene la llave de la Autoridad")
                tx = self._firmar_como(self.sk_autoridad, "AnclarDocumento",
                                       {"nombre": nombre, "sha256": huella})
                self.entregar(tx, f"CONAGUA sella {nombre} ({huella[:12]}…)", "autoridad")
            elif accion == "verificar":
                sellados = [d for d in self.estado().get("documentos", [])
                            if d["sha256"] == huella]
                if sellados:
                    cuando = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(sellados[0]["t"]))
                    self.anotar(f"ok  «{nombre}» ES el documento sellado en la cadena como "
                                f"«{sellados[0]['nombre']}» el {cuando} ({huella[:12]}…)")
                else:
                    self.anotar(f"RECHAZO  «{nombre}» NO coincide con ningún documento sellado: "
                                f"su huella {huella[:12]}… no está en la cadena")
            else:
                raise ValueError("Acción desconocida")
        except (ValueError, KeyError) as error:
            self.anotar(f"No se pudo: {error}")
        except ConnectionError as error:
            self.anotar(f"Se perdió la conexión con el nodo: {error}")

    def _lanzar_escenario(self, nombre):
        if nombre not in ESCENARIOS:
            raise ValueError("Escenario desconocido")
        sim = self.simulador

        def correr():
            sim.tick_automatico = False
            try:
                sim.escenario(nombre)
            except (ValueError, ConnectionError) as error:
                self.anotar(f"El escenario se detuvo: {error}")
            finally:
                sim.tick_automatico = True
                self.escenario_en_curso = None

        self.escenario_en_curso = nombre
        threading.Thread(target=correr, daemon=True).start()

    def _alterada(self, clase):
        """Cuatro transacciones que la cadena debe rechazar, una por botón."""
        sim = self.simulador
        if clase not in ALTERADAS:
            raise ValueError("Clase de alteración desconocida")
        self.anotar(f"--- Intento: {ALTERADAS[clase]} ---")
        with sim.candado:
            if clase == "firma":
                tx = sim._firmar("sensor_caudal", "ConsumoRegistrado", {"litros": 50000, "lpm": 1500})
                firma = tx["firmas"][0]["firma"]
                tx["firmas"][0]["firma"] = ("0" if firma[0] != "0" else "1") + firma[1:]
                self.entregar(tx, "Consumo con la firma cambiada en un dígito", "sensor_caudal")
            elif clase == "monto":
                tx = sim._firmar("sensor_caudal", "ConsumoRegistrado", {"litros": 100000, "lpm": 3000})
                tx["datos"] = {"litros": 1, "lpm": 3000}
                self.entregar(tx, "Consumo firmado por 100 000 L y cambiado a 1 L", "sensor_caudal")
            elif clase == "emisor":
                intrusa = cripto.generar_llave()
                tx = bloques.crear_tx(self.contexto, "ValvulaCerrada", self.concesion, {}, intrusa)
                self.entregar(tx, "ValvulaCerrada firmada con una llave que no está en el génesis")
            else:
                primera = sim._firmar("sensor_energia", "Heartbeat", {"energia": True})
                self.entregar(primera, "Heartbeat original", "sensor_energia")
                segunda = bloques.crear_tx(self.contexto, "Heartbeat", self.concesion,
                                           {"energia": True}, sim.llaves["sensor_energia"],
                                           nonce=primera["nonce"], t=primera["t"] + 1)
                self.entregar(segunda, "Otro heartbeat con el MISMO nonce", "sensor_energia")

    # ------------------------------------------------------------ datos en vivo

    def datos(self):
        """Todo lo que el tablero visual necesita, en un solo diccionario."""
        sim = self.simulador
        fisico = None
        if sim is not None:
            fisico = {
                "apertura": sim.apertura, "energia": sim.energia, "lpm": sim.lpm_actual,
                "lpm_maximo": sim.caudal_maximo_lpm, "acumulado_m3": sim.acumulado_l / 1000,
                "carcasa_abierta": sim.carcasa_abierta, "iman_cerca": sim.iman_cerca,
                "segundos_desde_latido": (round(time.time() - sim.ultimo_latido, 1)
                                          if sim.ultimo_latido else None),
                "escenario": self.escenario_en_curso,
            }
        try:
            cadena = self.estado()
        except ConnectionError:
            cadena = None
        return {
            "concesion": self.concesion,
            "mandos": {"sensores": sim is not None, "autoridad": self.sk_autoridad is not None,
                       "auditor": self.sk_auditor is not None},
            "fisico": fisico,
            "cadena": cadena,
            "eventos": list(self.eventos),
            "demo": bool(cadena and cadena.get("modo_demo")),
            "bypass": bool(sim is not None and time.time() < sim.bypass_hasta),
            "titulo_ejemplo": str(TITULO_EJEMPLO),
            "intervalo_heartbeat": self.contexto["intervalo_heartbeat"],
            "margen_vigilancia": self.margen_vigilancia,
            # Para «Resultado del último botón»: sin las lecturas periódicas
            # (latidos y caudal), que taparían la respuesta que se busca.
            "bitacora": [linea for linea in self.bitacora
                         if not (" ok " in linea and ("Heartbeat" in linea
                                                      or "ConsumoRegistrado" in linea))][:6],
            "explorador": self.url_explorador,
        }

    def pagina_tablero(self):
        """Tablero visual (HTML + SVG + un poco de JavaScript del navegador)."""
        plantilla = (Path(__file__).parent / "estatico" / "tablero.html").read_text(encoding="utf-8")
        return plantilla.replace("__CODIGO__", self.codigo)

    # ------------------------------------------------------------ páginas

    def _boton(self, accion, etiqueta, campos="", ocultos=None, rojo=False, destino=""):
        extra = "".join(f"<input type='hidden' name='{_e(k)}' value='{_e(v)}'>"
                        for k, v in (ocultos or {}).items())
        return (f"<form method='post' action='/accion'{destino}>"
                f"<input type='hidden' name='codigo' value='{_e(self.codigo)}'>"
                f"<input type='hidden' name='accion' value='{_e(accion)}'>{extra}{campos}"
                f"<button{' class=rojo' if rojo else ''}>{_e(etiqueta)}</button></form>")

    def pagina(self):
        """Página principal: los mandos. El estado va en un marco que se recarga solo."""
        p = [f"<!doctype html><html lang='es'><head><meta charset='utf-8'>"
             f"<title>Panel · {_e(self.concesion)}</title><style>{ESTILO_PANEL}</style></head><body>"
             f"<h1>Panel de control · concesión {_e(self.concesion)}</h1><div class='fila'>"]
        p.append("<div class='caja'><h2>Sensores de la Empresa</h2>")
        if self.simulador is None:
            p.append("<span class='nota'>Esta computadora no tiene las llaves de los sensores. "
                     "Estos mandos están en la computadora de la Empresa.</span>")
        else:
            p.append(
                self._boton("abrir", "Abrir válvula",
                            "<input type='number' name='apertura' value='60' min='1' max='100'> % ")
                + self._boton("cerrar", "Cerrar válvula") + "<br>"
                + self._boton("llenar", "Llenar tanque (extraer el saldo restante)")
                + self._boton("extraer", "Extraer cantidad",
                              "<input type='number' name='extraer_m3' value='1000' min='1'> m³ ")
                + "<br>"
                + self._boton("caudal", "Registrar caudal manual",
                              "<input type='number' name='litros' value='5000' min='1'> L ")
                + "<span class='nota'>(con la válvula cerrada = inconsistencia)</span><br>"
                + self._boton("sabotaje", "Sabotaje: abrir carcasa", ocultos={"causa": "carcasa"},
                              rojo=True)
                + self._boton("sabotaje", "Sabotaje: imán", ocultos={"causa": "magnetico"}, rojo=True)
                + "<br>" + self._boton("quitar", "Cerrar carcasa", ocultos={"causa": "carcasa"})
                + self._boton("quitar", "Quitar imán", ocultos={"causa": "magnetico"})
                + "<span class='nota'>(sólo lo físico: la alerta en la cadena sigue)</span>"
                + "<br>" + self._boton("cortar", "Cortar energía", rojo=True)
                + self._boton("restaurar", "Restaurar energía")
                + "<h2>Escenarios automáticos (misma semilla, mismas lecturas)</h2>"
                + "".join(self._boton("escenario", n, ocultos={"nombre": n}) for n in ESCENARIOS)
                + "<h2>Enviar transacción alterada (debe rechazarse)</h2>"
                + "".join(self._boton("alterada", texto, ocultos={"clase": clase}, rojo=True)
                          for clase, texto in ALTERADAS.items()))
        p.append("</div><div class='caja'><h2>Autoridad</h2>")
        if self.sk_autoridad is None:
            p.append("<span class='nota'>Esta computadora no tiene la llave de la Autoridad.</span>")
        else:
            p.append(
                self._boton("cuota", "Proponer cuota",
                            "<input type='number' name='m3' value='1000' min='1'> m³ ")
                + "<br>" + self._boton("suspender", "Proponer suspensión",
                                       "<input type='text' name='motivo' placeholder='motivo'> ",
                                       rojo=True)
                + "<br>" + self._boton("reactivar", "Proponer reactivación",
                                       "<input type='text' name='motivo' placeholder='motivo'> ")
                + "<p class='nota'>Las tres son propuestas: no valen hasta que el Auditor "
                  "cofirma.</p>")
        p.append("<h2>Auditor</h2>")
        if self.sk_auditor is None:
            p.append("<span class='nota'>Esta computadora no tiene la llave del Auditor.</span>")
        else:
            p.append("<span class='nota'>Las propuestas pendientes aparecen abajo con su botón "
                     "«Cofirmar».</span>")
        p.append("</div></div><iframe src='/estado' title='estado'></iframe></body></html>")
        return "".join(p)

    def pagina_estado(self):
        """Marco que se recarga cada 2 s: estado, propuestas y resultados."""
        p = [f"<!doctype html><html lang='es'><head><meta charset='utf-8'>"
             f"<meta http-equiv='refresh' content='2'><style>{ESTILO_PANEL}</style></head><body>"
             "<div class='fila'><div class='caja'><h2>Estado</h2>"]
        try:
            estado = self.estado()
        except ConnectionError as error:
            return "".join(p) + f"<span class='mal'>Sin conexión con el nodo: {_e(error)}</span></div></div></body></html>"
        sim = self.simulador
        if sim is not None:
            p.append(f"<b>Físico (simulado):</b> válvula {_e(sim.apertura)} % · energía "
                     f"{'sí' if sim.energia else '<span class=mal>CORTADA</span>'} · extraído "
                     f"según el caudalímetro {sim.acumulado_l / 1000:.1f} m³")
            if self.escenario_en_curso:
                p.append(f" · <span class='AVISO'>escenario «{_e(self.escenario_en_curso)}» en curso</span>")
            p.append("<br>")
        c = estado.get("concesiones", {}).get(self.concesion)
        if c is None:
            p.append("<b>En la cadena:</b> la concesión aún no tiene cuota asignada.")
        else:
            p.append(f"<b>En la cadena:</b> <span class='estado' style='background:"
                     f"{COLORES.get(c['estado'], '#555')}'>{_e(c['estado'])}</span> saldo "
                     f"<b>{c['saldo_m3']:.1f}</b> de {c['cuota_m3']:.0f} m³ · válvula "
                     f"{_e(c['valvula'])} % · infracciones <b>{_e(c['infracciones'])}</b>")
            for alerta in c["alertas"]:
                p.append(f"<br><span class='ALERTA'>ALERTA: {_e(alerta)}</span>")
        p.append(f"<p class='nota'>Nodo {_e(estado.get('nodo'))} · altura {_e(estado.get('altura'))} "
                 f"· pares: {_e(', '.join(estado.get('pares', [])) or 'ninguno')} · en espera: "
                 f"{_e(estado.get('en_espera'))}</p><h2>Propuestas pendientes de cofirma</h2>")
        propuestas = estado.get("propuestas", [])
        if not propuestas:
            p.append("<span class='nota'>Ninguna.</span>")
        for propuesta in propuestas:
            p.append(f"<p><code>{_e(propuesta['id'][:10])}</code> {_e(propuesta['tipo'])} "
                     f"{_e(propuesta['concesion'])} "
                     f"<code>{_e(json.dumps(propuesta['datos'], ensure_ascii=False))}</code> ")
            if self.sk_auditor is not None:
                p.append(self._boton("cofirmar", "Cofirmar (Auditor)",
                                     ocultos={"id": propuesta["id"]}, destino=" target='_top'"))
            p.append("</p>")
        p.append("</div><div class='caja'><h2>Resultados (lo más reciente arriba)</h2>")
        for linea in self.bitacora:
            clase = "mal" if "RECHAZO" in linea or "No se pudo" in linea else ""
            p.append(f"<div class='{clase}'><code>{_e(linea)}</code></div>")
        if not self.bitacora:
            p.append("<span class='nota'>Aquí aparece la respuesta del nodo a cada botón.</span>")
        p.append("</div></div></body></html>")
        return "".join(p)


def iniciar(panel, puerto):
    """Levanta el panel en 127.0.0.1:puerto."""
    anfitriones = (f"127.0.0.1:{puerto}", f"localhost:{puerto}")

    class Manejador(BaseHTTPRequestHandler):
        def _responder(self, cuerpo, tipo="text/html; charset=utf-8"):
            datos = cuerpo.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(datos)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(datos)

        def do_GET(self):
            if self.path == "/":
                self._responder(panel.pagina_tablero())
            elif self.path == "/api":
                self._responder(json.dumps(panel.datos(), ensure_ascii=False),
                                "application/json; charset=utf-8")
            elif self.path == "/clasico":       # versión sin JavaScript
                self._responder(panel.pagina())
            elif self.path == "/estado":
                self._responder(panel.pagina_estado())
            elif self.path.startswith("/logos/"):
                logo = buscar_logo(self.path[len("/logos/"):])
                if logo is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", logo[1])
                self.send_header("Content-Length", str(len(logo[0])))
                # Un SVG ajeno no debe poder ejecutar nada en la página del panel.
                self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'")
                self.end_headers()
                self.wfile.write(logo[0])
            else:
                self.send_error(404)

        def do_POST(self):
            try:
                largo = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                largo = -1
            ruta, _, consulta = self.path.partition("?")
            if ruta == "/documento":
                # El navegador sube el archivo tal cual (el cuerpo son sus bytes).
                if not 0 <= largo <= MAX_DOCUMENTO or self.headers.get("Host") not in anfitriones:
                    self.send_error(400)
                    return
                campos = {k: v[0] for k, v in urllib.parse.parse_qs(consulta).items()}
                if not secrets.compare_digest(campos.get("codigo", ""), panel.codigo):
                    self.send_error(403, "Formulario no autorizado")
                    return
                panel.documento(campos.get("accion", ""), campos.get("nombre", ""),
                                self.rfile.read(largo))
                self._responder("{}", "application/json")
                return
            if (self.path != "/accion" or not 0 <= largo <= 4096
                    or self.headers.get("Host") not in anfitriones):
                self.send_error(400)
                return
            campos = {k: v[0] for k, v in urllib.parse.parse_qs(
                self.rfile.read(largo).decode("utf-8", "replace")).items()}
            if not secrets.compare_digest(campos.get("codigo", ""), panel.codigo):
                self.send_error(403, "Formulario no autorizado")
                return
            panel.ejecutar(campos.get("accion", ""), campos)
            if campos.get("desde") == "tablero":
                self._responder("{}", "application/json")
                return
            self.send_response(303)             # vuelve a la página de mandos
            self.send_header("Location", "/clasico")
            self.end_headers()

        def log_message(self, formato, *argumentos):
            pass

    servidor = ThreadingHTTPServer(("127.0.0.1", puerto), Manejador)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    return servidor


def crear(contexto, host, puerto_nodo, concesion, llaves_sensores, sk_autoridad, sk_auditor,
          semilla=2026, segundos_por_tick=2.0):
    """Arma el panel con las llaves disponibles y sus conexiones al nodo local."""
    from .red import Cliente
    if not es_concesion(concesion):
        raise ValueError("Identificador de concesión inválido (p. ej. CONC-001)")
    simulador = None
    if llaves_sensores:
        simulador = Simulador(contexto, Cliente(host, puerto_nodo, contexto["id_red"], "sensores"),
                              llaves_sensores, concesion, semilla,
                              segundos_por_tick=segundos_por_tick)
    cliente = Cliente(host, puerto_nodo, contexto["id_red"], "panel")
    tablero = Panel(contexto, cliente, concesion, simulador, sk_autoridad, sk_auditor)
    tablero.url_explorador = f"http://127.0.0.1:{puerto_nodo + 1000}"
    return tablero
