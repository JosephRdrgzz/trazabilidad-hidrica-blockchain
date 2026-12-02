"""Pruebas de las dos pantallas: explorador de bloques y panel de control.

Levantan los servidores web reales en 127.0.0.1 y los consultan por HTTP.
"""

import json
import urllib.error
import urllib.parse
import urllib.request

from agua import panel, web

from .ayudas import CONCESION, SENSORES, esperar, puertos_libres, tx
from .test_red import RedDePrueba


def pedir(url, datos=None, anfitrion=None):
    """GET o POST. Devuelve (código, texto)."""
    cuerpo = urllib.parse.urlencode(datos).encode() if datos is not None else None
    peticion = urllib.request.Request(url, data=cuerpo)
    if anfitrion:
        peticion.add_header("Host", anfitrion)
    try:
        with urllib.request.urlopen(peticion, timeout=10) as respuesta:
            return respuesta.status, respuesta.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")


class PruebasExplorador(RedDePrueba):
    def setUp(self):
        super().setUp()
        self.puerto = puertos_libres(1)[0]
        servidor = web.iniciar(self.nodos["joseph"], self.puerto)
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        self.url = f"http://127.0.0.1:{self.puerto}"

    def test_portada_bloques_y_pares(self):
        self.asignar_cuota()
        self.nodos["vazquez"].recibir_tx(
            tx(self.ctx, self.ll, self.reloj, "ValvulaAbierta", {"apertura": 60}, "sensor_valvula"))
        self.assertTrue(esperar(lambda: self.sin_pendientes() and self.misma_punta(2)))
        # Los pares anuncian su altura; el explorador la muestra.
        nodo = self.nodos["joseph"]
        self.assertTrue(esperar(lambda: all(
            par["altura"] == 2 and par["misma_punta"] for par in nodo.resumen()["pares_detalle"])
            and len(nodo.resumen()["pares_detalle"]) == 2, segundos=15))
        codigo, portada = pedir(self.url + "/")
        self.assertEqual(codigo, 200)
        for texto in ("EXTRAYENDO", "Hash previo", "Nonce", "pinto", "vazquez", "misma cadena",
                      nodo.cadena.punta, "http-equiv='refresh'", "/bloque/2"):
            self.assertIn(texto, portada)
        codigo, todos = pedir(self.url + "/bloques")
        self.assertEqual(codigo, 200)
        self.assertIn("/bloque/0", todos)
        estado = json.loads(pedir(self.url + "/estado.json")[1])
        self.assertEqual(estado["altura"], 2)

    def test_detalle_de_bloque_verifica_firmas(self):
        self.asignar_cuota()
        codigo, detalle = pedir(self.url + "/bloque/1")
        self.assertEqual(codigo, 200)
        self.assertIn("AsignarCuota", detalle)
        self.assertIn("autoridad", detalle)
        self.assertIn("auditor", detalle)                    # las dos firmas, cada una con su marca
        self.assertEqual(detalle.count("✔ válida"), 6 + 2)   # 6 comprobaciones + 2 firmas
        self.assertNotIn("INVÁLIDA", detalle)
        bloque = self.nodos["joseph"].cadena.principal()[1]
        self.assertIn(bloque["txs"][0]["firmas"][1]["firma"], detalle)
        self.assertIn("génesis", pedir(self.url + "/bloque/0")[1])
        self.assertEqual(pedir(self.url + "/bloque/99")[0], 404)
        self.assertEqual(pedir(self.url + "/otra")[0], 404)

    def test_el_explorador_marcaria_una_firma_alterada(self):
        self.asignar_cuota()
        bloque = self.nodos["joseph"].cadena.principal()[1]
        alterado = json.loads(json.dumps(bloque))
        alterado["txs"][0]["datos"]["cuota_m3"] = 999_999
        pagina = web.pagina_bloque("x", alterado, self.nodos["joseph"].cadena.principal()[0],
                                   True, self.ctx)
        self.assertEqual(pagina.count("✘ INVÁLIDA"), 2 + 1)      # dos firmas y la raíz de Merkle

    def test_el_texto_de_la_cadena_se_escapa(self):
        self.asignar_cuota()
        suspender = tx(self.ctx, self.ll, self.reloj, "Suspender",
                       {"motivo": "<script>alert(1)</script>"}, "autoridad")
        self.nodos["joseph"].recibir_tx(suspender)
        codigo, portada = pedir(self.url + "/")
        self.assertNotIn("<script>alert(1)", portada)
        self.assertIn("&lt;script&gt;", portada)


