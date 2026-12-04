# Trazabilidad y cumplimiento hídrico con blockchain

Proyecto final de **Blockchain (SIS4413), Universidad Anáhuac México** — Dr. José de Jesús Ángel Ángel.
Equipo: Joseph Rodríguez (macOS), JP Vazquez (Windows), JP Pinto (Windows).

Una autoridad (CONAGUA simulada) asigna a una empresa una cuota de agua. Cada evento de la válvula y de sus sensores es una **transacción firmada** que entra a una blockchain propia, replicada en nuestras tres computadoras. Las reglas de la cadena descuentan el volumen y cambian el estado de la concesión: `EN_REGLA_CERRADA`, `EXTRAYENDO`, `CUOTA_AGOTADA`, `ALERTA_INTEGRIDAD`, `SUSPENDIDA`.

Todo está hecho en Python con lo visto en el curso. No hay nube, ni servidor central, ni base de datos.

| Qué | Cómo | Archivo |
|---|---|---|
| Hash y firmas | SHA-256, ECDSA secp256k1 | `agua/cripto.py` |
| Integridad de transacciones | Árbol de Merkle | `agua/cripto.py` |
| Clave privada protegida | PBKDF2 + AES-GCM | `agua/llaves.py` |
| Consenso | PoW, cadena con más trabajo acumulado | `agua/minado.py`, `agua/cadena.py` |
| Red de 3 nodos | Sockets TCP, JSON por líneas, saludo con reto firmado | `agua/red.py`, `agua/nodo.py` |
| «Contrato inteligente» | Reglas y máquina de estados | `agua/reglas.py` |
| Técnica adicional | Shamir 2-de-3 con verificación de Feldman | `agua/shamir.py` |
| Agregado particular | Reporte de cumplimiento verificable, sellado por el nodo | `agua/reporte.py` |
| Entradas | Simulador de válvula y 4 sensores | `agua/simulador.py` |
| Pantallas | Explorador de bloques y panel de control | `agua/web.py`, `agua/panel.py` |

---

## 1. Instalación

Requisito: **Python 3.10 o posterior** (en Windows, instalarlo desde python.org marcando «Add python.exe to PATH»).

**macOS / Linux**

```bash
git clone https://github.com/JosephRdrgzz/trazabilidad-hidrica-blockchain.git agua-blockchain
```

```bash
cd agua-blockchain
```

```bash
sh scripts/instalar.sh
```

**Windows** (símbolo del sistema o PowerShell)

```bat
git clone https://github.com/JosephRdrgzz/trazabilidad-hidrica-blockchain.git agua-blockchain
cd agua-blockchain
scripts\instalar.bat
```

El instalador crea un entorno `.venv` e instala las dos únicas dependencias (`ecdsa` y `pycryptodome`).

> En los ejemplos se escribe `python -m agua ...`. Usa el Python del entorno: `.venv/bin/python` en macOS, `.venv\Scripts\python` en Windows, o los scripts de `scripts/`.

---

## Cómo probar

Cuatro niveles, del más simple al más completo. Hagan los tres primeros cada quien por su cuenta **antes** del ensayo en red.

### A. Pruebas automáticas en Mac

```bash
sh scripts/pruebas.sh
```

Debe terminar con `Ran 109 tests` y `OK` (cerca de un minuto). Las pruebas abren sockets reales en `127.0.0.1`; si macOS pregunta si permite conexiones entrantes a Python, acepten.

Qué cubren: criptografía y Merkle, keystore, reglas de la concesión, bifurcaciones, tres nodos reales (réplica, nodo que regresa, bloque alterado), simulador, Shamir, las 21 regresiones de la auditoría y las dos pantallas.

### B. Pruebas automáticas en Windows

En el símbolo del sistema, dentro de la carpeta del proyecto:

```bat
scripts\instalar.bat
scripts\pruebas.bat
```

Mismo resultado esperado: `Ran 109 tests` y `OK`. Si Windows muestra el aviso del Firewall para Python, marquen redes privadas y públicas.

Si algo falla **sólo en Windows**, copien el error completo: los scripts `.bat` y el manejo de sockets en Windows se escribieron en macOS y este es su primer uso real.

### C. Ensayo local: 3 nodos en una sola máquina

1. Arrancar todo (la primera vez pide una contraseña de 8+ caracteres para las llaves de prueba; luego cada ventana la pide):

   ```bash
   sh scripts/demo_local.sh
   ```

   En Windows: `scripts\demo_local.bat`. Se abren 4 ventanas: tres nodos y el panel.

