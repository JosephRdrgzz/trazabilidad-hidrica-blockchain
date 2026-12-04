"""Red entre nodos: sockets TCP con un mensaje JSON por línea.

Qué responde: ¿cómo se hablan las tres computadoras sin un servidor central?

Todos los nodos ejecutan este mismo código: cada uno ESCUCHA en su puerto y
además INTENTA CONECTARSE con los demás de config/red.json, reintentando cada
pocos segundos. Si un nodo se apaga, los otros dos siguen conectados entre sí.

Saludo con reto y firma: al conectarse, cada nodo manda un número aleatorio
(reto) y el otro lo devuelve firmado con su llave de nodo. Así nadie en la red
local puede hacerse pasar por «joseph» sólo diciendo su nombre: tiene que
demostrar que posee la llave que el génesis asocia a ese nodo.

Sólo se usa la biblioteca estándar (socket, threading, queue, json).
"""

import json
import os
import queue
import secrets
import socket
import threading

MAX_LINEA = 8 * 1024 * 1024       # tamaño máximo de un mensaje ya identificado
MAX_LINEA_SALUDO = 4096           # antes de identificarse sólo cabe un saludo
SEGUNDOS_SALUDO = 10              # plazo para presentarse
SEGUNDOS_REINTENTO = 3
SEGUNDOS_CONEXION = 3             # plazo para abrir la conexión con un par
MAX_COLA_SALIDA = 20000           # mensajes pendientes de envío por conexión
MAX_CONEXIONES = 64