class PruebasPanel(RedDePrueba):
    def setUp(self):
        super().setUp()
        self.puerto = puertos_libres(1)[0]
        self.tablero = panel.crear(
            self.ctx, "127.0.0.1", self.red["vazquez"][1], CONCESION,
            {rol: self.ll[rol] for rol in SENSORES}, self.ll["autoridad"], self.ll["auditor"],
            semilla=7, segundos_por_tick=0.3)
        servidor = panel.iniciar(self.tablero, self.puerto)
        self.addCleanup(servidor.shutdown)
        self.addCleanup(setattr, self.tablero.simulador, "detenido", True)
        self.addCleanup(self.tablero.cliente.cerrar)
        self.addCleanup(self.tablero.simulador.cliente.cerrar)
        self.url = f"http://127.0.0.1:{self.puerto}"

    def apretar(self, accion, **campos):
        codigo, _ = pedir(self.url + "/accion",
                          dict(campos, accion=accion, codigo=self.tablero.codigo))
        self.assertEqual(codigo, 200)                 # tras el 303 vuelve a la página de mandos

    def concesion(self):
        return self.nodos["pinto"].cadena.estado()["concesiones"].get(CONCESION)

    def bitacora(self):
        return "\n".join(self.tablero.bitacora)

    def test_flujo_completo_con_botones(self):
        codigo, mandos = pedir(self.url + "/clasico")          # versión sin JavaScript
        self.assertEqual(codigo, 200)
        for texto in ("Abrir válvula", "Proponer cuota", "Cortar energía", "Quitar imán", "Nonce repetido",
                      "Firma inválida", "iframe"):
            self.assertIn(texto, mandos)
        # Autoridad propone; sin cofirma no hay concesión.
        self.apretar("cuota", m3="300")
        self.assertTrue(esperar(lambda: self.nodos["pinto"].propuestas))
        self.assertIsNone(self.concesion())
        ident = next(iter(self.nodos["pinto"].propuestas))
        estado = pedir(self.url + "/estado")[1]
        self.assertIn("Cofirmar (Auditor)", estado)
        self.assertIn(ident[:10], estado)
        # Auditor cofirma con su botón.
        self.apretar("cofirmar", id=ident)
        self.assertTrue(esperar(lambda: self.concesion() is not None))
        # Sensores.
        self.apretar("abrir", apertura="80")
        self.assertTrue(esperar(lambda: self.concesion()["valvula"] == 80))
        self.assertTrue(esperar(lambda: self.concesion()["saldo_l"] < 300_000))   # el tiempo corre
        self.apretar("cerrar")
        self.assertTrue(esperar(lambda: self.concesion()["valvula"] == 0))
        self.apretar("sabotaje", causa="magnetico")
        self.apretar("caudal", litros="5000")
        self.assertTrue(esperar(lambda: len(self.concesion()["alertas"]) == 2))
        self.apretar("suspender", motivo="sabotaje")
        self.assertTrue(esperar(lambda: self.nodos["pinto"].propuestas))
        self.apretar("cofirmar", id=next(iter(self.nodos["pinto"].propuestas)))
        self.assertTrue(esperar(lambda: self.concesion()["suspendida"]))
        self.assertIn("SUSPENDIDA", pedir(self.url + "/estado")[1])

    def test_botones_de_transacciones_alteradas(self):
        self.asignar_cuota()
        for clase in panel.ALTERADAS:
            self.apretar("alterada", clase=clase)
        registro = self.bitacora()
        self.assertIn("Firma del emisor inválida", registro)
        self.assertIn("Emisor no autorizado", registro)
        self.assertIn("Nonce ya usado", registro)
        self.assertEqual(registro.count("RECHAZO"), 4)
        self.assertEqual(registro.count("Firma del emisor inválida"), 2)   # firma y monto
        self.assertIn("RECHAZO", pedir(self.url + "/estado")[1])
        self.assertTrue(esperar(self.sin_pendientes))
        self.assertEqual(self.concesion()["saldo_l"], 1_000_000)           # nada alterado entró

    def test_energia_cortada_no_reporta(self):
        self.asignar_cuota()
        self.apretar("cortar")
        self.assertIn("CORTADA", pedir(self.url + "/estado")[1])
        self.apretar("abrir", apertura="50")
        self.assertIn("sin energía", self.bitacora())
        self.assertEqual(self.concesion()["valvula"], 0)
        self.apretar("restaurar")
        self.assertTrue(self.tablero.simulador.energia)

    def test_formulario_sin_codigo_o_desde_otro_sitio_se_rechaza(self):
        self.asignar_cuota()
        sin_codigo, _ = pedir(self.url + "/accion", {"accion": "abrir", "apertura": "90"})
        self.assertEqual(sin_codigo, 403)
        mal_codigo, _ = pedir(self.url + "/accion",
                              {"accion": "abrir", "apertura": "90", "codigo": "adivinado"})
        self.assertEqual(mal_codigo, 403)
        otro_sitio, _ = pedir(self.url + "/accion",
                              {"accion": "abrir", "apertura": "90", "codigo": self.tablero.codigo},
                              anfitrion="sitio-malicioso.example")
        self.assertEqual(otro_sitio, 400)
        self.assertEqual(self.tablero.simulador.apertura, 0)
        self.assertNotIn(self.tablero.codigo, pedir(self.url + "/estado")[1].replace(
            "name='codigo'", ""))      # sin propuestas, el marco de estado no lleva el código

    def test_entradas_invalidas_se_anotan_sin_tumbar_el_panel(self):
        self.asignar_cuota()
        self.apretar("abrir", apertura="500")
        self.apretar("abrir", apertura="no-es-numero")
        self.apretar("sabotaje", causa="<b>x</b>")
        self.apretar("cofirmar", id="no-existe")
        self.apretar("inventada")
        self.assertEqual(self.bitacora().count("No se pudo"), 5)
        self.assertNotIn("<b>x</b>", pedir(self.url + "/estado")[1])
        self.assertEqual(pedir(self.url + "/")[0], 200)

    def test_panel_sin_llaves_de_autoridad_no_ofrece_sus_mandos(self):
        solo_sensores = panel.crear(self.ctx, "127.0.0.1", self.red["vazquez"][1], CONCESION,
                                    {rol: self.ll[rol] for rol in SENSORES}, None, None,
                                    segundos_por_tick=5)
        self.addCleanup(setattr, solo_sensores.simulador, "detenido", True)
        self.addCleanup(solo_sensores.cliente.cerrar)
        self.addCleanup(solo_sensores.simulador.cliente.cerrar)
        pagina = solo_sensores.pagina()
        self.assertIn("no tiene la llave de la Autoridad", pagina)
        self.assertNotIn("Proponer cuota", pagina)
        solo_sensores.ejecutar("cuota", {"m3": "10"})
        self.assertIn("No se pudo", "\n".join(solo_sensores.bitacora))

    def test_tablero_visual_y_sus_datos(self):
        codigo, pagina = pedir(self.url + "/")
        self.assertEqual(codigo, 200)
        for texto in ("<svg id=\"planta\"", "CAUDALÍMETRO", "CAJA SELLADA", "Imán en el medidor",
                      self.tablero.codigo):
            self.assertIn(texto, pagina)
        self.assertNotIn("__CODIGO__", pagina)
        self.assertNotIn("http://", pagina.replace("http://www.w3.org/2000/svg", ""))   # sin recursos externos
        self.assertNotIn("https://", pagina)
        self.asignar_cuota()

        def ajax(accion, **campos):
            codigo, cuerpo = pedir(self.url + "/accion", dict(
                campos, accion=accion, codigo=self.tablero.codigo, desde="tablero"))
            self.assertEqual((codigo, cuerpo), (200, "{}"))

        ajax("abrir", apertura="70")
        ajax("sabotaje", causa="magnetico")
        ajax("sabotaje", causa="carcasa")
        self.assertTrue(esperar(lambda: json.loads(pedir(self.url + "/api")[1])["fisico"]["lpm"] > 0))
        datos = json.loads(pedir(self.url + "/api")[1])
        fisico = datos["fisico"]
        self.assertEqual(fisico["apertura"], 70)
        self.assertTrue(fisico["carcasa_abierta"] and fisico["iman_cerca"] and fisico["energia"])
        self.assertEqual(datos["mandos"], {"sensores": True, "autoridad": True, "auditor": True})
        self.assertEqual(datos["cadena"]["nodo"], "vazquez")
        quienes = [e["quien"] for e in datos["eventos"]]
        self.assertIn("sensor_valvula", quienes)
        self.assertIn("sensor_sabotaje", quienes)
        self.assertTrue(all(e["aceptada"] for e in datos["eventos"]))
        self.assertEqual([e["n"] for e in datos["eventos"]], sorted(e["n"] for e in datos["eventos"]))
        # Los botones de sabotaje son reversibles, cada uno por separado; quitar
        # no firma nada (no aparece un evento nuevo).
        self.assertIn("alternar(\"b-iman\"", pagina)
        # Se cuentan sólo los eventos del sensor anti-sabotaje: con la válvula
        # abierta, el caudalímetro sigue reportando entre una lectura y otra.
        def de_sabotaje(d):
            return [e for e in d["eventos"] if e["quien"] == "sensor_sabotaje"]
        cuantos = len(de_sabotaje(datos))
        ajax("quitar", causa="magnetico")
        datos = json.loads(pedir(self.url + "/api")[1])
        self.assertFalse(datos["fisico"]["iman_cerca"])
        self.assertTrue(datos["fisico"]["carcasa_abierta"])
        self.assertEqual(len(de_sabotaje(datos)), cuantos)
        ajax("sabotaje", causa="magnetico")
        ajax("quitar", causa="carcasa")
        fisico = json.loads(pedir(self.url + "/api")[1])["fisico"]
        self.assertTrue(fisico["iman_cerca"] and not fisico["carcasa_abierta"])
        # Una rechazada queda marcada con su motivo; reparar sólo arregla lo físico.
        ajax("alterada", clase="emisor")
        ajax("reparar")
        ajax("cortar")
        datos = json.loads(pedir(self.url + "/api")[1])
        # No tiene que ser el último evento: con la válvula abierta, el
        # caudalímetro puede reportar una lectura justo después del intento.
        rechazada = [e for e in datos["eventos"] if e["quien"] == "intruso"][-1]
        self.assertEqual((rechazada["quien"], rechazada["aceptada"]), ("intruso", False))
        self.assertIn("no autorizado", rechazada["motivo"])
        self.assertFalse(datos["fisico"]["carcasa_abierta"] or datos["fisico"]["iman_cerca"])
        self.assertFalse(datos["fisico"]["energia"])
        self.assertEqual(datos["fisico"]["lpm"], 0)
        self.assertTrue(esperar(lambda: len(self.concesion()["alertas"]) == 3))     # la cadena no olvida
        sin_codigo, _ = pedir(self.url + "/accion", {"accion": "restaurar", "desde": "tablero"})
        self.assertEqual(sin_codigo, 403)