2. Abrir en el navegador:
   - Exploradores: <http://127.0.0.1:7001>, <http://127.0.0.1:7002>, <http://127.0.0.1:7003>
   - Panel: <http://127.0.0.1:8002>

3. En el **panel** (tablero con la toma de agua dibujada): «Proponer cuota» (1000 m³). En el explorador no pasa nada todavía: falta la cofirma. Luego «Cofirmar (Auditor)». ✔ Aparece el bloque 1 y la concesión en `EN_REGLA_CERRADA`.
4. «Abrir válvula» al 60 %. ✔ En el dibujo gira el volante, corre el agua y gira el rotor; el estado pasa a `EXTRAYENDO` y el saldo baja cada pocos segundos. «Cerrar válvula».
5. Los cuatro botones de **transacción alterada**. ✔ Cuatro líneas rojas `RECHAZO` con su motivo; el saldo no cambia.
6. «Imán en el medidor». ✔ Se ve en el dibujo y aparece `ALERTA_INTEGRIDAD` en los tres exploradores; «Quitar imán» (el mismo botón) limpia el dibujo pero no la alerta. «Corte de energía»: los sensores dejan de reportar y a los ~15 s el Auditor firma la desconexión; «Restaurar energía» entrega lo extraído a oscuras. «Llenar tanque» agota la cuota sin infracción; «Extraer cantidad» después de eso sí es infracción.
7. En cualquier explorador, entrar a un bloque. ✔ Seis comprobaciones y todas las firmas en verde.
8. Comparar los tres exploradores. ✔ Misma altura y mismo último hash; en «Pares conectados», `misma cadena`.
9. En la consola de un nodo: `aislar` (sin esto, el siguiente bloque que llega repara el archivo antes de tiempo), `verificar` (✔ archivo íntegro), `alterar-bloque 2`, `verificar` (✔ lista de problemas), `salir` y volver a arrancarlo (✔ `ARCHIVO LOCAL RECHAZADO` y se recupera de los pares).

Para volver a la cadena vacía sin cerrar nada: botón **«Reiniciar cadena (volver a Génesis)»** en la barra «Controles de demo» del tablero (o `reiniciar-cadena` en la consola de un nodo). Para empezar totalmente de cero (llaves nuevas), cerrar todo y borrar la carpeta `demo_local/`.

El detalle de cada botón y los recorridos (caminos felices F1–F4 e infelices I1–I6) están en el manual de uso.

### D. Ensayo en red real (Mac + 2 Windows)

Preparación, una sola vez: secciones 3.1 a 3.5 (llaves de cada quien, génesis común, IP, firewall, conectividad).

Arranque: cada quien su nodo (`scripts/arrancar_nodo`), y quien tenga llaves de sensor, Autoridad o Auditor, su panel (`scripts/arrancar_panel NOMBRE`). Cada panel muestra sólo los mandos de las llaves que hay en esa computadora.

**Checklist** — marquen cada punto sólo cuando lo vean en las tres pantallas:

- [ ] **Conexión.** `pares` en cada consola lista a los otros dos. En el explorador, «Pares conectados» muestra dos filas.
- [ ] **Cuota con dos firmas.** Joseph propone (panel o `asignar-cuota CONC-001 1000`); no se mina nada. JP Pinto cofirma; aparece el bloque en los tres.
- [ ] **Mismo último hash en los 3 nodos.** Con el simulador corriendo un minuto, luego «Cerrar válvula» y esperar a que «en espera» sea 0. El «último hash» del encabezado del explorador es **idéntico** en las tres computadoras (léanlo en voz alta: los primeros y los últimos 6 caracteres). También sirve `cadena 1` en cada consola.
- [ ] **Nodo que se desconecta y se pone al día.** JP Vazquez escribe `salir` en su nodo. Los otros dos siguen: Joseph ejecuta `anclar CONC-001 titulo.pdf` dos veces y ven crecer la altura. JP Vazquez arranca de nuevo: debe ver `bloques cargados y verificados`, luego `[sincronización] al día con ...`, y su último hash vuelve a coincidir.
- [ ] **Bifurcación resuelta.**
  1. Joseph: `reactivar CONC-001 prueba` (o cualquier propuesta) y espera a verla en `propuestas` de JP Pinto.
  2. JP Pinto: `aislar`, luego `cofirmar ID`. Su nodo mina **solo** un bloque.
  3. Joseph: `anclar CONC-001 titulo.pdf`, esperar el bloque, y otra vez. Joseph y JP Vazquez avanzan **dos** bloques.
  4. Comparar exploradores: JP Pinto tiene otro último hash y una altura menor. **Eso es la bifurcación.**
  5. JP Pinto: `reconectar`. Debe aparecer `[REORGANIZACIÓN] se adoptó la cadena con más trabajo`.
  6. Unos segundos después la transacción de JP Pinto aparece en un bloque nuevo y los tres tienen el mismo último hash.
