"""Simulador de la válvula y sus cuatro sensores IoT.

Qué responde: ¿de dónde salen las transacciones del sistema?

Es la ÚNICA fuente de entradas, igual para los tres integrantes. Cada sensor
es una identidad con su propia llave y firma lo que reporta:
  1. sensor de válvula      -> ValvulaAbierta / ValvulaCerrada
  2. caudalímetro           -> ConsumoRegistrado (litros)
  3. anti-sabotaje          -> SabotajeDetectado (carcasa o magnético)
  4. energía / heartbeat    -> Heartbeat periódico
El simulador se conecta por TCP al nodo local y le entrega cada transacción.

Tiempo simulado: cada «tick» (unos segundos reales) representa varios minutos
de extracción, para que una cuota se pueda agotar durante la demostración.

Aleatoriedad: las LECTURAS llevan un ruido de ±5 % generado con una semilla
fija (así los escenarios se repiten igual). Eso no es criptografía: las llaves
y las firmas nunca dependen de esa semilla.
"""

import random
import threading
import time

from . import bloques, cripto

SENSORES = ("sensor_valvula", "sensor_caudal", "sensor_sabotaje", "sensor_energia")
TICKS_ENTRE_HEARTBEATS = 4      # tope; con un intervalo corto (demo) el latido es más seguido
ESCENARIOS = ("normal", "agotar-cuota", "sabotaje", "iman-oculto", "desconexion", "tx-alterada")


