"""El nodo: une cadena, transacciones en espera, minado y red.

Qué responde: ¿qué hace cada computadora cuando recibe una transacción o un
bloque, y cómo se pone al día si estuvo apagada?

Los tres nodos ejecutan exactamente esta lógica; ninguno es servidor central.

Mensajes entre nodos (p2p_blockchain_matematicas.pdf §12.1):
  hola / punta        presentarse y anunciar la altura
  tx / propuesta      difundir una transacción (completa o a falta de cofirma)
  inv / pedir / bloque anunciar un bloque, pedirlo, enviarlo
  pedir_cadena / cadena  ponerse al día
Regla: todo se VALIDA antes de reenviarse.
"""

import collections
import copy
import threading
import time
from pathlib import Path

from . import bloques, cripto, minado, reglas
from .cadena import Cadena
from .config import nombre_de
from .red import Red

LOTE_SINCRONIZACION = 50
MAX_ESPERA = 5000                 # máximo de transacciones en espera
SEGUNDOS_ANUNCIO = 5


class Nodo:
    def __init__(self, base, nombre, sk_nodo, contexto, red_config,
                 avisar=print, escuchar_en="0.0.0.0"):
        if nombre not in red_config:
            raise ValueError(f"El nodo «{nombre}» no está en config/red.json")
        ficha = contexto["autorizados"].get(cripto.publica_hex(sk_nodo))
        if ficha is None or ficha["rol"] != "nodo":
            raise ValueError("La llave de este nodo no está autorizada en el génesis")
        self.nombre = nombre
        self.sk = sk_nodo
        self.publica = cripto.publica_hex(sk_nodo)
        self.contexto = contexto
        self._avisar = avisar
        self.bitacora = collections.deque(maxlen=200)
        self.candado = threading.RLock()
        self.cadena = Cadena(contexto)
        self.espera = {}                  # id -> tx lista para minarse (mempool)
        self.propuestas = {}              # id -> acción crítica a falta de cofirma
        self.vistas = collections.OrderedDict()   # ids ya procesados
        self.minar_auto = True
        self.minar_una_vez = False
        self.detenido = False
        self.hay_trabajo = threading.Event()
        self.sk_vigilante = None
        self.ruta_cadena = Path(base) / "datos" / nombre / "cadena.json"
        self._cargar_cadena()
        pares = {n: d for n, d in red_config.items() if n != nombre}
        self.red = Red(nombre, red_config[nombre][1], pares, contexto["id_red"],
                       self._hola, self._al_mensaje, self._al_conectar, self.avisar,
                       escuchar_en)

    # ------------------------------------------------------------ utilidades

    def avisar(self, texto):
        linea = time.strftime("%H:%M:%S ") + texto
        self.bitacora.append(linea)
        self._avisar(linea)

    def _cargar_cadena(self):
        """Al arrancar se valida TODA la copia local antes de usarla."""
        try:
            cuantos = self.cadena.cargar(self.ruta_cadena)
            self.avisar(f"[cadena] {cuantos} bloques cargados y verificados del archivo local")
        except ValueError as error:
            apartado = self.ruta_cadena.with_name(f"cadena.alterada.{int(time.time())}.json")
            self.ruta_cadena.replace(apartado)
            self.cadena = Cadena(self.contexto)
            self.avisar(f"[cadena] ARCHIVO LOCAL RECHAZADO: {error}")
            self.avisar(f"[cadena] se apartó como {apartado.name}; se pedirá la cadena a los pares")

    def _recordar(self, ident):
        self.vistas[ident] = True
        if len(self.vistas) > 20000:
            self.vistas.popitem(last=False)

    # ------------------------------------------------------------ arranque

    def iniciar(self):
        self.red.iniciar()
        threading.Thread(target=self._ciclo_minado, daemon=True).start()
        threading.Thread(target=self._ciclo_anuncio, daemon=True).start()

    def detener(self):
        self.detenido = True
        self.hay_trabajo.set()
        self.red.detener()

    # ------------------------------------------------------------ transacciones

    def recibir_tx(self, tx, origen=None):
        """Valida una transacción y, si pasa, la guarda en espera y la difunde.

        Devuelve (aceptada, motivo).
        """
        with self.candado:
            try:
                estado_firmas = bloques.verificar_tx(tx, self.contexto, permitir_parcial=True)
                ident = bloques.id_tx(tx)
                if tx["t"] > time.time() + bloques.TOLERANCIA_RELOJ:
                    raise ValueError("La transacción viene del futuro")
                if estado_firmas == "parcial":
                    if ident in self.propuestas or ident in self.vistas:
                        return False, "Propuesta repetida: ya se había recibido"
                    if len(self.propuestas) >= MAX_ESPERA:
                        raise ValueError("Demasiadas propuestas en espera")
                    self.propuestas[ident] = tx
                    self.avisar(f"[propuesta] {tx['tipo']} {tx['concesion']} espera la firma "
                                f"del Auditor (id {ident[:10]})")
                    self.red.difundir({"tipo": "propuesta", "tx": tx}, excepto=origen)
                    return True, "propuesta en espera de la firma del Auditor"
                if ident in self.espera or ident in self.vistas:
                    # Repetición exacta: no se procesa dos veces. Sólo se avisa
                    # si vino de un cliente (entre nodos es eco normal del chisme).
                    if origen is None or origen.cliente:
                        self.avisar(f"[RECHAZADA] transacción repetida {ident[:10]}… (ya se recibió)")
                    return False, "Transacción repetida: ya se había recibido"
                if tx["nonce"] in self.cadena.estado()["nonces"].get(tx["emisor"], ()):
                    raise ValueError("Nonce ya usado: transacción repetida")
                if time.time() - tx["t"] > self.contexto["vigencia_tx"]:
                    raise ValueError("Transacción vencida")
                if len(self.espera) >= MAX_ESPERA:
                    raise ValueError("Demasiadas transacciones en espera")
            except ValueError as error:
                quien = nombre_de(self.contexto, tx.get("emisor", "")) if isinstance(tx, dict) else "?"
                self.avisar(f"[RECHAZADA] transacción de {quien}: {error}")
                return False, str(error)
            self.espera[ident] = tx
            self.propuestas.pop(ident, None)
            self._recordar(ident)
            self.red.difundir({"tipo": "tx", "tx": tx}, excepto=origen)
            self.hay_trabajo.set()
            return True, "aceptada; en espera de entrar a un bloque"

    def cofirmar(self, prefijo, sk_auditor):
        """El Auditor agrega su firma a una propuesta (acción crítica)."""
        with self.candado:
            candidatas = [i for i in self.propuestas if i.startswith(prefijo)]
            if len(candidatas) != 1:
                raise ValueError("No hay exactamente una propuesta con ese identificador")
            tx = bloques.cofirmar_tx(self.propuestas[candidatas[0]], sk_auditor)
        return self.recibir_tx(tx)

    # ------------------------------------------------------------ minado

    def _armar_bloque(self):
        """Elige de la espera las transacciones que cumplen las reglas."""
        padre = self.cadena.bloque_punta()
        estado = copy.deepcopy(self.cadena.estado())
        ahora = max(int(time.time()), padre["t"])
        elegidas, descartadas = [], []
        orden = sorted(self.espera.items(), key=lambda par: (par[1]["t"], par[1]["nonce"], par[0]))
        for ident, tx in orden:
            if len(elegidas) >= self.contexto["max_tx_bloque"]:
                break
            prueba = copy.deepcopy(estado)
            try:
                reglas.aplicar_tx(prueba, tx, self.contexto, [], ahora)
            except ValueError as error:
                descartadas.append((ident, tx, str(error)))
                continue
            estado = prueba
            elegidas.append(tx)
        for ident, tx, motivo in descartadas:
            del self.espera[ident]
            self.avisar(f"[DESCARTADA] {tx['tipo']} de {nombre_de(self.contexto, tx['emisor'])}: {motivo}")
        if not elegidas:
            return None
        return {
            "idx": padre["idx"] + 1,
            "t": ahora,
            "hash_anterior": padre["hash"],
            "raiz_merkle": cripto.raiz_merkle([bloques.id_tx(tx) for tx in elegidas]),
            "objetivo": bloques.objetivo_hex(self.contexto),
            "nonce": 0,
            "minero": self.publica,
            "firma": "",
            "txs": elegidas,
        }

    def _ciclo_minado(self):
        while not self.detenido:
            plantilla = None
            with self.candado:
                if (self.minar_auto or self.minar_una_vez) and self.espera:
                    plantilla = self._armar_bloque()
            if plantilla is None:
                self.hay_trabajo.wait(0.5)
                self.hay_trabajo.clear()
                continue
            padre = plantilla["hash_anterior"]
            # Si llega un bloque de otro nodo, la punta cambia y se abandona.
            encontrado = minado.minar(
                plantilla, self.contexto["objetivo"],
                lambda: self.detenido or self.cadena.punta != padre)
            if encontrado is None:
                continue
            plantilla["nonce"], plantilla["hash"] = encontrado
            plantilla["firma"] = cripto.firmar(self.sk, bytes.fromhex(plantilla["hash"]))
            self.minar_una_vez = False
            self._aceptar_bloque(plantilla)

    # ------------------------------------------------------------ bloques

    def _aceptar_bloque(self, bloque, origen=None, anunciar=True):
        """Valida un bloque (propio o ajeno) y actualiza cadena y espera."""
        with self.candado:
            punta_vieja = self.cadena.punta
            try:
                resultado = self.cadena.agregar(bloque)
            except ValueError as error:
                de = origen.nombre if origen else "minado propio"
                self.avisar(f"[BLOQUE RECHAZADO] de {de}: {error}")
                return "invalido"
            if resultado == "huerfano":
                if origen is not None:
                    self._pedir_cadena(origen)
                return resultado
            if resultado == "duplicado":
                return resultado
            minero = nombre_de(self.contexto, bloque["minero"])
            if resultado == "rama":
                self.avisar(f"[BIFURCACIÓN] bloque {bloque['idx']} de {minero} guardado en una "
                            "rama alterna (no supera el trabajo de la cadena principal)")
                return resultado

            # Nueva punta. Ancestro común entre la cadena vieja y la nueva.
            nueva = {b["hash"] for b in self.cadena.principal()}
            comun = punta_vieja
            abandonados = []
            while comun not in nueva:
                abandonados.append(self.cadena.bloques[comun])
                comun = self.cadena.bloques[comun]["hash_anterior"]
            nuevos = []
            h = bloque["hash"]
            while h != comun:
                nuevos.append(self.cadena.bloques[h])
                h = self.cadena.bloques[h]["hash_anterior"]
            nuevos.reverse()
            # Lo de la rama abandonada vuelve a la espera; lo confirmado sale.
            for viejo in abandonados:
                for tx in viejo["txs"]:
                    self.espera[bloques.id_tx(tx)] = tx
            for nuevo in nuevos:
                for tx in nuevo["txs"]:
                    ident = bloques.id_tx(tx)
                    self.espera.pop(ident, None)
                    self.propuestas.pop(ident, None)
                    self._recordar(ident)
            if abandonados:
                self.avisar(f"[REORGANIZACIÓN] se adoptó la cadena con más trabajo: se dejan "
                            f"{len(abandonados)} bloque(s) propios y se adoptan {len(nuevos)}")
            self.cadena.guardar(self.ruta_cadena)
            for nuevo in nuevos:
                self.avisar(f"[bloque {nuevo['idx']}] {nuevo['hash'][:12]}… minado por "
                            f"{nombre_de(self.contexto, nuevo['minero'])}, "
                            f"{len(nuevo['txs'])} transacción(es)")
                for aviso in self.cadena.avisos[nuevo["hash"]]:
                    self.avisar(f"    {aviso['nivel']} {aviso['concesion']}: {aviso['texto']}")
            if self.espera:
                self.hay_trabajo.set()
        if anunciar:
            self.red.difundir({"tipo": "inv", "hash": bloque["hash"]}, excepto=origen)
        return resultado

    # ------------------------------------------------------------ red

    def _hola(self):
        return {"tipo": "hola", "red": self.contexto["id_red"], "nombre": self.nombre,
                "altura": self.cadena.altura(), "punta": self.cadena.punta}

    def _pedir_cadena(self, conexion):
        with self.candado:
            localizador = self.cadena.localizador()
        conexion.enviar({"tipo": "pedir_cadena", "localizador": localizador})

    def _al_conectar(self, conexion, hola):
        """Al conectar con un par: ponerse al día y compartir lo pendiente."""
        with self.candado:
            desconocida = hola.get("punta") not in self.cadena.bloques
            pendientes = list(self.espera.values())
            propuestas = list(self.propuestas.values())
        if desconocida:
            self._pedir_cadena(conexion)
        for tx in pendientes:
            conexion.enviar({"tipo": "tx", "tx": tx})
        for tx in propuestas:
            conexion.enviar({"tipo": "propuesta", "tx": tx})

    def _ciclo_anuncio(self):
        """Cada pocos segundos anuncia la punta: así un nodo atrasado se entera."""
        while not self.detenido:
            time.sleep(SEGUNDOS_ANUNCIO)
            self.red.difundir({"tipo": "punta", "hash": self.cadena.punta})
            self._vigilar_heartbeat()
            self._olvidar_propuestas_vencidas()

    def _olvidar_propuestas_vencidas(self):
        limite = time.time() - self.contexto["vigencia_tx"]
        with self.candado:
            for ident in [i for i, tx in self.propuestas.items() if tx["t"] < limite]:
                tx = self.propuestas.pop(ident)
                self.avisar(f"[propuesta] {tx['tipo']} {ident[:10]} venció sin la firma del Auditor")

    def _al_mensaje(self, conexion, mensaje):
        tipo = mensaje.get("tipo")
        if tipo in ("tx", "propuesta"):
            aceptada, motivo = self.recibir_tx(mensaje.get("tx"), origen=conexion)
            if conexion.cliente:
                tx = mensaje.get("tx")
                ident = bloques.id_tx(tx) if aceptada else ""
                conexion.enviar({"tipo": "resultado", "aceptada": aceptada,
                                 "motivo": motivo, "id": ident})
        elif tipo == "pedir_estado":
            conexion.enviar({"tipo": "estado", "estado": self.resumen()})
        elif conexion.cliente:
            conexion.enviar({"tipo": "error", "motivo": "mensaje no permitido a clientes"})
        elif tipo in ("inv", "punta"):
            h = mensaje.get("hash")
            with self.candado:
                falta = isinstance(h, str) and h not in self.cadena.bloques
            if falta:
                if tipo == "inv":
                    conexion.enviar({"tipo": "pedir", "hash": h})
                else:
                    self._pedir_cadena(conexion)
        elif tipo == "pedir":
            with self.candado:
                h = mensaje.get("hash")
                bloque = self.cadena.bloques.get(h) if isinstance(h, str) else None
            if bloque is not None and bloque["idx"] > 0:
                conexion.enviar({"tipo": "bloque", "bloque": bloque})
        elif tipo == "bloque":
            self._aceptar_bloque(mensaje.get("bloque"), origen=conexion)
        elif tipo == "pedir_cadena":
            with self.candado:
                lote = self.cadena.despues_de(mensaje.get("localizador"), LOTE_SINCRONIZACION)
            conexion.enviar({"tipo": "cadena", "bloques": lote})
        elif tipo == "cadena":
            lote = mensaje.get("bloques")
            if not isinstance(lote, list):
                return
            altura_previa = self.cadena.altura()
            for bloque in lote:
                if self._aceptar_bloque(bloque, origen=None, anunciar=False) == "invalido":
                    self.avisar(f"[sincronización] {conexion.nombre} envió un bloque inválido; "
                                "se ignora el resto")
                    return
            if self.cadena.altura() > altura_previa:
                self.avisar(f"[sincronización] al día con {conexion.nombre}: "
                            f"altura {self.cadena.altura()}")
                self.red.difundir({"tipo": "punta", "hash": self.cadena.punta}, excepto=conexion)
            if len(lote) == LOTE_SINCRONIZACION:
                self._pedir_cadena(conexion)

    # ------------------------------------------------------------ vigilancia

    def activar_vigilancia(self, sk_auditor):
        """El nodo del Auditor reporta la falta de heartbeat de los sensores.

        Un sensor sin energía no puede firmar su propia desconexión; por eso
        la reporta el Auditor, y la cadena comprueba que el latido sí falta.
        """
        ficha = self.contexto["autorizados"].get(cripto.publica_hex(sk_auditor))
        if ficha is None or ficha["rol"] != "auditor":
            raise ValueError("Esa llave no es de un Auditor autorizado")
        self.sk_vigilante = sk_auditor

    def _vigilar_heartbeat(self):
        if self.sk_vigilante is None:
            return
        ahora = int(time.time())
        margen = self.contexto["intervalo_heartbeat"] + SEGUNDOS_ANUNCIO
        with self.candado:
            pendientes = {tx["concesion"] for tx in self.espera.values()
                          if tx["tipo"] == "DesconexionSospechosa"}
            atrasadas = [(ident, c["ultimo_heartbeat"])
                         for ident, c in self.cadena.estado()["concesiones"].items()
                         if not c["desconexion_reportada"] and ident not in pendientes
                         and ahora - c["ultimo_heartbeat"] > margen]
        for ident, ultimo in atrasadas:
            tx = bloques.crear_tx(self.contexto, "DesconexionSospechosa", ident,
                                  {"ultimo_heartbeat": ultimo}, self.sk_vigilante)
            self.recibir_tx(tx)

    # ------------------------------------------------------------ resumen

    def resumen(self):
        """Fotografía del nodo para la consola, la página web y el simulador."""
        with self.candado:
            principal = self.cadena.principal()
            estado = self.cadena.estado()
            ultimos = [{
                "idx": b["idx"], "hash": b["hash"], "t": b["t"],
                "minero": nombre_de(self.contexto, b["minero"]), "txs": len(b["txs"]),
            } for b in reversed(principal[-8:])]
            return {
                "nodo": self.nombre,
                "altura": self.cadena.altura(),
                "punta": self.cadena.punta,
                "pares": self.red.nombres_conectados(),
                "aislado": self.red.aislado,
                "minado_automatico": self.minar_auto,
                "en_espera": len(self.espera),
                "propuestas": [{"id": i, "tipo": tx["tipo"], "concesion": tx["concesion"],
                                "datos": tx["datos"]} for i, tx in self.propuestas.items()],
                "concesiones": {ident: reglas.resumen_concesion(c)
                                for ident, c in estado["concesiones"].items()},
                "documentos": list(estado["documentos"]),
                "avisos": self.cadena.avisos_recientes(15),
                "bloques": ultimos,
            }