- [ ] **Datos alterados.** Cuatro botones de transacción alterada (JP Vazquez): cuatro `RECHAZO`. `alterar-bloque N` + `verificar` + reiniciar el nodo: `ARCHIVO LOCAL RECHAZADO` y recuperación.
- [ ] **Shamir.** `shamir repartir`, mover el keystore de la Autoridad, `shamir recuperar` con una parte (falla) y con dos (funciona); la llave recuperada firma un `anclar`.
- [ ] **Reporte.** `reporte CONC-001 reporte.json` en una máquina, pasar el archivo a otra, `verificar-reporte reporte.json`: verifica y coincide con la cadena.

Anoten cuánto tarda en promedio un bloque y cuántas bifurcaciones espontáneas vieron: van en el reporte técnico. Si los bloques salen muy seguidos (menos de 3 s) o muy lentos (más de 20 s), cambien `--bits` al crear el génesis (sección 6).

---

## 2. Modo respaldo: todo en una sola computadora

Sirve para ensayar y como plan B si la red falla el día de la presentación.

macOS:

```bash
sh scripts/demo_local.sh
```

Windows: `scripts\demo_local.bat`

La primera vez pide una contraseña (mínimo 8 caracteres) y crea la carpeta `demo_local/` con 9 keystores cifrados, el génesis y la red en los puertos 6001–6003. Después abre tres nodos y el panel; cada ventana pide esa contraseña.

Exploradores: <http://127.0.0.1:7001>, <http://127.0.0.1:7002>, <http://127.0.0.1:7003>. Panel: <http://127.0.0.1:8002>.

Los pasos están en «Cómo probar», apartado C. Todo lo que hacen los botones se puede hacer también por consola:

1. En la consola de **joseph**: `asignar-cuota CONC-001 1000`
2. En la consola de **pinto**: `propuestas` y luego `cofirmar ID`
3. Simulador por teclado (en vez del panel): `sh scripts/arrancar_simulador.sh vazquez --dir demo_local` y `escenario normal`
4. En cualquier nodo: `estado`

---

## 3. Red real: tres computadoras

Las tres deben estar en la **misma red local** (misma Wi-Fi o el hotspot de un celular). Muchas redes universitarias aíslan a los equipos entre sí; si no se ven, usen un hotspot.

### 3.0 Camino rápido: un comando y un paquete por persona

Una sola persona arma todo y reparte un `.zip` a cada quien. Es lo más simple para ensayar.

**1. Quien coordina** (con las tres IP a la mano; cada quien la ve con `ipconfig` en Windows o `ipconfig getifaddr en0` en macOS):

```bash
sh scripts/preparar_red.sh joseph=IP_DE_JOSEPH vazquez=IP_DE_VAZQUEZ pinto=IP_DE_PINTO
```

En Windows: `scripts\preparar_red.bat joseph=… vazquez=… pinto=…`. Sin argumentos, pregunta las IP.

Pide una contraseña y deja en `paquetes/` tres archivos: `paquete-joseph.zip`, `paquete-vazquez.zip` y `paquete-pinto.zip`. Cada uno trae el génesis y la red (iguales para los tres) y **sólo las llaves de esa persona**, cifradas.

**2. Repartir:** a cada quien su `.zip` y la contraseña. Después, borrar la carpeta `paquetes/`.

**3. Cada quien** guarda su `.zip` dentro de su carpeta `agua-blockchain` y lo instala:

```bat
scripts\instalar_paquete.bat paquete-vazquez.zip
```

En macOS: `sh scripts/instalar_paquete.sh paquete-joseph.zip`. Si había llaves o una cadena anteriores, se apartan en `respaldo-anterior-…/`. Al terminar imprime los comandos que siguen (también vienen en `LEEME-NOMBRE.txt`): la regla del firewall en Windows, arrancar el nodo y arrancar el panel.