class Simulador:
    def __init__(self, contexto, cliente, llaves_sensores, concesion, semilla=2026,
                 caudal_maximo_lpm=3000, minutos_por_tick=120, segundos_por_tick=2.0,
                 avisar=print):
        faltan = [rol for rol in SENSORES if rol not in llaves_sensores]
        if faltan:
            raise ValueError(f"Faltan llaves de sensores: {', '.join(faltan)}")
        self.contexto = contexto
        self.cliente = cliente
        self.llaves = llaves_sensores
        self.concesion = concesion
        self.azar = random.Random(semilla)        # sólo para el ruido de las lecturas
        self.caudal_maximo_lpm = caudal_maximo_lpm
        self.minutos_por_tick = minutos_por_tick
        self.segundos_por_tick = segundos_por_tick
        self.avisar = avisar
        self.candado = threading.Lock()
        # Estado físico simulado
        self.apertura = 0             # 0 a 100 %
        self.energia = True
        self.acumulado_l = 0
        self.ticks = 0
        self.ultimo_nonce = 0
        self.tick_automatico = False
        self.detenido = False
        # Al menos dos latidos por intervalo de vigilancia, para que un bloque
        # lento no parezca una desconexión.
        self.ticks_entre_heartbeats = max(1, min(
            TICKS_ENTRE_HEARTBEATS, int(contexto["intervalo_heartbeat"] / (2.5 * segundos_por_tick))))
        # Con la energía cortada el medidor mecánico sigue contando: esto es lo
        # extraído sin reportar, que se entrega de golpe al volver la luz.
        self.pendiente_l = 0
        self.apertura_reportada = 0         # lo último que el sensor de válvula logró reportar
        self.llenado, self.t_llenado = None, 0.0    # último «llenar» (contra el doble clic)
        # Lo que «se vería» en el equipo físico (lo usa el tablero visual)
        self.lpm_actual = 0                 # caudal instantáneo
        self.carcasa_abierta = False
        self.iman_cerca = False
        self.ultimo_latido = 0.0            # hora del último heartbeat emitido
        self.bypass_hasta = 0.0             # mientras dure, corre agua por el desvío
        self.al_enviar = None               # función(rol, tx, respuesta) opcional

    # ------------------------------------------------------------ envío

    def _enviar_tx(self, tx, descripcion):
        respuesta = self.cliente.pedir({"tipo": "tx", "tx": tx})
        marca = "ok      " if respuesta.get("aceptada") else "RECHAZO "
        self.avisar(f"  {marca} {descripcion} -> {respuesta.get('motivo')}")
        return respuesta

    def reportar(self, rol, tipo, datos):
        """Un sensor firma una lectura y la entrega al nodo."""
        with self.candado:
            if not self.energia:
                self.avisar(f"  (sin energía: {tipo} no se pudo reportar)")
                return None
            tx = self._firmar(rol, tipo, datos)
            respuesta = self._enviar_tx(tx, f"{tipo} {datos if datos else ''}")
            if tipo == "Heartbeat":
                self.ultimo_latido = time.time()
            elif tipo == "ValvulaAbierta":
                self.apertura_reportada = datos["apertura"]
            elif tipo == "ValvulaCerrada":
                self.apertura_reportada = 0
            if self.al_enviar is not None:
                self.al_enviar(rol, tx, respuesta)
            return respuesta

    def _firmar(self, rol, tipo, datos):
        """Transacción firmada por el sensor `rol`, con un nonce nuevo."""
        self.ultimo_nonce = bloques.nonce_nuevo(self.ultimo_nonce)
        return bloques.crear_tx(self.contexto, tipo, self.concesion, datos,
                                self.llaves[rol], nonce=self.ultimo_nonce)

    # ------------------------------------------------------------ acciones manuales

    def abrir(self, porcentaje):
        if not 1 <= porcentaje <= 100:
            raise ValueError("La apertura va de 1 a 100")
        self.apertura = porcentaje
        return self.reportar("sensor_valvula", "ValvulaAbierta", {"apertura": porcentaje})

    def cerrar(self):
        self.apertura = 0
        self.lpm_actual = 0
        return self.reportar("sensor_valvula", "ValvulaCerrada", {})

    def sabotaje(self, causa="carcasa"):
        if causa == "carcasa":
            self.carcasa_abierta = True
        elif causa == "magnetico":
            self.iman_cerca = True
        return self.reportar("sensor_sabotaje", "SabotajeDetectado", {"causa": causa})

    def quitar_sabotaje(self, causa="carcasa"):
        """Deshace el sabotaje FÍSICO: cierra la carcasa o retira el imán.

        No se firma ni se envía nada: quien quita el imán antes de una
        inspección no lo anuncia. Por eso la cadena no cambia: el
        `SabotajeDetectado` ya minado sigue ahí y la concesión sigue en
        ALERTA_INTEGRIDAD hasta que la Autoridad y el Auditor la reactiven.
        """
        if causa == "carcasa":
            self.carcasa_abierta = False
            self.avisar("  Carcasa cerrada (sólo el equipo físico; la cadena no cambia).")
        elif causa == "magnetico":
            self.iman_cerca = False
            self.avisar("  Imán retirado (sólo el equipo físico; la cadena no cambia).")
        else:
            raise ValueError("La causa es «carcasa» o «magnetico»")

    def reparar(self):
        """Vuelve a sellar la carcasa y retira el imán (sólo el equipo físico).

        La alerta en la cadena NO se borra con esto: la quita la Autoridad.
        """
        self.carcasa_abierta = False
        self.iman_cerca = False
        self.avisar("  Equipo físico reparado: carcasa sellada y sin imán.")

    def cortar_energia(self):
        self.energia = False
        self.lpm_actual = 0
        self.avisar("  Energía cortada: los sensores dejan de reportar (ni heartbeat).")

    def restaurar_energia(self):
        """Vuelve la luz: los sensores se ponen al día con lo que pasó a oscuras.

        El caudalímetro entrega de golpe lo que su contador mecánico acumuló
        sin poder reportar, y el sensor de válvula reenvía su posición si
        cambió. Si durante el apagón se abrió la válvula, ese caudal llega
        cuando la cadena todavía la tiene por cerrada: queda como alerta.
        """
        self.energia = True
        self.avisar("  Energía restaurada.")
        respuesta = self.reportar("sensor_energia", "Heartbeat", {"energia": True})
        if self.pendiente_l > 0:
            litros, self.pendiente_l = self.pendiente_l, 0
            self.avisar(f"  El caudalímetro reporta {litros / 1000:.1f} m³ extraídos sin energía:")
            self.reportar("sensor_caudal", "ConsumoRegistrado", {"litros": litros, "lpm": 0})
        if self.apertura != self.apertura_reportada:
            if self.apertura > 0:
                self.reportar("sensor_valvula", "ValvulaAbierta", {"apertura": self.apertura})
            else:
                self.reportar("sensor_valvula", "ValvulaCerrada", {})
        return respuesta

    def extraer(self, litros):
        """Extrae de golpe `litros`: abre, el caudalímetro los registra y cierra.

        Sirve para llegar rápido a un punto de la demostración. Si `litros`
        supera el saldo, la cadena anota la infracción por exceso de cuota.
        Si la válvula ya estaba abierta sólo se registra el consumo.
        """
        if litros < 1:
            raise ValueError("La cantidad debe ser de al menos 1 litro")
        if not self.energia:
            raise ValueError("Sin energía los sensores no pueden reportar la extracción")
        # Si estaba cerrada, el sensor de válvula firma la apertura y el cierre,
        # pero `self.apertura` no se toca: así el paso automático del tiempo no
        # cuela una lectura de más mientras dura esta extracción.
        estaba_cerrada = self.apertura == 0
        if estaba_cerrada:
            self.reportar("sensor_valvula", "ValvulaAbierta", {"apertura": 100})
        self.acumulado_l += litros
        respuesta = self.reportar("sensor_caudal", "ConsumoRegistrado",
                                  {"litros": litros, "lpm": self.caudal_maximo_lpm})
        if estaba_cerrada:
            self.reportar("sensor_valvula", "ValvulaCerrada", {})
        return respuesta

    def llenar(self):
        """Camino feliz: extrae exactamente el saldo que la cadena aún autoriza."""
        datos = self.estado_concesion()
        if datos is None:
            raise ValueError("La concesión aún no tiene cuota asignada")
        saldo_l = round(datos["saldo_m3"] * 1000)
        if saldo_l == 0:
            raise ValueError("La cuota ya está agotada: no queda saldo autorizado")
        # Dos clics seguidos: el saldo de la cadena no baja hasta que se mina
        # el bloque; repetir ahora extraería el doble y sería un exceso.
        if self.llenado == saldo_l and time.time() - self.t_llenado < 20:
            raise ValueError("La extracción anterior todavía no entra a un bloque; "
                             "espera unos segundos")
        respuesta = self.extraer(saldo_l)
        if respuesta and respuesta.get("aceptada"):
            self.llenado, self.t_llenado = saldo_l, time.time()
        return respuesta

    def bypass(self, litros=20000):
        """Toma clandestina: agua por un desvío mientras la válvula sigue cerrada.

        El caudalímetro (aguas abajo) sí la mide y lo reporta; como el sensor
        de válvula dice «cerrada», la cadena detecta la contradicción.
        """
        if self.apertura > 0:
            raise ValueError("Cierra primero la válvula: el bypass es agua que pasa "
                             "con la válvula cerrada")
        self.bypass_hasta = time.time() + 6
        self.acumulado_l += litros
        return self.fuga(litros)

    def reiniciar_fisico(self):
        """Deja el equipo simulado como nuevo (al reiniciar la cadena de demo)."""
        self.apertura = 0
        self.energia = True
        self.acumulado_l = 0
        self.lpm_actual = 0
        self.carcasa_abierta = False
        self.iman_cerca = False
        self.ultimo_latido = 0.0
        self.bypass_hasta = 0.0
        self.pendiente_l = 0
        self.apertura_reportada = 0
        self.llenado, self.t_llenado = None, 0.0

    def fuga(self, litros):
        """Caudal medido con la válvula cerrada: inconsistencia entre sensores."""
        return self.reportar("sensor_caudal", "ConsumoRegistrado",
                             {"litros": litros, "lpm": litros // max(1, self.minutos_por_tick)})

    # ------------------------------------------------------------ paso del tiempo

    def tick(self):
        """Avanza un paso de tiempo simulado."""
        self.ticks += 1
        if self.apertura > 0:
            ruido = self.azar.uniform(0.95, 1.05)
            lpm = int(self.caudal_maximo_lpm * self.apertura / 100 * ruido)
            litros = max(1, lpm * self.minutos_por_tick)
            self.acumulado_l += litros
            if self.energia:
                self.lpm_actual = lpm
                self.reportar("sensor_caudal", "ConsumoRegistrado", {"litros": litros, "lpm": lpm})
            else:
                self.pendiente_l += litros      # el agua corre, pero nadie lo reporta
        if self.ticks % self.ticks_entre_heartbeats == 0 and self.energia:
            # Antes de que exista la cuota no hay nada que vigilar: se evita
            # llenar la espera de latidos que la cadena descartaría.
            if self.estado_concesion() is not None:
                self.reportar("sensor_energia", "Heartbeat", {"energia": True})

    def avanzar(self, ticks):
        for _ in range(ticks):
            self.tick()
            time.sleep(self.segundos_por_tick)

    def ciclo_automatico(self):
        """Hilo del modo manual: el tiempo corre solo mientras se dan órdenes."""
        while not self.detenido:
            time.sleep(self.segundos_por_tick)
            if self.tick_automatico and not self.detenido:
                try:
                    self.tick()
                except (ConnectionError, ValueError) as error:
                    self.avisar(f"  El simulador se detuvo: {error}")
                    self.detenido = True

    # ------------------------------------------------------------ consulta

    def estado_concesion(self):
        with self.candado:
            respuesta = self.cliente.pedir({"tipo": "pedir_estado"})
        return respuesta.get("estado", {}).get("concesiones", {}).get(self.concesion)

    def mostrar_estado(self):
        datos = self.estado_concesion()
        caja = ("carcasa ABIERTA" if self.carcasa_abierta else
                "IMÁN junto al medidor" if self.iman_cerca else "caja sellada y sin imán")
        fisico = (f"válvula {self.apertura} %, energía {'sí' if self.energia else 'NO'}, {caja}, "
                  f"extraído según el caudalímetro {self.acumulado_l / 1000:.1f} m³")
        if datos is None:
            self.avisar(f"  Físico: {fisico}\n  En la cadena: la concesión aún no tiene cuota asignada")
        else:
            self.avisar(f"  Físico: {fisico}\n  En la cadena: {datos['estado']}, saldo "
                        f"{datos['saldo_m3']:.1f} de {datos['cuota_m3']:.0f} m³, "
                        f"infracciones {datos['infracciones']}, alertas {len(datos['alertas'])}")

    def _esperar_cuota(self):
        if self.estado_concesion() is None:
            raise ValueError("La concesión no tiene cuota. Primero la Autoridad debe "
                             "ejecutar «asignar-cuota» y el Auditor «cofirmar».")

    # ------------------------------------------------------------ escenarios

    def escenario(self, nombre):
        """Escenarios predefinidos y reproducibles (misma semilla, mismas lecturas)."""
        if nombre not in ESCENARIOS:
            raise ValueError(f"Escenarios disponibles: {', '.join(ESCENARIOS)}")
        self.avisar(f"== Escenario «{nombre}» ==")
        if nombre == "tx-alterada":
            self._escenario_alterada()
        else:
            self._esperar_cuota()
            if nombre == "normal":
                self.abrir(50)
                self.avanzar(5)
                self.cerrar()
                self.avanzar(1)
            elif nombre == "agotar-cuota":
                self.abrir(100)
                agotada = False
                for _ in range(120):
                    self.avanzar(1)
                    datos = self.estado_concesion()
                    if datos and datos["saldo_m3"] == 0:
                        agotada = True
                        break
                if agotada:
                    self.avisar("  La cuota llegó a 0; la válvula sigue abierta dos pasos más:")
                else:
                    self.avisar("  La cuota es demasiado grande para agotarla en este escenario "
                                "(asigna una menor, p. ej. 1000 m³); se continúa:")
                self.avanzar(2)
                self.cerrar()
                self.avanzar(1)
                self.avisar("  Intento de reabrir con la cuota agotada:")
                self.abrir(30)
                self.avanzar(1)
                self.cerrar()
            elif nombre == "sabotaje":
                self.abrir(40)
                self.avanzar(2)
                self.avisar("  Alguien acerca un imán al medidor:")
                self.sabotaje("magnetico")
                self.avanzar(1)
                self.avisar("  Alguien abre la carcasa sellada:")
                self.sabotaje("carcasa")
                self.cerrar()
            elif nombre == "iman-oculto":
                # La trampa: poner el imán, y quitarlo antes de la inspección.
                self.abrir(40)
                self.avanzar(2)
                self.avisar("  La empresa acerca un imán al medidor:")
                self.sabotaje("magnetico")
                self.avisar("  Se espera a que el sabotaje quede minado en un bloque...")
                for _ in range(30):
                    self.avanzar(1)
                    datos = self.estado_concesion()
                    if datos and datos["alertas"]:
                        break
                self.avisar("  Antes de la inspección, la empresa retira el imán:")
                self.quitar_sabotaje("magnetico")
                self.avanzar(1)
                self.cerrar()
                self.avisar("  El equipo quedó limpio, pero la cadena no olvida "
                            "(sólo Autoridad + Auditor pueden reactivar):")
            elif nombre == "desconexion":
                self.abrir(40)
                self.avanzar(2)
                self.cortar_energia()
                espera = self.contexto["intervalo_heartbeat"] + 15
                self.avisar(f"  Se esperan {espera} s sin heartbeat (el nodo del Auditor, con "
                            "«vigilar», debe reportar la desconexión)...")
                time.sleep(espera)
                self.restaurar_energia()
                self.cerrar()
        time.sleep(self.segundos_por_tick)
        self.avisar("== Fin del escenario ==")
        self.mostrar_estado()

    def _escenario_alterada(self):
        """Cuatro intentos que la cadena debe rechazar."""
        with self.candado:
            self.avisar("  1) Lectura alterada después de firmarla (100 000 L -> 1 L):")
            tx = self._firmar("sensor_caudal", "ConsumoRegistrado",
                              {"litros": 100000, "lpm": 3000})
            tx["datos"] = {"litros": 1, "lpm": 3000}
            self._enviar_tx(tx, "ConsumoRegistrado alterado")

            self.avisar("  2) Sensor pirata: llave que no está en el génesis:")
            intrusa = cripto.generar_llave()
            tx = bloques.crear_tx(self.contexto, "ValvulaCerrada", self.concesion, {}, intrusa)
            self._enviar_tx(tx, "ValvulaCerrada de un emisor desconocido")

            self.avisar("  3) El caudalímetro intenta asignarse cuota (firma válida, sin permiso):")
            tx = self._firmar("sensor_caudal", "AsignarCuota",
                              {"cuota_m3": 999999, "periodo": "trampa"})
            self._enviar_tx(tx, "AsignarCuota firmada por un sensor")

            self.avisar("  4) Repetición: se envía dos veces el mismo heartbeat firmado:")
            tx = self._firmar("sensor_energia", "Heartbeat", {"energia": True})
            self._enviar_tx(tx, "Heartbeat original")
            self._enviar_tx(tx, "Heartbeat repetido")


AYUDA = """Comandos del simulador:
  abrir N            abre la válvula al N % (1 a 100)
  cerrar             cierra la válvula
  sabotaje [carcasa|magnetico]
  quitar [carcasa|magnetico]   cierra la carcasa o retira el imán (la alerta en la cadena sigue)
  cortar             corta la energía (deja de haber heartbeat)
  restaurar          restaura la energía
  fuga LITROS        caudal con la válvula cerrada (inconsistencia)
  extraer M3         extrae de golpe esa cantidad (si supera el saldo: exceso de cuota)
  llenar             extrae exactamente el saldo que queda autorizado
  estado             estado físico y estado en la cadena
  escenario NOMBRE   normal | agotar-cuota | sabotaje | iman-oculto | desconexion | tx-alterada
  ayuda, salir"""


def consola(simulador):
    """Modo manual: el tiempo corre solo y se dan órdenes por teclado."""
    simulador.tick_automatico = True
    threading.Thread(target=simulador.ciclo_automatico, daemon=True).start()
    print(AYUDA)
    while not simulador.detenido:
        try:
            partes = input("simulador> ").split()
        except (EOFError, KeyboardInterrupt):
            break
        if not partes:
            continue
        orden, argumentos = partes[0].lower(), partes[1:]
        try:
            if orden == "abrir":
                simulador.abrir(int(argumentos[0]))
            elif orden == "cerrar":
                simulador.cerrar()
            elif orden == "sabotaje":
                simulador.sabotaje(argumentos[0] if argumentos else "carcasa")
            elif orden == "quitar":
                simulador.quitar_sabotaje(argumentos[0] if argumentos else "carcasa")
            elif orden == "cortar":
                simulador.cortar_energia()
            elif orden == "restaurar":
                simulador.restaurar_energia()
            elif orden == "fuga":
                simulador.fuga(int(argumentos[0]))
            elif orden == "extraer":
                simulador.extraer(int(argumentos[0]) * 1000)
            elif orden == "llenar":
                simulador.llenar()
            elif orden == "estado":
                simulador.mostrar_estado()
            elif orden == "escenario":
                simulador.tick_automatico = False
                try:
                    simulador.escenario(argumentos[0])
                finally:
                    simulador.tick_automatico = True
            elif orden == "ayuda":
                print(AYUDA)
            elif orden == "salir":
                break
            else:
                print("Comando desconocido. Escribe «ayuda».")
        except (ValueError, IndexError) as error:
            print(f"  No se pudo: {error if str(error) else 'falta un argumento'}")
        except ConnectionError as error:
            print(f"  Se perdió la conexión con el nodo: {error}")
            break
    simulador.detenido = True
