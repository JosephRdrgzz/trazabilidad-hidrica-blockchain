"""Red entre nodos: sockets TCP con un mensaje JSON por línea.

Qué responde: ¿cómo se hablan las tres computadoras sin un servidor central?

Todos los nodos ejecutan este mismo código: cada uno ESCUCHA en su puerto y
además INTENTA CONECTARSE con los demás de config/red.json, reintentando cada
pocos segundos. Si un nodo se apaga, los otros dos siguen conectados entre sí.

Sólo se usa la biblioteca estándar (socket, threading, json).
"""

import json
import socket
import threading

MAX_LINEA = 8 * 1024 * 1024       # tamaño máximo de un mensaje
SEGUNDOS_REINTENTO = 3


class Conexion:
    """Un socket abierto con otro nodo (o con un cliente, p. ej. el simulador)."""

    def __init__(self, sock, saliente):
        self.sock = sock
        self.saliente = saliente          # True si YO inicié la conexión
        self.nombre = None                # se conoce al recibir su «hola»
        self.cliente = False
        self.archivo = sock.makefile("rb")
        self.candado = threading.Lock()
        self.cerrada = False

    def enviar(self, mensaje):
        datos = (json.dumps(mensaje, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            with self.candado:
                self.sock.sendall(datos)
            return True
        except OSError:
            self.cerrar()
            return False

    def leer(self):
        """Siguiente mensaje (diccionario) o None si la conexión terminó."""
        try:
            linea = self.archivo.readline(MAX_LINEA + 1)
            if not linea or len(linea) > MAX_LINEA or not linea.endswith(b"\n"):
                return None
            mensaje = json.loads(linea.decode("utf-8"))
            return mensaje if isinstance(mensaje, dict) else None
        except (OSError, ValueError, UnicodeDecodeError):
            return None

    def cerrar(self):
        self.cerrada = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


class Red:
    def __init__(self, nombre, puerto, pares, id_red, crear_hola, al_mensaje,
                 al_conectar, avisar, escuchar_en="0.0.0.0"):
        self.nombre = nombre
        self.puerto = puerto
        self.pares = dict(pares)              # {nombre: (host, puerto)} sin mí
        self.id_red = id_red
        self.crear_hola = crear_hola          # función que arma mi «hola»
        self.al_mensaje = al_mensaje          # función(conexion, mensaje)
        self.al_conectar = al_conectar        # función(conexion)
        self.avisar = avisar
        self.escuchar_en = escuchar_en
        self.conexiones = {}                  # nombre -> Conexion (sólo nodos)
        self.candado = threading.Lock()
        self.aislado = False
        self.detenido = False
        self.despertar = threading.Event()
        self.servidor = None

    # ------------------------------------------------------------ arranque

    def iniciar(self):
        self.servidor = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.servidor.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.servidor.bind((self.escuchar_en, self.puerto))
        self.servidor.listen(16)
        threading.Thread(target=self._aceptar, daemon=True).start()
        threading.Thread(target=self._conectar_siempre, daemon=True).start()

    def detener(self):
        self.detenido = True
        self.despertar.set()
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
            if self.aislado:
                sock.close()
                continue
            self._atender(Conexion(sock, saliente=False))

    def _conectar_siempre(self):
        while not self.detenido:
            if not self.aislado:
                for nombre, (host, puerto) in self.pares.items():
                    with self.candado:
                        ya = nombre in self.conexiones
                    if ya or self.detenido:
                        continue
                    try:
                        sock = socket.create_connection((host, puerto), timeout=2)
                        sock.settimeout(None)
                    except OSError:
                        continue
                    conexion = Conexion(sock, saliente=True)
                    conexion.enviar(self.crear_hola())
                    self._atender(conexion)
            self.despertar.wait(SEGUNDOS_REINTENTO)
            self.despertar.clear()

    def _atender(self, conexion):
        try:
            conexion.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except OSError:
            pass
        threading.Thread(target=self._leer, args=(conexion,), daemon=True).start()

    def _leer(self, conexion):
        try:
            while not self.detenido and not conexion.cerrada:
                mensaje = conexion.leer()
                if mensaje is None:
                    break
                if mensaje.get("tipo") == "hola":
                    if not self._registrar(conexion, mensaje):
                        break
                elif conexion.nombre is None:
                    break                      # debe presentarse primero
                else:
                    self.al_mensaje(conexion, mensaje)
        except Exception as error:      # un mensaje raro no debe tumbar al nodo
            self.avisar(f"[red] mensaje inválido de {conexion.nombre}: {error!r}; se cierra")
        finally:
            conexion.cerrar()
            with self.candado:
                registrada = self.conexiones.get(conexion.nombre) is conexion
                if registrada:
                    del self.conexiones[conexion.nombre]
            if registrada and not self.detenido:
                self.avisar(f"[red] se desconectó {conexion.nombre}")

    def _registrar(self, conexion, hola):
        """Procesa el saludo. Devuelve False si hay que cerrar la conexión."""
        if conexion.nombre is not None:
            return True                         # saludo repetido: se ignora
        if hola.get("red") != self.id_red:
            self.avisar("[red] se rechazó una conexión de otra red (génesis distinto)")
            return False
        nombre = hola.get("nombre")
        if not isinstance(nombre, str) or not 1 <= len(nombre) <= 40:
            return False
        if hola.get("cliente") is True:
            conexion.nombre = f"cliente:{nombre}"
            conexion.cliente = True
            return True
        if nombre not in self.pares or self.aislado:
            return False
        conexion.nombre = nombre
        if not conexion.saliente:
            conexion.enviar(self.crear_hola())
        # Si los dos nos conectamos a la vez quedan dos sockets: se conserva
        # el que inició el nodo de nombre «menor», y ambos lados deciden igual.
        iniciador = self.nombre if conexion.saliente else nombre
        with self.candado:
            existente = self.conexiones.get(nombre)
            if existente is not None and iniciador != min(self.nombre, nombre):
                return False
            self.conexiones[nombre] = conexion
        if existente is not None:
            existente.cerrar()
        self.avisar(f"[red] conectado con {nombre}")
        self.al_conectar(conexion, hola)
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
            raise ConnectionError("El nodo cerró la conexión")
        return respuesta

    def cerrar(self):
        self.conexion.cerrar()