**4. Si cambian de red** (otras IP), los tres ejecutan la misma línea y reinician nodo y panel:

```bash
python -m agua ips joseph=IP vazquez=IP pinto=IP
```

Qué se pierde frente al camino formal de abajo: quien coordina generó las llaves de todos (las tuvo un momento en su computadora) y la contraseña es compartida. Para la entrega, si quieren que cada actor genere y guarde su propia llave, usen 3.1 a 3.3. La red sale en modo demostración (con el botón «Reiniciar cadena»); para la de entrega, `preparar-red --real`.

### 3.1 Cada integrante crea sus llaves (una sola vez)

Las llaves privadas quedan cifradas en `llaves/` y **no se suben** al repositorio. Lo que sí se comparte es la llave pública, que se guarda en `config/publicas/`.

Joseph (Autoridad):

```bash
python -m agua llaves crear nodo-joseph --rol nodo
```

```bash
python -m agua llaves crear autoridad --rol autoridad
```

JP Vazquez (Empresa y sensores):

```bat
python -m agua llaves crear nodo-vazquez --rol nodo
python -m agua llaves crear sensor-valvula --rol sensor_valvula --concesion CONC-001
python -m agua llaves crear sensor-caudal --rol sensor_caudal --concesion CONC-001
python -m agua llaves crear sensor-sabotaje --rol sensor_sabotaje --concesion CONC-001
python -m agua llaves crear sensor-energia --rol sensor_energia --concesion CONC-001
```

(Las cuatro llaves de sensor deben llamarse así y usar la misma contraseña: el simulador las abre juntas.)

JP Pinto (Auditor):

```bat
python -m agua llaves crear nodo-pinto --rol nodo
python -m agua llaves crear auditor --rol auditor
```

Cada quien sube **sólo** sus archivos de `config/publicas/`:

```bash
git add config/publicas && git commit -m "Llaves públicas de NOMBRE" && git push
```

### 3.2 Uno solo arma el génesis

Cuando estén las 9 llaves públicas en el repositorio, Joseph ejecuta:

```bash
python -m agua genesis
```

y sube `config/genesis.json`. Los otros dos hacen `git pull`.

La dificultad se calibra sola con la velocidad de la computadora que arma el génesis, buscando un bloque cada ~4 s entre los tres nodos (se puede fijar con `--bits N`). Para los **ensayos** conviene `python -m agua genesis --demo`: habilita el botón «Reiniciar cadena». Para la **entrega**, armar el génesis sin `--demo`: en una red real la cadena no se puede reiniciar. **Los tres deben tener exactamente el mismo génesis**: es lo que define qué llaves están autorizadas. Si alguien lo regenera, es otra cadena y los nodos se rechazan entre sí.

### 3.3 Cada quien configura las IP

Copiar `config/red.ejemplo.json` a `config/red.json` y poner las IP reales:

```json
{
 "nodos": {
  "joseph": {"host": "192.168.1.10", "puerto": 6001},
  "vazquez": {"host": "192.168.1.11", "puerto": 6001},
  "pinto": {"host": "192.168.1.12", "puerto": 6001}
 }
}
```

Cómo ver la IP propia: en Windows `ipconfig` (línea «Dirección IPv4»); en macOS `ipconfig getifaddr en0`. Las IP cambian al cambiar de red, así que este archivo se revisa el día de la presentación. No se sube al repositorio.

### 3.4 Abrir el puerto en el Firewall de Windows

En **PowerShell como administrador** (clic derecho → «Ejecutar como administrador»):

```powershell
netsh advfirewall firewall add rule name="Agua blockchain" dir=in action=allow protocol=TCP localport=6001
```

Para quitar la regla después: `netsh advfirewall firewall delete rule name="Agua blockchain"`.

Además, la primera vez que arranque el nodo, Windows puede preguntar si permite a Python en redes **privadas y públicas**: marcar ambas. En macOS aparece «¿Permitir que Python acepte conexiones entrantes?»: Permitir.

### 3.5 Verificar que las máquinas se ven

Con el nodo del otro ya encendido:

- Desde Windows (PowerShell): `Test-NetConnection 192.168.1.10 -Port 6001` → debe decir `TcpTestSucceeded : True`.
- Desde macOS: `nc -vz 192.168.1.11 6001` → debe decir `succeeded`.

