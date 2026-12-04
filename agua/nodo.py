"""El nodo: une cadena, transacciones en espera, minado y red.

Qué responde: ¿qué hace cada computadora cuando recibe una transacción o un
bloque, y cómo se pone al día si estuvo apagada?

Los tres nodos ejecutan exactamente esta lógica; ninguno es servidor central.

Mensajes entre nodos (p2p_blockchain_matematicas.pdf §12.1):
  hola / prueba / punta  presentarse (con reto firmado) y anunciar la punta
  tx / propuesta         difundir una transacción (completa o a falta de cofirma)
  inv / pedir / bloque   anunciar un bloque, pedirlo, enviarlo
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
from .config import cargar_json, guardar_json, nombre_de
from .red import Red

LOTE_SINCRONIZACION = 50
MAX_ESPERA = 5000                 # máximo de transacciones en espera
SEGUNDOS_ANUNCIO = 5


class Nodo:
    def __init__(self, base, nombre, sk_nodo, contexto, red_config,
                 avisar=print, escuchar_en="0.0.0.0"):
        if nombre not in red_config:
            raise ValueError(f"El nodo «{nombre}» no está en config/red.json")
        self.publica = cripto.publica_hex(sk_nodo)
        ficha = contexto["autorizados"].get(self.publica)
        if ficha is None or ficha["rol"] != "nodo" or ficha["nombre"] != f"nodo-{nombre}":
            raise ValueError(f"La llave no corresponde a «nodo-{nombre}» en el génesis")
        self.nombre = nombre
        self.sk = sk_nodo
        self.contexto = contexto
        self._avisar = avisar
        self.candado = threading.RLock()
        self.cadena = Cadena(contexto)
        self.espera = {}                  # id -> tx lista para minarse (mempool)
        self.propuestas = {}              # id -> acción crítica a falta de cofirma
        self.vistas = collections.OrderedDict()   # ids ya procesados
        self.minar_auto = True
        self.minar_una_vez = False
        self.ultimo_aviso_reescritura = 0.0
        self.detenido = False
        self.hay_trabajo = threading.Event()
        self.sk_vigilante = None
        self.ultimo_nonce = 0
        self.info_pares = {}              # nombre -> (altura, punta) que anunció cada par
        self.ruta_cadena = Path(base) / "datos" / nombre / "cadena.json"
        self.ruta_reinicio = self.ruta_cadena.with_name("reinicio.json")
        self.reinicio = None              # (modo demo) último reinicio firmado que se aplicó
        self._cargar_reinicio()
        self._cargar_cadena()
        pares = {n: d for n, d in red_config.items() if n != nombre}
        # Llave pública que el génesis asocia a cada par: «nodo-<nombre>».
        llaves_de_pares = {
            f["nombre"][len("nodo-"):]: publica
            for publica, f in contexto["autorizados"].items()
            if f["rol"] == "nodo" and f["nombre"].startswith("nodo-")}
        self.red = Red(nombre, red_config[nombre][1], pares, contexto["id_red"],
                       llaves_de_pares, lambda datos: cripto.firmar(self.sk, datos),
                       cripto.verificar_firma,
                       lambda: {"punta": self.cadena.punta, "altura": self.cadena.altura(),
                                "reinicio": self.reinicio},
                       self._al_mensaje, self._al_conectar, self.avisar, escuchar_en)

    # ------------------------------------------------------------ utilidades

    def avisar(self, texto):
        try:
            self._avisar(time.strftime("%H:%M:%S ") + texto)
        except (OSError, ValueError, UnicodeError):
            pass                    # la consola no debe poder tumbar a un hilo del nodo

    def _cargar_cadena(self):
        """Al arrancar se valida TODA la copia local antes de usarla."""
        try:
            cuantos = self.cadena.cargar(self.ruta_cadena)
            self.avisar(f"[cadena] {cuantos} bloques cargados y verificados del archivo local")
        except ValueError as error:
            apartado = self.ruta_cadena.with_name(f"cadena.alterada.{int(time.time())}.json")
            self.ruta_cadena.replace(apartado)
            desde = self.cadena.desde
            self.cadena = Cadena(self.contexto)
            self.cadena.desde = desde
            self.avisar(f"[cadena] ARCHIVO LOCAL RECHAZADO: {error}")
            self.avisar(f"[cadena] se apartó como {apartado.name}; se pedirá la cadena a los pares")

    # ------------------------------------------------------------ reinicio (sólo demo)
    # En una red de demostración (génesis con "modo_demo": true) cualquier nodo
    # puede pedir «volver al génesis». El aviso va firmado por un nodo
    # autorizado y lleva una marca de tiempo: todos borran su cadena y dejan de
    # aceptar bloques anteriores a esa marca, de modo que un nodo que estuvo
    # apagado no puede «revivir» la cadena vieja. En una red real no existe.

    def _texto_reinicio(self, marca):
        return f"agua-reinicio|{self.contexto['id_red']}|{marca}".encode("utf-8")

    def _reinicio_valido(self, aviso):
        """True si el aviso está bien formado y firmado por un nodo autorizado."""
        if not self.contexto["modo_demo"] or not isinstance(aviso, dict):
            return False
        marca, firmante, firma = aviso.get("marca"), aviso.get("firmante"), aviso.get("firma")
        ficha = self.contexto["autorizados"].get(firmante) if isinstance(firmante, str) else None
        return (type(marca) is int and 0 < marca <= time.time() + reglas.TOLERANCIA_RELOJ
                and ficha is not None and ficha["rol"] == "nodo" and isinstance(firma, str)
                and cripto.verificar_firma(firmante, self._texto_reinicio(marca), firma))

    def _cargar_reinicio(self):
        """Al arrancar: recuerda el último reinicio para no aceptar bloques viejos."""
        if not self.ruta_reinicio.exists():
            return
        try:
            aviso = cargar_json(self.ruta_reinicio)
        except (OSError, ValueError):
            aviso = None
        if self._reinicio_valido(aviso):
            self.reinicio = {k: aviso[k] for k in ("marca", "firmante", "firma")}
            self.cadena.desde = aviso["marca"]

    def reiniciar_cadena(self):
        """Pide a toda la red de demostración volver al bloque génesis."""
        if not self.contexto["modo_demo"]:
            raise ValueError("Esta red no es de demostración: la cadena no se puede reiniciar")
        with self.candado:
            previa = self.reinicio["marca"] if self.reinicio else 0
            marca = max(int(time.time()), self.cadena.bloque_punta()["t"] + 1, previa + 1)
        aviso = {"marca": marca, "firmante": self.publica,
                 "firma": cripto.firmar(self.sk, self._texto_reinicio(marca))}
        self.aplicar_reinicio(aviso)

    def aplicar_reinicio(self, aviso, origen=None):
        """Aplica un reinicio firmado (propio o recibido) y lo difunde."""
        if not self._reinicio_valido(aviso):
            return False
        with self.candado:
            if self.reinicio and aviso["marca"] <= self.reinicio["marca"]:
                return False                      # ya lo aplicamos (o es más viejo)
            self.reinicio = {k: aviso[k] for k in ("marca", "firmante", "firma")}
            self.cadena = Cadena(self.contexto)
            self.cadena.desde = aviso["marca"]
            self.espera.clear()
            self.propuestas.clear()
            self.vistas.clear()
            self.info_pares.clear()
            try:
                self.ruta_cadena.unlink(missing_ok=True)
                guardar_json(self.ruta_reinicio, self.reinicio)
            except OSError as error:
                self.avisar(f"[ERROR] no se pudo actualizar el disco tras el reinicio: {error}")
            self.avisar(f"[REINICIO DE DEMO] cadena de vuelta al génesis, pedido por "
                        f"{nombre_de(self.contexto, aviso['firmante'])}")
        self.red.difundir(dict(self.reinicio, tipo="reinicio"), excepto=origen)
        return True

    def _recordar(self, ident):
        self.vistas[ident] = True
        if len(self.vistas) > 20000:
            self.vistas.popitem(last=False)

    def nonce(self):
        """Nonce nuevo para las transacciones que crea este proceso."""
        with self.candado:
            self.ultimo_nonce = bloques.nonce_nuevo(self.ultimo_nonce)
            return self.ultimo_nonce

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
        de_cliente = origen is None or origen.cliente
        with self.candado:
            try:
                bloques.validar_forma_tx(tx)
                ident = bloques.id_tx(tx)
                if ident in self.espera or ident in self.vistas:
                    # Repetición exacta: no se procesa dos veces ni se vuelve a
                    # verificar la firma. Entre nodos es eco normal del chisme.
                    if de_cliente:
                        self.avisar(f"[RECHAZADA] transacción repetida {ident[:10]}… (ya se recibió)")
                    return False, "Transacción repetida: ya se había recibido"
                estado_firmas = bloques.verificar_tx(tx, self.contexto, permitir_parcial=True)
                # Los mismos controles valen para propuestas y transacciones completas.
                if tx["t"] > time.time() + reglas.TOLERANCIA_RELOJ:
                    raise ValueError("La transacción viene del futuro")
                if tx["t"] < self.cadena.desde:
                    raise ValueError("La transacción es anterior al último reinicio de la demo")
                if time.time() - tx["t"] > self.contexto["vigencia_tx"]:
                    raise ValueError("Transacción vencida")
                if tx["nonce"] in self.cadena.estado()["nonces"].get(tx["emisor"], ()):
                    raise ValueError("Nonce ya usado: transacción repetida")
                if any(otra["emisor"] == tx["emisor"] and otra["nonce"] == tx["nonce"]
                       for otra in self.espera.values()):
                    raise ValueError("Nonce ya usado por otra transacción en espera")
                if estado_firmas == "parcial":
                    if ident in self.propuestas:
                        return False, "Propuesta repetida: ya se había recibido"
                    if len(self.propuestas) >= MAX_ESPERA:
                        raise ValueError("Demasiadas propuestas en espera")
                    self.propuestas[ident] = tx
                    self.avisar(f"[propuesta] {tx['tipo']} {tx['concesion']} espera la firma "
                                f"del Auditor (id {ident[:10]})")
                    resultado = (True, "propuesta en espera de la firma del Auditor")
                    mensaje = {"tipo": "propuesta", "tx": tx}
                else:
                    if len(self.espera) >= MAX_ESPERA:
                        raise ValueError("Demasiadas transacciones en espera")
                    self.espera[ident] = tx
                    self.propuestas.pop(ident, None)
                    self._recordar(ident)
                    self.hay_trabajo.set()
                    resultado = (True, "aceptada; en espera de entrar a un bloque")
                    mensaje = {"tipo": "tx", "tx": tx}
            except ValueError as error:
                quien = nombre_de(self.contexto, tx.get("emisor")) if isinstance(tx, dict) else "?"
                self.avisar(f"[RECHAZADA] transacción de {quien}: {error}")
                return False, str(error)
        self.red.difundir(mensaje, excepto=origen)
        return resultado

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
        ahora = max(int(time.time()), padre["t"], self.cadena.desde)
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
            try:
                self._minar_un_bloque()
            except Exception as error:      # el hilo de minado no debe morir en silencio
                self.avisar(f"[ERROR] en el minado: {error!r}; se reintenta")
                time.sleep(1)

    def _minar_un_bloque(self):
        plantilla = None
        with self.candado:
            if (self.minar_auto or self.minar_una_vez) and self.espera:
                plantilla = self._armar_bloque()
            if plantilla is None:
                self.minar_una_vez = False       # no hay nada que minar: no queda armado
        if plantilla is None:
            self.hay_trabajo.wait(0.5)
            self.hay_trabajo.clear()
            return
        padre = plantilla["hash_anterior"]
        # Si llega un bloque de otro nodo, la punta cambia y se abandona.
        encontrado = minado.minar(
            plantilla, self.contexto["objetivo"],
            lambda: self.detenido or self.cadena.punta != padre)
        if encontrado is None:
            return
        plantilla["nonce"], plantilla["hash"] = encontrado
        plantilla["firma"] = cripto.firmar(self.sk, bytes.fromhex(plantilla["hash"]))
        self.minar_una_vez = False
        self._aceptar_bloque(plantilla)

    # ------------------------------------------------------------ bloques

    def _aceptar_bloque(self, bloque, origen=None, anunciar=True, de="minado propio"):
        """Valida un bloque (propio o ajeno) y actualiza cadena y espera."""
        if origen is not None:
            de = origen.nombre
        pedir_a = None
        with self.candado:
            punta_vieja = self.cadena.punta
            try:
                resultado = self.cadena.agregar(bloque)
            except ValueError as error:
                self.avisar(f"[BLOQUE RECHAZADO] de {de}: {error}")
                return "invalido"
            if resultado == "duplicado":
                return resultado
            if resultado == "huerfano":
                pedir_a = origen
            elif resultado == "rama":
                self.avisar(f"[BIFURCACIÓN] bloque {bloque['idx']} de "
                            f"{nombre_de(self.contexto, bloque['minero'])} guardado en una "
                            "rama alterna (no supera el trabajo de la cadena principal)")
            elif resultado == "reescritura":
                self._avisar_reescritura(bloque)
            else:
                self._nueva_punta(bloque, punta_vieja)
        # La red se usa fuera del candado del nodo.
        if pedir_a is not None:
            self._pedir_cadena(pedir_a)
        elif resultado == "punta" and anunciar:
            self.red.difundir(self._anuncio("inv"), excepto=origen)
        return resultado

    def _avisar_reescritura(self, bloque):
        """Llegó una rama que obligaría a deshacer historia firme: se ignora y se avisa.

        Una rama así trae muchos bloques; el aviso sale a lo más cada 30 s.
        """
        if time.time() - self.ultimo_aviso_reescritura < 30:
            return
        self.ultimo_aviso_reescritura = time.time()
        detalle = self.cadena.reescritura
        self.avisar(f"[REESCRITURA RECHAZADA] {nombre_de(self.contexto, bloque['minero'])} "
                    f"propone una rama con más trabajo que obligaría a deshacer "
                    f"{detalle['bloques']} bloque(s) desde el #{detalle['desde']}, aceptados "
                    f"hace más de {detalle['edad'] // 60} min. Esa historia ya es firme: se "
                    "conserva la cadena actual.")
        self.avisar("    Si ESTE nodo es el que estuvo aislado mucho tiempo, ciérralo, borra "
                    f"su carpeta de datos ({self.ruta_cadena.parent}) y arráncalo de nuevo.")

    def _nueva_punta(self, bloque, punta_vieja):
        """La cadena principal cambió: actualiza la espera y guarda en disco."""
        # Ancestro común entre la cadena vieja y la nueva.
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
        try:
            self.cadena.guardar(self.ruta_cadena)
        except OSError as error:
            # El bloque ya está en memoria; se volverá a intentar con el siguiente.
            self.avisar(f"[ERROR] no se pudo guardar la cadena en disco: {error}")
        for nuevo in nuevos:
            self.avisar(f"[bloque {nuevo['idx']}] {nuevo['hash'][:12]}… minado por "
                        f"{nombre_de(self.contexto, nuevo['minero'])}, "
                        f"{len(nuevo['txs'])} transacción(es)")
            for aviso in self.cadena.avisos[nuevo["hash"]]:
                self.avisar(f"    {aviso['nivel']} {aviso['concesion']}: {aviso['texto']}")
        if self.espera:
            self.hay_trabajo.set()

    # ------------------------------------------------------------ red

    def _anuncio(self, tipo):
        """Mensaje «inv» o «punta»: mi último bloque y mi altura."""
        with self.candado:
            return {"tipo": tipo, "hash": self.cadena.punta, "altura": self.cadena.altura()}

    def _anotar_par(self, nombre, altura, punta):
        """Recuerda la altura que anunció un par (para el explorador)."""
        if type(altura) is int and isinstance(punta, str) and 0 <= altura < 2 ** 53:
            self.info_pares[nombre] = (altura, punta[:64])

    def _pedir_cadena(self, conexion, desde=None):
        """Pide los bloques que faltan. `desde`: último bloque ya recibido."""
        with self.candado:
            localizador = self.cadena.localizador()
        if desde is not None:
            localizador.insert(0, desde)
        conexion.enviar({"tipo": "pedir_cadena", "localizador": localizador})

    def _al_conectar(self, conexion, hola):
        """Al conectar con un par: ponerse al día y compartir lo pendiente."""
        # Si el par ya vio un reinicio de demo más reciente, se aplica primero.
        self.aplicar_reinicio(hola.get("reinicio"), origen=None)
        punta = hola.get("punta")
        self._anotar_par(conexion.nombre, hola.get("altura"), punta)
        with self.candado:
            desconocida = isinstance(punta, str) and punta not in self.cadena.bloques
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
            try:
                self.red.difundir(self._anuncio("punta"))
                self._vigilar_heartbeat()
                self._olvidar_vencidas()
            except Exception as error:      # este hilo tampoco debe morir en silencio
                self.avisar(f"[ERROR] en el ciclo de anuncio: {error!r}")

    def _olvidar_vencidas(self):
        """Quita de la espera y de las propuestas lo que ya pasó su vigencia."""
        limite = time.time() - self.contexto["vigencia_tx"]
        with self.candado:
            for ident in [i for i, tx in self.propuestas.items() if tx["t"] < limite]:
                tx = self.propuestas.pop(ident)
                self._recordar(ident)
                self.avisar(f"[propuesta] {tx['tipo']} {ident[:10]} venció sin la firma del Auditor")
            for ident in [i for i, tx in self.espera.items() if tx["t"] < limite]:
                del self.espera[ident]

    def _al_mensaje(self, conexion, mensaje):
        tipo = mensaje.get("tipo")
        if tipo in ("tx", "propuesta"):
            tx = mensaje.get("tx")
            aceptada, motivo = self.recibir_tx(tx, origen=conexion)
            if conexion.cliente:
                conexion.enviar({"tipo": "resultado", "aceptada": aceptada, "motivo": motivo,
                                 "id": bloques.id_tx(tx) if aceptada else ""})
        elif tipo == "pedir_estado":
            conexion.enviar({"tipo": "estado", "estado": self.resumen()})
        elif tipo == "pedir_propuesta":
            # El panel del Auditor necesita la transacción completa para cofirmarla.
            ident = mensaje.get("id")
            with self.candado:
                tx = self.propuestas.get(ident) if isinstance(ident, str) else None
            conexion.enviar({"tipo": "propuesta", "tx": tx})
        elif tipo == "reiniciar" and conexion.cliente:
            # Sólo desde esta misma computadora (el panel local) y sólo en modo demo.
            try:
                if conexion.remoto not in ("127.0.0.1", "::1"):
                    raise ValueError("El reinicio sólo se acepta desde esta computadora")
                self.reiniciar_cadena()
                conexion.enviar({"tipo": "resultado", "aceptada": True,
                                 "motivo": "cadena reiniciada en toda la red de demostración"})
            except ValueError as error:
                conexion.enviar({"tipo": "resultado", "aceptada": False, "motivo": str(error)})
        elif conexion.cliente:
            conexion.enviar({"tipo": "error", "motivo": "mensaje no permitido a clientes"})
        elif tipo == "reinicio":
            self.aplicar_reinicio(mensaje, origen=conexion)
        elif tipo in ("inv", "punta"):
            h = mensaje.get("hash")
            self._anotar_par(conexion.nombre, mensaje.get("altura"), h)
            with self.candado:
                falta = isinstance(h, str) and h not in self.cadena.bloques
            if falta:
                if tipo == "inv":
                    conexion.enviar({"tipo": "pedir", "hash": h})
                else:
                    self._pedir_cadena(conexion)
        elif tipo == "pedir":
            h = mensaje.get("hash")
            with self.candado:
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
            self._recibir_lote(conexion, mensaje.get("bloques"))

    def _recibir_lote(self, conexion, lote):
        """Bloques que pedimos para ponernos al día."""
        if not isinstance(lote, list) or not lote:
            return
        with self.candado:
            punta_previa = self.cadena.punta
        for bloque in lote:
            if self._aceptar_bloque(bloque, anunciar=False, de=conexion.nombre) == "invalido":
                self.avisar(f"[sincronización] {conexion.nombre} envió un bloque inválido; "
                            "se ignora el resto")
                return
        with self.candado:
            punta, altura = self.cadena.punta, self.cadena.altura()
        if punta != punta_previa:
            self.avisar(f"[sincronización] al día con {conexion.nombre}: altura {altura}")
            self.red.difundir(self._anuncio("punta"), excepto=conexion)
        # Si el lote vino lleno puede haber más: se pide lo que sigue al último
        # bloque recibido. Cada petición avanza sobre la cadena del par, así
        # que termina sola; no depende de si el lote traía bloques nuevos (una
        # petición anterior pudo perderse al cerrarse una conexión duplicada).
        # Nunca se repite la misma petición dos veces seguidas al mismo par.
        ultimo = lote[-1].get("hash") if isinstance(lote[-1], dict) else None
        with self.candado:
            conocido = isinstance(ultimo, str) and ultimo in self.cadena.bloques
        if (len(lote) == LOTE_SINCRONIZACION and conocido
                and ultimo != getattr(conexion, "ultimo_pedido", None)):
            conexion.ultimo_pedido = ultimo
            self._pedir_cadena(conexion, desde=ultimo)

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
                                  {"ultimo_heartbeat": ultimo}, self.sk_vigilante,
                                  nonce=self.nonce())
            self.recibir_tx(tx)

    # ------------------------------------------------------------ resumen

    def _detalle_pares(self):
        """Pares conectados con la altura y la punta que anunciaron."""
        detalle = []
        for nombre in self.red.nombres_conectados():
            altura, punta = self.info_pares.get(nombre, (None, ""))
            detalle.append({"nombre": nombre, "altura": altura, "punta": punta,
                            "misma_punta": punta == self.cadena.punta})
        return detalle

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
                "pares_detalle": self._detalle_pares(),
                "aislado": self.red.aislado,
                "minado_automatico": self.minar_auto,
                "modo_demo": self.contexto["modo_demo"],
                "en_espera": len(self.espera),
                "propuestas": [{"id": i, "tipo": tx["tipo"], "concesion": tx["concesion"],
                                "datos": tx["datos"]} for i, tx in self.propuestas.items()],
                "concesiones": {ident: reglas.resumen_concesion(c)
                                for ident, c in estado["concesiones"].items()},
                "documentos": list(estado["documentos"]),
                "avisos": self.cadena.avisos_recientes(15, principal),
                "bloques": ultimos,
            }