class Conexion:
    """Un socket abierto con otro nodo (o con un cliente, p. ej. el simulador).

    Los envíos NO bloquean: `enviar` deja el mensaje en una cola y un hilo
    propio lo escribe en el socket. Así un par lento o malicioso que no lee no
    puede congelar al nodo.
    """

    def __init__(self, sock, saliente):
        self.sock = sock
        try:
            self.remoto = sock.getpeername()[0]     # dirección IP del otro extremo
        except (OSError, IndexError):
            self.remoto = ""
        self.saliente = saliente          # True si YO inicié la conexión
        self.nombre = None                # se fija cuando el saludo es válido
        self.cliente = False
        self.candidato = None             # nombre que dice ser (aún sin probar)
        self.publica = None
        self.hola = None
        self.mi_reto = secrets.token_hex(16)
        self.archivo = sock.makefile("rb")
        self.salida = queue.Queue(maxsize=MAX_COLA_SALIDA)
        self.cerrada = False
        threading.Thread(target=self._escribir, daemon=True).start()

    def enviar(self, mensaje):
        """Encola un mensaje. Devuelve False si la conexión ya no sirve."""
        if self.cerrada:
            return False
        datos = (json.dumps(mensaje, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            self.salida.put_nowait(datos)
            return True
        except queue.Full:                # el otro lado no está leyendo
            self.cerrar()
            return False

    def _escribir(self):
        while True:
            datos = self.salida.get()
            if datos is None or self.cerrada:
                return
            try:
                self.sock.sendall(datos)
            except OSError:
                self.cerrar()
                return

    def leer(self, maximo=MAX_LINEA):
        """Siguiente mensaje (diccionario) o None si la conexión terminó."""
        try:
            linea = self.archivo.readline(maximo + 1)
            if not linea or len(linea) > maximo or not linea.endswith(b"\n"):
                return None
            mensaje = json.loads(linea.decode("utf-8"))
            return mensaje if isinstance(mensaje, dict) else None
        except (OSError, ValueError, UnicodeDecodeError, RecursionError):
            return None

    def cerrar(self):
        if self.cerrada:
            return
        self.cerrada = True
        try:
            self.salida.put_nowait(None)      # despierta al hilo escritor
        except queue.Full:
            pass
        for cierre in (lambda: self.sock.shutdown(socket.SHUT_RDWR), self.sock.close,
                       self.archivo.close):
            try:
                cierre()
            except OSError:
                pass


def motivo_de_conexion(error):
    """Explica en español por qué no se pudo abrir la conexión con un par."""
    if isinstance(error, ConnectionRefusedError):
        return "esa computadora responde, pero su nodo no está escuchando (¿está apagado?)"
    if isinstance(error, (socket.timeout, TimeoutError)):
        # En Windows un puerto cerrado tarda unos 2 s en contestar «rechazado»,
        # así que un nodo apagado también puede verse como falta de respuesta.
        return ("no responde: su nodo está apagado, la IP de red.json no es la de hoy, "
                "están en redes distintas o su firewall bloquea el puerto")
    if isinstance(error, socket.gaierror):
        return "la dirección de red.json no es válida"
    return f"no se pudo ({error})"


class Red:
    def __init__(self, nombre, puerto, pares, id_red, llaves_de_pares, firmar,
                 verificar, datos_hola, al_mensaje, al_conectar, avisar,
                 escuchar_en="0.0.0.0"):
        self.nombre = nombre
        self.puerto = puerto
        self.pares = dict(pares)              # {nombre: (host, puerto)} sin mí
        self.id_red = id_red
        self.llaves_de_pares = llaves_de_pares    # {nombre: llave pública del génesis}
        self.firmar = firmar                  # función(bytes) -> firma con mi llave de nodo
        self.verificar = verificar            # función(publica, bytes, firma) -> bool
        self.datos_hola = datos_hola          # función() -> datos extra de mi saludo
        self.al_mensaje = al_mensaje          # función(conexion, mensaje)
        self.al_conectar = al_conectar        # función(conexion, hola)
        self.avisar = avisar
        self.escuchar_en = escuchar_en
        self.conexiones = {}                  # nombre -> Conexion (sólo nodos probados)
        self.abiertas = 0                     # sockets entrantes vivos
        self.candado = threading.Lock()
        self.aislado = False
        self.detenido = False
        self.despertar = threading.Event()
        self.servidor = None
        self.fallos = {}                      # nombre -> último motivo avisado de no conectar

    # ------------------------------------------------------------ arranque

    def iniciar(self):
        self.servidor = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name == "nt":
            # En Windows SO_REUSEADDR dejaría que dos procesos escucharan en
            # el mismo puerto sin error; se pide uso exclusivo.
            self.servidor.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            self.servidor.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.servidor.bind((self.escuchar_en, self.puerto))
        self.servidor.listen(16)
        if self.pares:
            self.avisar("[red] pares de red.json: " + ", ".join(
                f"{nombre} en {host}:{puerto}" for nombre, (host, puerto) in self.pares.items()))
        threading.Thread(target=self._aceptar, daemon=True).start()
        threading.Thread(target=self._conectar_siempre, daemon=True).start()

    def detener(self):
        self.detenido = True
        self.despertar.set()
        # En Linux, cerrar un socket que otro hilo tiene en accept() no lo
        # despierta ni libera el puerto; shutdown sí. En macOS y Windows
        # shutdown puede fallar sobre un socket que escucha: basta el close.
        try:
            self.servidor.shutdown(socket.SHUT_RDWR)
        except (OSError, AttributeError):
            pass
        try:
            self.servidor.close()
        except (OSError, AttributeError):
            pass
        self._cerrar_todas()

    def _cerrar_todas(self):
        with self.candado:
            abiertas = list(self.conexiones.values())
        for conexion in abiertas:
            conexion.cerrar()

    def aislar(self, valor):
        """Simula que este nodo pierde la red (para demostrar bifurcaciones)."""
        self.aislado = valor
        if valor:
            self._cerrar_todas()
        else:
            self.despertar.set()

    # ------------------------------------------------------------ hilos

    def _aceptar(self):
        while not self.detenido:
            try:
                sock, _direccion = self.servidor.accept()
            except OSError:
                return
            with self.candado:
                lleno = self.abiertas >= MAX_CONEXIONES
                if not lleno and not self.aislado:
                    self.abiertas += 1
            if self.aislado or lleno:
                sock.close()
                continue
            self._atender(Conexion(sock, saliente=False))

    def _conectar_siempre(self):
        while not self.detenido:
            if not self.aislado:
                for nombre, (host, puerto) in self.pares.items():
                    with self.candado:
                        ya = nombre in self.conexiones
                    if ya:
                        self.fallos.pop(nombre, None)
                    if ya or self.detenido:
                        continue
                    try:
                        sock = socket.create_connection((host, puerto), timeout=SEGUNDOS_CONEXION)
                    except OSError as error:
                        # Se avisa una sola vez por par, no en cada reintento; el
                        # aviso vuelve a salir si se conecta y se pierde de nuevo.
                        motivo = motivo_de_conexion(error)
                        if nombre not in self.fallos:
                            self.fallos[nombre] = motivo
                            self.avisar(f"[red] sin conexión con {nombre} ({host}:{puerto}): "
                                        f"{motivo}; se reintenta cada {SEGUNDOS_REINTENTO} s")
                        continue
                    conexion = Conexion(sock, saliente=True)
                    conexion.enviar(self._hola(conexion))
                    self._atender(conexion)
            self.despertar.wait(SEGUNDOS_REINTENTO)
            self.despertar.clear()

    def _atender(self, conexion):
        try:
            conexion.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            conexion.sock.settimeout(SEGUNDOS_SALUDO)     # plazo para presentarse
        except OSError:
            pass
        threading.Thread(target=self._leer, args=(conexion,), daemon=True).start()

    def _leer(self, conexion):
        try:
            while not self.detenido and not conexion.cerrada:
                identificada = conexion.nombre is not None
                mensaje = conexion.leer(MAX_LINEA if identificada else MAX_LINEA_SALUDO)
                if mensaje is None:
                    break
                tipo = mensaje.get("tipo")
                if identificada:
                    self.al_mensaje(conexion, mensaje)
                elif tipo == "hola" and conexion.candidato is None:
                    if not self._saludo(conexion, mensaje):
                        break
                elif tipo == "prueba" and conexion.candidato is not None:
                    if not self._registrar(conexion, mensaje):
                        break
                else:
                    break                      # debe presentarse primero
        except Exception as error:      # un mensaje raro no debe tumbar al nodo
            self.avisar(f"[red] error al atender a {conexion.nombre}: {error!r}; se cierra")
        finally:
            conexion.cerrar()
            with self.candado:
                if not conexion.saliente:
                    self.abiertas -= 1
                registrada = self.conexiones.get(conexion.nombre) is conexion
                if registrada:
                    del self.conexiones[conexion.nombre]
            if registrada and not self.detenido:
                self.avisar(f"[red] se desconectó {conexion.nombre}")

    # ------------------------------------------------------------ saludo

    def _hola(self, conexion):
        hola = {"tipo": "hola", "red": self.id_red, "nombre": self.nombre,
                "reto": conexion.mi_reto}
        hola.update(self.datos_hola())
        return hola

    def _texto_reto(self, nombre, reto):
        """Lo que firma el nodo `nombre` para responder a un reto."""
        return f"agua-saludo|{self.id_red}|{nombre}|{reto}".encode("utf-8")

    def _saludo(self, conexion, hola):
        """Primer paso: revisar el «hola». Devuelve False si hay que cerrar."""
        if hola.get("red") != self.id_red:
            self.avisar("[red] se rechazó una conexión de otra red (génesis distinto)")
            return False
        nombre, reto = hola.get("nombre"), hola.get("reto")
        if not isinstance(nombre, str) or not 1 <= len(nombre) <= 40:
            return False
        if hola.get("cliente") is True:
            # Los clientes (simulador) no se autentican: sólo pueden entregar
            # transacciones, que ya van firmadas, y consultar el estado.
            conexion.nombre = f"cliente:{nombre}"
            conexion.cliente = True
            conexion.sock.settimeout(None)
            return True
        if nombre not in self.pares or self.aislado:
            return False
        if not isinstance(reto, str) or not 16 <= len(reto) <= 64:
            return False
        conexion.candidato = nombre
        conexion.hola = hola
        if not conexion.saliente:
            conexion.enviar(self._hola(conexion))
        conexion.enviar({"tipo": "prueba",
                         "firma": self.firmar(self._texto_reto(self.nombre, reto))})
        return True

    def _registrar(self, conexion, prueba):
        """Segundo paso: el otro lado demuestra que tiene la llave de ese nodo."""
        nombre = conexion.candidato
        publica = self.llaves_de_pares.get(nombre)
        firma = prueba.get("firma")
        if publica is None or not isinstance(firma, str) or not self.verificar(
                publica, self._texto_reto(nombre, conexion.mi_reto), firma):
            self.avisar(f"[red] se rechazó a alguien que decía ser «{nombre}» sin poder probarlo")
            return False
        # Si los dos nos conectamos a la vez quedan dos sockets: se conserva
        # el que inició el nodo de nombre «menor», y ambos lados deciden igual.
        iniciador = self.nombre if conexion.saliente else nombre
        with self.candado:
            existente = self.conexiones.get(nombre)
            if self.aislado or (existente is not None
                                and iniciador != min(self.nombre, nombre)):
                return False
            conexion.nombre = nombre
            self.conexiones[nombre] = conexion
        conexion.sock.settimeout(None)
        if existente is not None:
            existente.cerrar()
        self.avisar(f"[red] conectado con {nombre}")
        self.al_conectar(conexion, conexion.hola)
        return True

    # ------------------------------------------------------------ envío

    def difundir(self, mensaje, excepto=None):
        with self.candado:
            destinos = [c for c in self.conexiones.values() if c is not excepto]
        for conexion in destinos:
            conexion.enviar(mensaje)

    def nombres_conectados(self):
        with self.candado:
            return sorted(self.conexiones)


class Cliente:
    """Conexión sencilla de pregunta y respuesta con un nodo (la usa el simulador)."""

    def __init__(self, host, puerto, id_red, nombre):
        sock = socket.create_connection((host, puerto), timeout=5)
        sock.settimeout(30)
        self.conexion = Conexion(sock, saliente=True)
        self.conexion.enviar({"tipo": "hola", "red": id_red, "nombre": nombre,
                              "cliente": True})

    def pedir(self, mensaje):
        """Envía un mensaje y espera la respuesta. ConnectionError si se cortó."""
        if not self.conexion.enviar(mensaje):
            raise ConnectionError("No se pudo enviar al nodo")
        respuesta = self.conexion.leer()
        if respuesta is None:
            raise ConnectionError("El nodo no respondió (cerró la conexión o tardó demasiado)")
        return respuesta

    def cerrar(self):
        self.conexion.cerrar()