Si falla: confirmar que están en la misma red, que el nodo destino está encendido, la regla del firewall y que la IP de `red.json` es la actual.

El propio nodo ayuda a diagnosticar: al arrancar imprime `[red] pares de red.json: ...` con las direcciones a las que va a llamar, y si no logra conectar con alguno escribe `[red] sin conexión con NOMBRE (IP:puerto): motivo`. «No responde» apunta a nodo apagado, IP que no es la de hoy, redes distintas o firewall; «su nodo no está escuchando» significa que esa computadora sí se alcanza pero su nodo está apagado (en Windows ese caso también puede salir como «no responde»).

### 3.6 Arrancar

Cada quien en su computadora:

```bash
sh scripts/arrancar_nodo.sh joseph
```

```bat
scripts\arrancar_nodo.bat vazquez
scripts\arrancar_nodo.bat pinto
```

Deben aparecer líneas `[red] conectado con ...`. El comando `pares` lista a los otros dos, y `estado` muestra la misma punta en los tres.

En otra ventana, cada quien su panel (muestra sólo los mandos de las llaves que tiene esa computadora):

```bat
scripts\arrancar_panel.bat vazquez
```

Explorador de cada quien: <http://127.0.0.1:7001>. Panel: <http://127.0.0.1:8001>. (JP Vazquez puede usar en su lugar el simulador por teclado: `scripts\arrancar_simulador.bat vazquez`.)

---

## 4. Uso

### Consola del nodo (`ayuda` dentro del nodo)

| Comando | Qué hace |
|---|---|
| `estado` | Concesiones, saldo, alertas, pares |
| `cadena [N]`, `bloque N` | Últimos bloques; contenido de un bloque |
| `espera`, `pares` | Transacciones en espera; nodos conectados |
| `asignar-cuota CONC M3 [PERIODO]` | La Autoridad propone una cuota |
| `suspender CONC MOTIVO`, `reactivar CONC MOTIVO` | La Autoridad propone suspender o reactivar |
| `anclar CONC ARCHIVO` | Registra en la cadena el SHA-256 de un documento (el archivo no sale de la computadora) |
| `propuestas`, `cofirmar ID` | El Auditor ve y firma las acciones críticas |
| `vigilar` | El nodo del Auditor reporta la falta de heartbeat |
| `verificar` | Revisa el archivo local de la cadena, bloque por bloque |
| `alterar-bloque N` | Altera un bloque del archivo local (para demostrar el rechazo) |
| `verificar-documento ARCHIVO` | Compara un archivo con los hashes anclados |
| `reporte CONC ARCHIVO`, `verificar-reporte ARCHIVO` | Exporta y verifica el reporte de cumplimiento |
| `minar si\|no\|ahora`, `aislar`, `reconectar` | Controles para demostrar bifurcaciones |
| `reiniciar-cadena` | Sólo en redes de demostración: los tres nodos vuelven al génesis |

Las acciones críticas (`asignar-cuota`, `suspender`, `reactivar`) necesitan **dos firmas**: la Autoridad propone y el Auditor cofirma. Sin la segunda firma no entran a ningún bloque.

### Pantallas

- **Explorador de bloques** (lo abre cada nodo): lista de bloques con hash, hash previo y nonce; detalle de cada bloque con sus comprobaciones; cada transacción con sus firmas y si son válidas; estado de las concesiones; pares con su altura. Se recarga sola cada 3 s. Sólo lectura.
- **Tablero / panel de control** (`python -m agua panel --nodo N`): la toma de agua dibujada y animada con el estado del simulador. Se ve la válvula girar y el agua correr, el rotor del caudalímetro, la carcasa abrirse o el imán acercarse, y el latido de la energía. Cada transacción viaja como un punto del sensor al nodo: verde si se acepta, rojo si se rechaza. Los mandos van en una tarjeta por actor —**Coca-Cola** (Empresa Concesionaria), **CONAGUA** (Autoridad Reguladora) y **PROFEPA** (Auditor Ambiental)—, cada botón con una línea que explica qué hace, más una barra de «Controles de demo» con el reinicio de cadena. Los nombres son un escenario ficticio. En `/clasico` está la misma funcionalidad sin JavaScript.

### Simulador por teclado

