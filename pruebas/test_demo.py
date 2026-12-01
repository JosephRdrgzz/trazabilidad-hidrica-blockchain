"""Pruebas del modo demostración: reinicio de la cadena, calibración y mandos nuevos."""

import json
import re
import socket
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

from agua import bloques, minado, panel, reglas
from agua.cadena import Cadena

from .ayudas import CONCESION, SENSORES, crear_mundo, esperar, minar_bloque, puertos_libres, tx, tx_cuota
from .test_pantallas import pedir
from .test_red import RedDePrueba


class PruebasCalibracion(unittest.TestCase):
    def test_bits_segun_la_velocidad(self):
        self.assertEqual(minado.bits_recomendados(1_000_000, 3, 4), 24)      # 2^24 ≈ 16.7 M
        self.assertLess(minado.bits_recomendados(150_000, 3, 4), 24)         # laptop lenta: más fácil
        self.assertGreater(minado.bits_recomendados(8_000_000, 3, 4), 24)
        self.assertEqual(minado.bits_recomendados(0.001), 12)                # nunca menos de 12
        self.assertEqual(minado.bits_recomendados(1e15), 30)                 # ni más de 30
        self.assertGreater(minado.medir_hashes_por_segundo(0.1), 1000)


class PruebasBloquesViejos(unittest.TestCase):
    def test_no_valen_bloques_anteriores_al_reinicio(self):
        ctx, ll = crear_mundo(demo=True)
        from .ayudas import Reloj
        reloj = Reloj()
        cadena = Cadena(ctx)
        viejo = minar_bloque(ctx, ll, cadena.bloque_punta(), [tx_cuota(ctx, ll, reloj, 100)])
        cadena.desde = viejo["t"] + 1
        with self.assertRaisesRegex(ValueError, "anterior al último reinicio"):
            cadena.agregar(viejo)


class PruebasRedNormal(RedDePrueba):
    def test_una_red_real_no_se_puede_reiniciar(self):
        self.asignar_cuota()
        with self.assertRaisesRegex(ValueError, "no es de demostración"):
            self.nodos["joseph"].reiniciar_cadena()
        # Tampoco con un aviso firmado por un nodo autorizado, llegue como llegue.
        nodo = self.nodos["joseph"]
        marca = int(time.time())
        aviso = {"marca": marca, "firmante": nodo.publica,
                 "firma": __import__("agua.cripto").cripto.firmar(nodo.sk, nodo._texto_reinicio(marca))}
        self.assertFalse(self.nodos["pinto"].aplicar_reinicio(aviso))
        self.nodos["joseph"].red.difundir(dict(aviso, tipo="reinicio"))
        time.sleep(0.5)
        self.assertTrue(all(n.cadena.altura() == 1 for n in self.nodos.values()))
        self.assertFalse(self.nodos["joseph"].resumen()["modo_demo"])


