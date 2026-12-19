# Stack local de IA

[English](README.en.md)

Gufo (motor, GPU) → LiteLLM (API y claves) → Open WebUI (chat). Red local y
Cloudflare para compartir.

Funciona con Podman (servicios Quadlet de tu usuario) en un PC con AMD Strix Halo.
`gufo-stack.exe` (un solo archivo con
[Cosmopolitan](https://github.com/jart/cosmopolitan)) genera la configuración y
controla todo.

> **`strix-serve.exe` es el que se mantiene.** Es este mismo stack con dos
> motores de inferencia (Gufo y Halogen), piezas opcionales y `doctor`; mismo
> estado y mismos units, así que puede sustituir a `gufo-stack`. Ver
> [strix-serve](#strix-serve).

## Direcciones

| Qué | Dónde |
|---|---|
| Chat | http://127.0.0.1:3000 |
| Panel de LiteLLM | http://127.0.0.1:4000/ui |
| API con claves (LiteLLM, modelos `gufo/<id>`) | http://127.0.0.1:4000/v1 |
| Modelo principal, sin clave (Gufo) | http://127.0.0.1:8080/v1 |
| Modelos adicionales, sin clave | puertos 8081, 8082… |

`127.0.0.1` es la dirección de este PC. Por defecto los mismos puertos escuchan
también en la red local (ver [Compartir en la red local](#compartir-en-la-red-local)).

## Cómo se eligen los puertos

Los asigna el stack, no hay que indicarlos:

| Puerto | Quién lo usa |
|---|---|
| 3000 | chat (fijo) |
| 4000 | LiteLLM (fijo) |
| 8080 | modelo principal: el **primero** que eliges en `up`, o el de `use` |
| 8081, 8082… | los demás modelos, en el **orden** en que los eliges en `up` o los añades con `add` |

Ejemplo: `gufo-stack up qwen27-q4 qwen4-35b-a3b-q4` deja Qwen3.8 en 8080 y Qwen4 en 8081.
Al quitar una instancia, las siguientes bajan de puerto. No se comprueba si el puerto está
ocupado por otro programa. `gufo-stack ps` muestra la asignación actual.

A través de LiteLLM (4000) no importa el puerto: se pide el modelo por nombre, `gufo/<id>`.

## Alias y autocompletado (zsh)

En `~/.zshrc`:

    alias gufo-stack="$HOME/gufo/stack/gufo-stack.exe"
    alias strix-serve="$HOME/gufo/stack/strix-serve.exe"
    source "$HOME/gufo/stack/completion.zsh"

Abre una terminal zsh nueva (o ejecuta `source ~/.zshrc` estando en zsh). Entonces
`gufo-stack <Tab>` propone los comandos, y `gufo-stack use <Tab>`, `add`, `remove`, `logs`…
proponen los modelos. `strix-serve <Tab>` propone los suyos (además de `doctor`,
`component` y `profile`, y las opciones de `up`). En los ejemplos de abajo,
`gufo-stack` es el binario compilado.

## Empezar

    cd ~/gufo/stack
    gufo-stack up          # lista los modelos instalados y eliges cuales levantar
    gufo-stack up all      # todos, sin preguntar
    gufo-stack up qwen4-35b-a3b-q4 qwen27-q4   # esos; el primero es el principal
    gufo-stack status      # qué está corriendo
    gufo-stack down        # detener todo (los datos se conservan)

En el menú, escribe los números separados por espacio (el primero es el principal),
`a` para todos o Enter para cancelar. Los que no elijas se detienen. Si no hay ningún
modelo instalado, te indica cómo descargar uno. Con `autostart`, al iniciar sesión se
levanta la última selección sin preguntar.

El menú también pregunta si levanta el chat (Open WebUI); la respuesta queda guardada
(archivo `chat`) y los `up` sin menú y `autostart` la respetan. Para cambiarla sin abrir
el menú: `gufo-stack chat on|off`.

La primera cuenta que se crea en el chat es la administradora.
El usuario y las claves de LiteLLM se ven con `gufo-stack keys`.

Tras reiniciar el PC hay que ejecutar `gufo-stack up`, salvo que actives
`gufo-stack autostart on` (arranca al iniciar sesión).

## Modelos

    gufo-stack models              # listar (--registry incluye extensiones)
    gufo-stack install <id>        # descargar
    gufo-stack use <id>            # cambiar el modelo principal
    gufo-stack rm <id>             # borrar del disco

En LiteLLM y en el chat cada modelo levantado se llama `gufo/<id>`, por ejemplo
`gufo/qwen27-q4`; `up` los registra y lo confirma. El chat se conecta solo a LiteLLM.
El acceso directo al modelo principal (puerto 8080) también acepta `local`, que es lo
que usa OpenCode. El stack solo sirve **modelos de texto**: voz, imagen, embeddings y
reranking aparecen en la lista pero no funcionan con `use` ni con `add`.

Orientación para 96 GB de memoria de GPU:

| Modelo | Descarga | Nota |
|---|---|---|
| `qwen4-35b-a3b-q4` | 37 GB | probado |
| `qwen27-q4` | 20 GB | probado |
| `qwen27-q8`, `qwen4-35b-a3b-q8`, `inkling-2-mini` | 34, 63, 19 GB | sin probar |
| `flash-next-q4`, `deepseek41`, `minimax-h3` | más de 100 GB | no caben enteros en la GPU |

### Modelos propios (no vienen de `gufo-stack install`)

Cualquier GGUF se puede usar aunque Gufo no lo registre: créate una carpeta en
`~/gufo/models/<id>/`, copia ahí el `.gguf` de pesos (si viene dividido en
varias partes, cópialas todas; sin dflash ni mmproj) y usa `gufo-stack use <id>` o
`gufo-stack add <id>` como con cualquier otro. `gufo-stack models` los lista aparte y
`gufo-stack rm <id>` borra la carpeta.

Instalado así (de [Rumiii/Qwen4-35B-A3B-Fable-5-Coder-GGUF](https://huggingface.co/Rumiii/Qwen4-35B-A3B-Fable-5-Coder-GGUF), finetune de Qwen4-35B-A3B para código y tool-calling, solo texto):

Probadas y **borradas** (no cargan en Gufo): `fable5-coder-q4` (Q4_K_M,
34 GiB — `token_embd` en Q4_K y `per_layer` en Q5_0, tipos que el loader
rechaza) y `fable5-coder-q6` (Q6_K, 48 GiB — el loader exige F32/BF16/Q8_0 en
los tensores SSM del GDN y esa cuantización los trae en Q6_K). Ambas sirven
para llama.cpp/Ollama.

De las 17 cuantizaciones del repo, la **única compatible con Gufo es Q8_0**
(60 GB): mantiene los SSM en F32/Q8_0 y el resto en Q8_0 (aceptado en
expertos, mixers y densos). Necesita el mismo parche de cabecera 4D
(`tools/gguf_fix_dims.py`) y unos 62 GB de GPU, así que va como modelo
principal con contexto ≤256k, no junto al actual. Comparte el drafter DFlash2
de `qwen4-35b-a3b-q4` (enlace simbólico).

<details>
<summary>El parche de cabecera 4D</summary>

El cargador de Gufo (`qwen4exp_model`) exige `ndim==2` en `token_embd.weight`
y tipos concretos por tensor (estilo Unsloth). Todos los GGUF de ese repo
salen con los 912 tensores en 4D (`cols, rows, 1, 1`). Para `fable5-coder-q6`
se parcheo solo la cabecera (quitar los unos finales y desplazar los offsets;
los datos no se tocan) con `tools/gguf_fix_dims.py`; la cabecera original
queda en `*.gguf.hdr.bak` de cada parte. El parche funciona (el loader pasa
la validación de forma y llega a los tipos), pero Q6_K muere después en los
tensores SSM.

Uso (un fichero por invocación; en un GGUF dividido, una vez por parte):

    # 1. Prueba en seco: no escribe nada; muestra los tensores recortados,
    #    los ndim nuevos y el desplazamiento (shift) que aplicaría
    python3 tools/gguf_fix_dims.py ~/gufo/models/<id>/<archivo>.gguf

    # 2. Aplicar: reescribe solo la cabecera, in-place, y guarda la
    #    original en <archivo>.gguf.hdr.bak (si ya existe, no lo pisa)
    python3 tools/gguf_fix_dims.py --apply ~/gufo/models/<id>/<archivo>.gguf
    python3 tools/gguf_fix_dims.py --apply ~/gufo/models/<id>/<archivo>-00002-of-00002.gguf

- `--force` salta el aviso de offsets fuera de la sección de datos (fichero
  truncado de prueba); en un GGUF completo no debería hacer falta.
- Para deshacer: restaura solo los primeros bytes, sin truncar el fichero:
  `dd if=<archivo>.gguf.hdr.bak of=<archivo>.gguf conv=notrunc`
  (un `cp` del `.hdr.bak` destruiría los datos del modelo).
- Tras parchear, carga el modelo con `gufo-stack use <id>` o `add <id>` para
  comprobar que Gufo lo acepta.

</details>

Sampling recomendado por el autor del modelo: con thinking (`reasoning_effort`
`high`/`xhigh`), `temperature=1.0, top_p=0.95, top_k=20`; sin thinking (`off`),
`temperature=0.7, top_p=0.80, top_k=20, presence_penalty=1.5`.

### Varios modelos a la vez

    gufo-stack add <id> [contexto]   # otra instancia de Gufo con ese modelo
    gufo-stack remove <id>           # detenerla
    gufo-stack ps                    # modelos elegidos, estado, contexto y puerto

### Métricas (tok/s)

    gufo-stack metrics

Lee el `/metrics` de cada instancia en marcha y muestra una fila por modelo:

| Columna | Significado |
|---|---|
| GEN | tokens/s de generación (instantánea, último segmento) |
| MEDIA | tokens/s de generación desde el arranque |
| PROMPT | tokens/s de procesado de prompt |
| DRAFT | % de aceptación del drafter especulativo (DFlash2/lookup) |
| KV | % de uso de la caché KV |
| PET | peticiones en curso |

Para ver tok/s de una sola petición, el propio cliente OpenAI suele imprimirlos
(`usage.completion_tokens / segundos`); `metrics` sirve para vigilar el stack en
general o comparar modelos.

### Comandos de gufo

    gufo-stack gufo <comando>   # cualquier comando de gufo, con GPU

Ejecuta `gufo` dentro del contenedor con acceso a la GPU y a `~/gufo/models`
(montado en `/models`); funciona con comandos interactivos (`chat`, `prompt`)
y con los que no expone el stack: `diagnose`, `bench`, `eval`, `transcribe`,
`speak`, `decide`, `video`, `extension`, `model clean`…

    gufo-stack gufo diagnose
    gufo-stack gufo model clean          # lista basura en models/ (borrar: --delete)
    gufo-stack gufo bench --model /models/qwen4-35b-a3b-q4/Qwen4-35B-A3B-Q4_K_M.gguf

Ver [Cómo se eligen los puertos](#cómo-se-eligen-los-puertos).

- Qwen4 35B + Qwen3.8 27B usan unos 69 de 96 GB recién cargados, y crece con
  conversaciones largas. Un tercero tendría que ser pequeño.
- Con varias instancias, la caché en RAM de cada una se limita a 4 GB
  (variable `CACHE_RAM_BYTES`).

### Contexto

Al usar el menú de `up`, para cada modelo elegido pregunta el contexto. Enter deja el que
tenía (256k la primera vez). Acepta `32k`, `128k`, `1m` o un número de tokens (máximo `1m`).

| Modelo | Máximo |
|---|---|
| `qwen4-35b-a3b-q4` | 1m (cargó; reserva unos 23 GB para el contexto) |
| `qwen27-q4` | 256k (con más, Gufo no lo carga) |
| otros | sin probar |

Con Qwen4 a 1m, puede que no quepa un segundo modelo.

Sin menú:

    gufo-stack up qwen4-35b-a3b-q4:128k qwen27-q4:32k   # uno por modelo
    gufo-stack up -c 64k all                            # el mismo para todos
    gufo-stack add qwen27-q4 32k

El contexto se recuerda por modelo (archivo `contexts`). No se ha probado una
conversación que llene 256k ni 1m.

## OpenCode

Configurado en `~/.config/opencode/opencode.jsonc` para usar el modelo principal
directamente en el puerto 8080 (copia anterior: `opencode.jsonc.bak`).
OpenCode tiene `limit.context` en 262144. Si levantas el modelo principal con menos,
baja ese valor o las conversaciones largas fallarán.

## Compartir en la red local

Por defecto los puertos del stack se publican en toda la red local: otros
equipos pueden usar el chat, LiteLLM y los modelos directamente con la IP del
host. `gufo-stack ps` muestra la columna RED LOCAL con esas direcciones.

    gufo-stack lan off    # volver a escuchar solo en 127.0.0.1
    gufo-stack lan on     # volver a publicar en la red local

- La elección queda guardada (archivo `lan`) y la respeta el próximo `up`;
  `lan on|off` además reinicia lo que esté corriendo para aplicarla en el momento.
- Con firewalld activo hay que abrir los puertos para que conecten:

      sudo firewall-cmd --permanent --add-port=3000/tcp --add-port=4000/tcp --add-port=8080-8099/tcp
      sudo firewall-cmd --reload

- La API exige clave (ver `keys`) y el chat pide cuenta, pero el acceso directo
  al modelo (8080, 8081…) no lleva autenticación: en una red que no controlas,
  usa `lan off`.

## Compartir por Cloudflare

    gufo-stack share         # publica el chat; si está apagado, publica la API
    gufo-stack share api     # publica LiteLLM (API y panel /ui)
    gufo-stack unshare       # cortar el acceso público

- Cada `share` crea una dirección temporal `*.trycloudflare.com`.
- Hay **un solo túnel**: `share api` sustituye al del chat, y viceversa.
- Si el chat está apagado, `share` sin destino publica la API (ver `chat on|off`).
- Antes de publicar, crea tu cuenta de administrador en el chat.
- El registro del chat está cerrado: las demás cuentas se crean desde su panel de administración.
- En la API, no compartas la clave maestra: crea una clave por persona o aplicación
  en el panel (*Virtual Keys*).

Dominio propio: crea un túnel en Cloudflare, pon su token en `TUNNEL_TOKEN=` en `.env`
y configura allí el destino `http://stack-webui:8080` (chat) o `http://stack-litellm:4000` (API).

## Problemas

    gufo-stack logs gufo              # también: litellm, webui, db, tunnel
    gufo-stack logs gufo-qwen27-q4    # una instancia adicional

- *Puerto 8080 ocupado:* no ejecutes a mano `podman run … gufo serve` con el stack arrancado.
- *Un modelo no carga:* `use` vuelve al anterior y `add` retira la instancia nueva.
- *Gufo no ve la GPU:* `sudo setsebool -P container_use_devices true` permite que los
  contenedores usen dispositivos (afecta a **todos** los contenedores del PC).

## Probado en

Pruebas hechas el 16, 17 y 18 de diciembre de 2026.

| Componente | Versión o dato |
|---|---|
| Sistema | Fedora Linux 45 (Workstation), kernel 7.3.9-300.fc45.x86_64 |
| CPU / GPU | AMD Ryzen AI Max+ 395, Radeon 8060S (gfx1151) |
| Memoria | 96 GB asignados a la GPU en BIOS; unos 31 GB para el sistema |
| Podman | 6.2.1 (rootless, `crun`) |
| Gufo | 0.43.0 (imagen de contenedor, ROCm 10.1.0) |
| Otros | zsh 5.9.2, OpenCode 2.5.1, linux-firmware 20261124 |
| SELinux | Enforcing, `container_use_devices` activado |

### Ajustes del sistema que se hicieron

- Usuario en los grupos `video` y `render` (ya lo estaba).
- Memoria bloqueada sin límite, en `/etc/systemd/system/user@.service.d/memlock.conf`
  y `/etc/security/limits.d/90-gufo.conf`. El stack arrancó sin haber reiniciado todavía.
- `container_use_devices` se activó, aunque `gufo diagnose` ya veía la GPU sin él.
  El stack no se ha probado con ese ajuste desactivado.

`gufo diagnose` dio el equipo como compatible, con dos avisos: límite GTT bajo
(no se cambió) y NPU no accesible (no se usa).

### Resultados

| Prueba | Resultado |
|---|---|
| Qwen3.8 27B sin aceleración | 12,3 tokens/s |
| Qwen3.8 27B con DFlash2 | 34 a 42 tokens/s |
| Qwen4 35B con DFlash2 | unos 92 tokens/s |
| Los dos a la vez, una petición a cada uno | unos 58 (Qwen4) y 24 (Qwen3.8) tokens/s |
| API de LiteLLM sin clave | rechazada (401) |
| Cloudflare, chat y API | accesibles desde la dirección pública |
| Contexto 256k | cargaron los dos modelos |
| Contexto 1m | carga Qwen4; Qwen3.8 no |

Son pruebas sueltas con preguntas distintas, no un benchmark: sirven de orientación.

**Sin probar:** arranque tras reiniciar el PC, `autostart`, túnel con dominio propio,
envío de imágenes, herramientas de OpenCode y conversaciones que llenen el contexto.

`strix-serve` sí se probó de punta a punta con Gufo (`up`, `down`, `status`, `ps`,
`metrics`, `doctor`, `component`, `profiles` y peticiones directas y a través de
LiteLLM). Halogen solo con `--dry-run` y `doctor`: la primera vez descarga ~118 GiB.

## strix-serve

`strix-serve.exe` es el mismo stack, con **dos motores de inferencia** y piezas
opcionales. Comparte estado y units con `gufo-stack` (misma carpeta y mismos
`~/.config/containers/systemd/stack*`), así que puedes usar los dos y el que
levantes a mano es el que encuentra el otro.

| Motor | Imagen | Pesos | Notas |
|---|---|---|---|
| `gufo` | `ghcr.io/gufo-org/toolboxes/gufo-runtime:latest` | `.gguf` en `~/gufo/models` | el de siempre; admite varias instancias |
| `halogen` | `ghcr.io/peonist-ai/halogen-flash-server:0.23.9` | `.hgn` en `~/halogen-models` | Qwen3.8-Flash-Next y derivados; **un solo proceso** |

### Empezar

    alias strix-serve="$HOME/gufo/stack/strix-serve.exe"
    strix-serve doctor                    # comprobaciones de la máquina
    strix-serve up                        # repite el motor y modelo de la última vez
    strix-serve up                        # con gufo activo, abre el menú de modelos
    strix-serve up qwen4-35b-a3b-q4       # gufo con ese modelo
    strix-serve up --halogen              # halogen; la 1ª vez descarga ~118 GiB
    strix-serve status | ps | metrics
    strix-serve down

### Los dos motores

Solo puede haber uno a la vez: comparten la GPU y la memoria unificada. `up`
detecta quién la ocupa (también un `gufo-stack` levantado a mano), lo para y
arranca el motor pedido. Si otro proceso tiene abierto `/dev/kfd`, lo lista y
pregunta; sin terminal hace falta `--force`.

- `up --halogen [repo_o_fichero]`: el modelo es un repo de Hugging Face (se
  descarga en `~/halogen-models`) o un `.hgn` que ya esté ahí.
- `up --halogen --npu`: además sirve modelos pequeños en la NPU (`decider-0.8b`,
  embeddings, reranker, guardia…) tras el mismo puerto. Exige el reloj de
  fábrica sostenido (unidad `halogen-fabric-clock`); `doctor --npu` lo comprueba.
- `up <modelo>` vuelve a Gufo. `use` y `add` solo existen con Gufo.

**Con Halogen no se puede levantar más de un proceso a la vez.** El servidor se
queda con la GPU y la memoria unificada (los pesos de Flash-Next ocupan ~68 GiB
fijados en RAM), así que no hay instancia adicional ni segundo motor: `add` lo
impide y `up --halogen` suelta las instancias de Gufo que hubiera. Si quieres
varios modelos a la vez, usa Gufo (`up qwen4-35b-a3b-q4 qwen27-q4`).

Halogen escucha en 8731 dentro del contenedor y se publica en el puerto del
stack (8080), así que LiteLLM y el chat no se enteran del cambio. El nombre con
que aparece en la API es el que reporta el propio servidor
(`halogen-qwen3.8-flash-next`); `up` lo lee de `/v1/models` y se lo pasa a
LiteLLM. La primera vez tarda: descarga los pesos y luego carga ~68 GiB.

### Componentes opcionales

Además del motor, el stack son cuatro piezas; cualquiera se apaga:

    strix-serve component             # estado de las cuatro
    strix-serve component webui off   # sin chat
    strix-serve component litellm off
    strix-serve component db off      # LiteLLM arranca sin claves guardadas
    strix-serve component tunnel off  # sin Cloudflare

Apagar `litellm` desactiva también el chat (no tiene adónde apuntar).

### Perfiles

    strix-serve profiles add rapido gufo qwen4-35b-a3b-q4 32768
    strix-serve profiles add flash halogen peonist-ai/halogen-qwen3.8-flash-next 262144
    strix-serve profiles              # listar
    strix-serve up --profile rapido

Cada línea del archivo `profiles`: `nombre motor modelo ctx npu puerto`, con `-`
para lo que no lleve.

### Opciones de up

| Opción | Qué hace |
|---|---|
| `-c, --ctx 128k` | contexto (admite `32k`, `1m`, `262144`) |
| `--port 8081` | puerto de la API del motor principal |
| `--halogen` / `--gufo` | elige motor |
| `--npu` | modelos pequeños en la NPU (solo Halogen) |
| `--halo-model <m>` | repo de HF o `.hgn` de Halogen |
| `--chat` / `--no-chat` | fuerza el chat sin abrir el menú |
| `--dry-run` | imprime la unidad Quadlet generada y no levanta nada |
| `--force`, `--yes` | no pregunta: libera la GPU aunque haga falta matar procesos |

### doctor

`strix-serve doctor` comprueba sin levantar nada: `/dev/kfd` y permisos, grupos
`render`/`video`, nodos de render, GTT y carve-out de VRAM, límite TTM, RAM
disponible y si el modelo cabe, NPU (`accel0`, `amdxdna`, IOMMU, reloj de
fábrica), podman, puerto, SELinux (`container_use_devices`), `memlock` y el
enlace con LiteLLM. Sale con 1 si hay algún `[error]`.

### Estado y diferencias con gufo-stack

- Mismo estado en la misma carpeta (`model`, `extra`, `contexts`, `chat`, `lan`)
  más `engine`, `npu`, `port`, `served`, `halo-model`, `components` y `profiles`.
- `up` sin argumentos repite el motor de la última vez; con Gufo activo abre el
  menú, como antes.
- Correcciones heredadas: `installed()` ya no lista `.` y `..` como modelos, y
  la parada de units va una a una (con varias en el mismo `systemctl`, una unit
  inexistente aborta la cola entera).
- El prototipo en Python está en `strix-serve/`: referencia de comportamiento,
  sin mantener.

## Archivos

| Ruta | Contenido |
|---|---|
| `strix-serve.exe` | el stack con dos motores (Gufo y Halogen), mismo formato Cosmopolitan. Es el que se mantiene: [strix-serve](#strix-serve) |
| `strix-serve.c` | fuente de `strix-serve.exe`. Recompilar: `cosmocc -O2 -o strix-serve.exe strix-serve.c` |
| `gufo-stack.exe` | el stack original, un solo archivo: corre en Linux, Windows y macOS sin dependencias. El alias `gufo-stack` de zsh apunta aquí |
| `gufo-stack.c` | fuente de `gufo-stack.exe`. Recompilar: `cosmocc -O2 -o gufo-stack.exe gufo-stack.c` (toolchain instalada en `~/.local/opt/cosmocc`, en el PATH; descarga en <https://github.com/jart/cosmopolitan/releases>) |
| `strix-serve/` | prototipo en Python de `strix-serve` (referencia, sin mantener) |
| `tools/gguf_fix_dims.py` | parchea la cabecera de GGUF con tensores 4D (ver [modelos propios](#modelos-propios-no-vienen-de-gufo-stack-install)) |
| `completion.zsh` | autocompletado de zsh |
| `contexts` | contexto recordado de cada modelo |
| `.env` | **secretos**: no lo compartas |
| `db.env`, `litellm.env`, `webui.env`, `litellm.yaml` | se regeneran solos; no los edites |
| `model`, `extra` | modelo principal e instancias adicionales |
| `chat` | si el chat (Open WebUI) se levanta o no (`on`/`off`) |
| `lan` | si los puertos se publican en la red local o solo en localhost (`on`/`off`) |
| `engine`, `halo-model`, `served`, `npu`, `port` | estado de strix-serve: motor, modelo de Halogen, nombre servido, NPU y puerto |
| `components`, `profiles` | qué piezas del stack están encendidas y los perfiles de arranque |
| `~/.config/containers/systemd/stack*` | servicios generados |
| `~/gufo/models` | modelos descargados |
| `~/halogen-models` | pesos de Halogen (se descargan en el primer arranque) |
| volúmenes `stack-db`, `stack-webui` | datos de LiteLLM y del chat |