Modo manual: `abrir N`, `cerrar`, `sabotaje [carcasa|magnetico]`, `quitar [carcasa|magnetico]` (cierra la carcasa o retira el imán; la alerta en la cadena sigue), `cortar`, `restaurar`, `fuga LITROS`, `extraer M3`, `llenar`, `estado`.

Modo automático, reproducible con la misma semilla:

```bash
python -m agua simulador --nodo vazquez --escenario agotar-cuota --semilla 2026
```

Escenarios: `normal`, `agotar-cuota`, `sabotaje`, `iman-oculto` (pone el imán, espera a que se mine, lo quita: la alerta sigue), `desconexion`, `tx-alterada`.

### Shamir: repartir y recuperar la llave de la Autoridad

```bash
python -m agua shamir repartir --llave autoridad
```

Crea 3 archivos en `llaves/partes/`, cada uno cifrado con la contraseña de su custodio (cada custodio teclea la suya). Con 2 se recupera:

```bash
python -m agua shamir recuperar --llave autoridad llaves/partes/autoridad.parte-1.json llaves/partes/autoridad.parte-3.json
```

`python -m agua shamir verificar ARCHIVO` comprueba una parte (Feldman) sin reconstruir nada.

### Verificar un reporte sin tener la cadena

```bash
python -m agua verificar-reporte reporte.json
```

Sólo necesita `config/genesis.json`.

---

## 5. Estructura

```
agua/        código (15 módulos, comentados en español)
pruebas/     109 pruebas con unittest (27 de regresión de las dos auditorías, 11 de las pantallas, 16 del modo demo)
config/      genesis.json, publicas/, red.ejemplo.json
scripts/     instalar, arrancar_nodo, arrancar_panel, arrancar_simulador, demo_local, pruebas (.sh y .bat)
llaves/      keystores cifrados            (no se sube)
datos/       copia local de la cadena      (no se sube)
```

Cada nodo guarda su cadena en `datos/NOMBRE/cadena.json`. Al arrancar la valida completa; si alguien la editó, la aparta y pide la cadena a los pares. El saldo y el estado **no se guardan**: se recalculan recorriendo los bloques.

---

## 6. Problemas frecuentes

| Síntoma | Causa y arreglo |
|---|---|
| `se rechazó a alguien que decía ser «X» sin poder probarlo` | La llave `nodo-X` de esa computadora no es la del génesis (se regeneraron llaves). Hay que rehacer el génesis con las llaves actuales, los tres. |
| `se rechazó una conexión de otra red` | Los génesis no son iguales. Todos hagan `git pull`; nadie debe volver a ejecutar `genesis`. |
| No aparece `conectado con ...` | Firewall o IP. Ver 3.4 y 3.5. En redes de campus, usar hotspot. |
| `Contraseña incorrecta o archivo alterado` | Contraseña equivocada (no hay forma de recuperarla; para la Autoridad existe Shamir). |
| `Address already in use` | Ya hay un nodo en ese puerto; ciérralo con `salir`. |
| El simulador dice que la concesión no tiene cuota | Falta `asignar-cuota` (Autoridad) y `cofirmar` (Auditor). |
| Los bloques tardan mucho o salen muchas bifurcaciones | La dificultad se calibra con la máquina que crea el génesis. Recrearlo en la computadora más lenta, o fijarla: `python -m agua genesis --bits 22` (más rápido) o `25` (más lento). En modo local: borrar `demo_local` y volver a ejecutar `scripts/demo_local`. |
| La cadena quedó revuelta tras muchas pruebas | En una red de demostración: botón «Reiniciar cadena (volver a Génesis)». En la red real: apagar los tres nodos y borrar `datos/` en los tres. |
| Los relojes de las computadoras difieren más de 2 minutos | Sincronizar la hora del sistema; los bloques «del futuro» se rechazan. |

## 7. Límites que conviene decir en la presentación

- **Oráculo:** la cadena garantiza que una lectura no cambió después de firmarse, no que el sensor dijera la verdad. Aquí los sensores son simulados; en la realidad haría falta hardware sellado y auditoría.
- **Red pequeña:** con tres nodos, uno solo puede reunir la mayoría del cómputo. Lo acota que sólo minan nodos listados en el génesis, pero entonces parte de la confianza es organizacional.
- **Código didáctico:** no es de tiempo constante ni está auditado profesionalmente (sólo con IA); el tráfico entre nodos va firmado pero no cifrado.
- **Reporte:** sin un nodo a la mano no se puede saber si quien lo emitió omitió eventos.