class PruebasReinicio(RedDePrueba):
    demo = True

    def alturas(self):
        return [n.cadena.altura() for n in self.nodos.values()]

    def test_reinicio_llega_a_los_tres_nodos_y_se_puede_seguir(self):
        self.asignar_cuota()
        joseph = self.nodos["joseph"]
        joseph.minar_auto = False                    # deja algo en espera para ver que se limpia
        for nodo in self.nodos.values():
            nodo.minar_auto = False
        joseph.recibir_tx(tx(self.ctx, self.ll, self.reloj, "ValvulaAbierta", {"apertura": 9},
                             "sensor_valvula"))
        self.assertTrue(esperar(lambda: all(n.espera for n in self.nodos.values())))
        self.nodos["vazquez"].reiniciar_cadena()
        self.assertTrue(esperar(lambda: self.alturas() == [0, 0, 0]))
        for nombre, nodo in self.nodos.items():
            self.assertEqual((len(nodo.espera), len(nodo.propuestas)), (0, 0))
            self.assertEqual(nodo.cadena.estado()["concesiones"], {})
            self.assertFalse((self.carpeta / "datos" / nombre / "cadena.json").exists())
            self.assertIn("[REINICIO DE DEMO]", self.texto(nombre))
        # La red sigue sirviendo: se asigna otra cuota y se mina sobre el génesis.
        for nodo in self.nodos.values():
            nodo.minar_auto = True
        time.sleep(1.1)                              # las transacciones nuevas llevan fecha posterior al reinicio
        self.reloj.t = int(time.time())
        self.asignar_cuota(500)
        self.assertTrue(esperar(lambda: self.misma_punta(1)))
        self.assertEqual(self.nodos["pinto"].cadena.estado()["concesiones"][CONCESION]["cuota_l"], 500_000)

    def test_un_nodo_que_estaba_apagado_no_revive_la_cadena_vieja(self):
        self.asignar_cuota()
        self.assertTrue(esperar(self.sin_pendientes))
        self.nodos.pop("pinto").detener()            # se apaga con la cadena vieja en su disco
        self.assertTrue(esperar(lambda: all(len(n.red.nombres_conectados()) == 1
                                            for n in self.nodos.values())))
        self.nodos["joseph"].reiniciar_cadena()
        self.assertTrue(esperar(lambda: self.alturas() == [0, 0]))
        regresa = self.arrancar("pinto")
        self.assertIn("1 bloques cargados", self.texto("pinto"))
        self.assertTrue(esperar(lambda: regresa.cadena.altura() == 0
                                and "[REINICIO DE DEMO]" in self.texto("pinto")))
        time.sleep(1)
        self.assertEqual(self.alturas(), [0, 0, 0])      # nadie adoptó la cadena vieja
        # Y al reiniciar el proceso recuerda el reinicio (no acepta bloques viejos).
        self.nodos.pop("pinto").detener()
        otra_vez = self.arrancar("pinto")
        self.assertEqual(otra_vez.cadena.desde, self.nodos["joseph"].cadena.desde)
        self.assertGreater(otra_vez.cadena.desde, 0)

    def test_aviso_de_reinicio_falso_o_repetido_se_ignora(self):
        self.asignar_cuota()
        nodo = self.nodos["joseph"]
        marca = int(time.time())
        from agua import cripto
        de_sensor = {"marca": marca, "firmante": cripto.publica_hex(self.ll["sensor_caudal"]),
                     "firma": cripto.firmar(self.ll["sensor_caudal"], nodo._texto_reinicio(marca))}
        mal_firmado = {"marca": marca, "firmante": nodo.publica, "firma": "11" * 64}
        del_futuro = {"marca": marca + 10_000, "firmante": nodo.publica,
                      "firma": cripto.firmar(nodo.sk, nodo._texto_reinicio(marca + 10_000))}
        for aviso in (de_sensor, mal_firmado, del_futuro, None, "x", {"marca": "1"}):
            self.assertFalse(nodo.aplicar_reinicio(aviso))
        self.assertEqual(nodo.cadena.altura(), 1)
        nodo.reiniciar_cadena()
        self.assertFalse(nodo.aplicar_reinicio(nodo.reinicio))           # repetido

    def test_el_reinicio_por_red_solo_se_acepta_desde_la_misma_computadora(self):
        self.asignar_cuota()
        nodo = self.nodos["vazquez"]

        class ClienteLejano:
            cliente, nombre, remoto = True, "cliente:lejano", "192.168.1.50"

            def __init__(self):
                self.recibido = []

            def enviar(self, mensaje):
                self.recibido.append(mensaje)

        lejano = ClienteLejano()
        nodo._al_mensaje(lejano, {"tipo": "reiniciar"})
        self.assertFalse(lejano.recibido[0]["aceptada"])
        self.assertIn("desde esta computadora", lejano.recibido[0]["motivo"])
        self.assertEqual(nodo.cadena.altura(), 1)


class PruebasPanelDemo(RedDePrueba):
    demo = True
    intervalo_heartbeat = 2

    def setUp(self):
        super().setUp()
        self.puerto = puertos_libres(1)[0]
        self.tablero = panel.crear(
            self.ctx, "127.0.0.1", self.red["vazquez"][1], CONCESION,
            {rol: self.ll[rol] for rol in SENSORES}, self.ll["autoridad"], self.ll["auditor"],
            semilla=7, segundos_por_tick=0.3)
        self.tablero.margen_vigilancia = 3
        servidor = panel.iniciar(self.tablero, self.puerto)
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        self.addCleanup(setattr, self.tablero.simulador, "detenido", True)
        self.addCleanup(setattr, self.tablero, "detenido", True)
        self.addCleanup(self.tablero.cliente.cerrar)
        self.addCleanup(self.tablero.simulador.cliente.cerrar)
        self.url = f"http://127.0.0.1:{self.puerto}"

    def apretar(self, accion, **campos):
        codigo, cuerpo = pedir(self.url + "/accion", dict(
            campos, accion=accion, codigo=self.tablero.codigo, desde="tablero"))
        self.assertEqual((codigo, cuerpo), (200, "{}"))

    def api(self):
        return json.loads(pedir(self.url + "/api")[1])

    def concesion(self):
        return self.nodos["pinto"].cadena.estado()["concesiones"].get(CONCESION)

    def bitacora(self):
        return "\n".join(self.tablero.bitacora)

    def cuota_por_el_panel(self, m3):
        self.apretar("cuota", m3=str(m3))
        self.assertTrue(esperar(lambda: self.nodos["pinto"].propuestas))
        self.apretar("cofirmar", id=next(iter(self.nodos["pinto"].propuestas)))
        self.assertTrue(esperar(lambda: self.concesion() is not None))

    def test_tablero_con_nombres_y_ayudas(self):
        pagina = pedir(self.url + "/")[1]
        for texto in ("CONAGUA", "Autoridad Reguladora", "Coca-Cola", "Empresa Concesionaria",
                      "PROFEPA", "Auditor Ambiental", "Simulación concesiones agua",
                      "Manipular el sensor con un imán.", "Controles de demo",
                      "Reiniciar cadena (volver a Génesis)", "Imán en el medidor",
                      "Manipular lectura", "Corte de energía / desconexión",
                      "Llenar tanque (lo autorizado)", "Extraer cantidad", "Sellar título (PDF)",
                      "Verificar PDF", "Resultado del último botón", "Firma inválida",
                      "TANQUE COCA-COLA", "Escenario ficticio con fines académicos"):
            self.assertIn(texto, pagina)
        # Una frase corta por botón; la explicación completa está en el manual.
        pistas = re.findall(r'<div class="pista">(.*?)</div>', pagina)
        self.assertGreaterEqual(len(pistas), 10)
        self.assertTrue(all(len(p) <= 50 for p in pistas), pistas)
        # El encabezado ya no enlaza las otras vistas.
        self.assertNotIn('href="/clasico"', pagina)
        self.assertNotIn("abrir explorador de bloques", pagina)

    def test_logos_de_los_actores(self):
        import tempfile
        from pathlib import Path
        pagina = pedir(self.url + "/")[1]
        for nombre in panel.LOGOS:
            self.assertIn(f'src="/logos/{nombre}"', pagina)
        with tempfile.TemporaryDirectory() as carpeta:
            original, panel.CARPETA_LOGOS = panel.CARPETA_LOGOS, Path(carpeta)
            self.addCleanup(setattr, panel, "CARPETA_LOGOS", original)
            # Sin archivo: 404 y el tablero deja las iniciales.
            self.assertEqual(pedir(self.url + "/logos/profepa")[0], 404)
            (Path(carpeta) / "profepa.png").write_bytes(b"\x89PNG de prueba")
            with urllib.request.urlopen(self.url + "/logos/profepa", timeout=10) as respuesta:
                self.assertEqual(respuesta.headers["Content-Type"], "image/png")
                self.assertEqual(respuesta.read(), b"\x89PNG de prueba")
            # Sólo los tres nombres previstos: no sirve para leer otros archivos.
            (Path(carpeta) / "otro.png").write_bytes(b"x")
            for intento in ("otro", "../tablero.html", "profepa.png", "..%2Ftablero.html"):
                self.assertEqual(pedir(self.url + "/logos/" + intento)[0], 404)
        # El tablero sólo ofrece el imán; los otros sabotajes siguen en /clasico y la consola.
        for texto in ("abrir carcasa", "Bypass (flujo", "Dejar válvula abierta"):
            self.assertNotIn(texto, pagina)
        self.assertIn("Sabotaje: abrir carcasa", pedir(self.url + "/clasico")[1])
        self.assertTrue(self.api()["demo"])

    def subir(self, accion, nombre, contenido, codigo=None):
        """Sube un archivo al panel como lo hace el navegador (el cuerpo son sus bytes)."""
        consulta = urllib.parse.urlencode({"accion": accion, "nombre": nombre,
                                           "codigo": self.tablero.codigo if codigo is None else codigo})
        peticion = urllib.request.Request(f"{self.url}/documento?{consulta}", data=contenido)
        try:
            with urllib.request.urlopen(peticion, timeout=10) as respuesta:
                return respuesta.status
        except urllib.error.HTTPError as error:
            return error.code

    def test_sellar_y_verificar_un_pdf_subido_desde_el_navegador(self):
        from agua import cripto
        self.cuota_por_el_panel(10000)
        titulo = b"%PDF-1.4 titulo de concesion de prueba"
        self.assertEqual(self.subir("sellar", "C:\\Users\\yo\\titulo.pdf", titulo), 200)
        self.assertTrue(esperar(lambda: self.nodos["pinto"].cadena.estado()["documentos"]))
        documento = self.nodos["pinto"].cadena.estado()["documentos"][0]
        # A la cadena sólo van el nombre (sin la carpeta) y la huella.
        self.assertEqual((documento["nombre"], documento["sha256"]),
                         ("titulo.pdf", cripto.sha256_hex(titulo)))
        self.assertTrue(esperar(lambda: self.api()["cadena"]["documentos"]))
        # Verificar: el mismo archivo coincide; con un byte distinto, no.
        self.assertEqual(self.subir("verificar", "copia.pdf", titulo), 200)
        self.assertIn("«copia.pdf» ES el documento sellado", " ".join(self.api()["bitacora"]))
        self.assertEqual(self.subir("verificar", "trucado.pdf", titulo + b"!"), 200)
        self.assertIn("NO coincide", " ".join(self.api()["bitacora"]))
        # Errores: quedan a la vista en «Resultado del último botón».
        self.assertEqual(self.subir("sellar", "vacio.pdf", b""), 200)
        self.assertIn("No se pudo: El archivo está vacío", " ".join(self.api()["bitacora"]))
        self.assertEqual(self.subir("sellar", "x.pdf", titulo, codigo="otro"), 403)
        self.assertEqual(len(self.nodos["pinto"].cadena.estado()["documentos"]), 1)

    def test_llenar_el_tanque_y_despues_excederse(self):
        self.cuota_por_el_panel(100)
        # Camino feliz: extraer justo lo autorizado no es infracción.
        self.apretar("llenar")
        self.apretar("llenar")                  # doble clic: no debe extraer dos veces
        # Según si el primer bloque ya se minó, el segundo clic se frena por una
        # razón o por la otra; lo que importa es que no extrae de nuevo.
        self.assertTrue("todavía no entra a un bloque" in self.bitacora()
                        or "La cuota ya está agotada" in self.bitacora())
        self.assertTrue(esperar(lambda: self.sin_pendientes() and self.concesion()["saldo_l"] == 0
                                and self.concesion()["valvula"] == 0))
        concesion = self.concesion()
        self.assertEqual((concesion["infracciones"], concesion["alertas"]), (0, []))
        self.assertEqual(reglas.nombre_estado(concesion), "CUOTA_AGOTADA")
        self.apretar("llenar")
        self.assertIn("La cuota ya está agotada", self.bitacora())
        self.assertEqual(self.concesion()["infracciones"], 0)
        # Camino infeliz: seguir extrayendo queda escrito como infracción.
        self.apretar("extraer", extraer_m3="5")
        self.assertTrue(esperar(lambda: self.concesion()["infracciones"] == 2))
        avisos = " ".join(a["texto"] for a in self.nodos["pinto"].cadena.avisos_recientes(50))
        self.assertIn("Apertura con la cuota agotada", avisos)
        self.assertIn("Extracción de 5000 L por encima de la cuota", avisos)
        self.apretar("extraer", extraer_m3="cero")
        self.assertIn("debe ser un número entero", self.bitacora())

    def test_extraer_mas_que_el_saldo_es_exceso_de_cuota(self):
        self.cuota_por_el_panel(100)
        self.apretar("extraer", extraer_m3="130")
        self.assertTrue(esperar(lambda: self.concesion()["saldo_l"] == 0
                                and self.concesion()["infracciones"] == 1))
        avisos = " ".join(a["texto"] for a in self.nodos["pinto"].cadena.avisos_recientes(50))
        self.assertIn("Extracción de 30000 L por encima de la cuota", avisos)

    def test_lo_extraido_durante_el_apagon_se_reporta_al_volver_la_luz(self):
        self.cuota_por_el_panel(1_000_000)
        sim = self.tablero.simulador
        self.apretar("cortar")
        self.apretar("abrir", apertura="50")            # a oscuras: nadie lo reporta
        self.assertTrue(esperar(lambda: sim.pendiente_l > 0))
        self.assertEqual((self.concesion()["saldo_l"], self.concesion()["valvula"]),
                         (1_000_000_000, 0))
        self.apretar("restaurar")
        self.assertEqual(sim.pendiente_l, 0)            # el caudalímetro ya lo entregó
        self.assertTrue(esperar(lambda: self.concesion()["valvula"] == 50
                                and self.concesion()["saldo_l"] < 1_000_000_000))
        # Ese caudal llegó cuando la cadena aún tenía la válvula por cerrada.
        self.assertTrue(any("con la válvula cerrada" in a for a in self.concesion()["alertas"]))
        atrasado = [e for e in self.api()["eventos"]
                    if e["tipo"] == "ConsumoRegistrado" and e["datos"]["lpm"] == 0]
        self.assertEqual(len(atrasado), 1)

    def test_el_heartbeat_de_la_demo_es_mas_rapido(self):
        from agua import __main__ as principal
        from agua.simulador import Simulador
        self.assertEqual((principal.HEARTBEAT_DEMO, principal.HEARTBEAT_REAL), (10, 30))
        llaves = {rol: self.ll[rol] for rol in SENSORES}
        for intervalo, ticks, margen in ((10, 2, 15), (30, 4, 40)):
            ctx = dict(self.ctx, intervalo_heartbeat=intervalo)
            self.assertEqual(Simulador(ctx, None, llaves, CONCESION).ticks_entre_heartbeats, ticks)
            self.assertEqual(panel.Panel(ctx, None, CONCESION).margen_vigilancia, margen)

    def test_bypass_sellar_titulo_y_reinicio_desde_el_panel(self):
        self.cuota_por_el_panel(10000)
        # Sellar el título de ejemplo: a la cadena sólo va su SHA-256.
        self.apretar("anclar", ruta="")
        self.assertTrue(esperar(lambda: self.nodos["pinto"].cadena.estado()["documentos"]))
        documento = self.nodos["pinto"].cadena.estado()["documentos"][0]
        from agua import cripto
        self.assertEqual(documento["sha256"], cripto.sha256_hex(panel.TITULO_EJEMPLO.read_bytes()))
        self.assertTrue(panel.TITULO_EJEMPLO.read_bytes().startswith(b"%PDF-"))
        self.apretar("anclar", ruta="/no/existe.pdf")
        self.assertIn("No se encontró el archivo", self.bitacora())
        # Bypass: sólo con la válvula cerrada, y provoca la alerta de inconsistencia.
        self.apretar("abrir", apertura="50")
        self.apretar("bypass")
        self.assertIn("Cierra primero la válvula", self.bitacora())
        self.apretar("cerrar")
        self.apretar("bypass")
        self.assertTrue(self.api()["bypass"])
        self.assertTrue(esperar(lambda: any("válvula cerrada" in a for a in self.concesion()["alertas"])))
        # Reinicio: los tres nodos al génesis y el equipo simulado como nuevo.
        self.apretar("sabotaje", causa="carcasa")
        self.apretar("reiniciar")
        self.assertTrue(esperar(lambda: all(n.cadena.altura() == 0 for n in self.nodos.values())))
        self.assertIn("REINICIO", self.bitacora())
        datos = self.api()
        self.assertEqual((datos["cadena"]["altura"], datos["cadena"]["concesiones"]), (0, {}))
        fisico = datos["fisico"]
        self.assertEqual((fisico["apertura"], fisico["acumulado_m3"], fisico["carcasa_abierta"]),
                         (0, 0.0, False))
        # Y se puede volver a empezar.
        time.sleep(1.1)
        self.cuota_por_el_panel(500)
        self.assertEqual(self.concesion()["cuota_l"], 500_000)

    def test_el_auditor_reporta_solo_la_desconexion(self):
        self.cuota_por_el_panel(10000)
        self.apretar("cortar")
        self.assertTrue(esperar(lambda: any("Desconexión sospechosa" in a
                                            for a in self.concesion()["alertas"]), segundos=30))
        quienes = [(e["quien"], e["tipo"], e["aceptada"]) for e in self.api()["eventos"]]
        self.assertIn(("auditor", "DesconexionSospechosa", True), quienes)
        time.sleep(4)                                # no la reporta dos veces
        self.assertEqual(sum("Desconexión" in a for a in self.concesion()["alertas"]), 1)


if __name__ == "__main__":
    unittest.main()
