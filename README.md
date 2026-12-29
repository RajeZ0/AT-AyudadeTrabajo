# AT - AyudadeTrabajo

Asistente de escritorio flotante para Windows que escucha el audio del sistema en tiempo real y genera respuestas estructuradas para entrevistas de trabajo basadas en tu currículum y la vacante objetivo.

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB)
![Plataforma](https://img.shields.io/badge/Plataforma-Windows%20WASAPI-0078D6)
![Interfaz](https://img.shields.io/badge/Interfaz-PySide6%206.12.0-41CD52)
![IA](https://img.shields.io/badge/IA-google--genai%203.6.1-4285F4)
![Pruebas](https://img.shields.io/badge/Pruebas-29%20pytest-2EA043)

## Índice

- [Qué es y qué problema resuelve](#qué-es-y-qué-problema-resuelve)
- [Mapa general del proyecto](#mapa-general-del-proyecto)
- [Arquitectura](#arquitectura)
- [Flujo principal de uso](#flujo-principal-de-uso)
- [Estructura de carpetas](#estructura-de-carpetas)
- [Requisitos previos](#requisitos-previos)
- [Instalación y ejecución](#instalación-y-ejecución)
- [Variables de entorno](#variables-de-entorno)
- [Ejemplos de uso](#ejemplos-de-uso)
- [Solución de problemas frecuentes](#solución-de-problemas-frecuentes)
- [Cómo contribuir, autores y licencia](#cómo-contribuir-autores-y-licencia)

---

## Qué es y qué problema resuelve

**AT - AyudadeTrabajo** es una aplicación de escritorio de baja latencia pensada para candidatos que participan en entrevistas laborales por videollamada en Windows (por ejemplo, en Microsoft Teams, Zoom, Google Meet, WhatsApp Desktop o navegadores).

Durante una entrevista en vivo es común olvidar métricas, perder el orden al contar un proyecto o dudar sobre qué metodología usar para responder. Esta herramienta resuelve ese problema de la siguiente manera:

- **Captura de audio del sistema sin cables virtuales:** utiliza **WASAPI Loopback** (interfaz nativa de Windows que graba el sonido que sale por tus audífonos o bocinas) a través de `PyAudioWPatch`.
- **Detección automática de preguntas:** incorpora un **VAD** (*Voice Activity Detection*, detector de actividad de voz) basado en **RMS** (*Root Mean Square*, medida de volumen promedio de la señal) calculado con `numpy`. Cuando detecta voz seguida de una pausa, envía el audio automáticamente sin presionar teclas.
- **Respuestas basadas solo en tu experiencia real:** permite cargar tu **CV** (currículum vítae en formato **PDF** o texto plano) y pegar la descripción de la vacante. El modelo clasifica la pregunta y estructura la respuesta en bloques claros en español o inglés usando únicamente hechos de tu CV.
- **Metodologías de entrevista integradas:**
  - Pregunta conductual: método **STAR** (*Problema*, *Qué resolví*, *Cómo*, *Resultado*).
  - Pregunta técnica: *Idea clave*, *Cómo lo haría*, *Ejemplo de mi CV*.
  - Pregunta sobre ti: *Presente*, *Pasado*, *Futuro*.
  - Pregunta motivacional: *Por qué la empresa*, *Qué aporto*, *Evidencia*.
- **Ventana flotante tipo teleprompter:** construida con **PySide6** (biblioteca de interfaces gráficas para Python basada en Qt), con opción de mantenerse siempre encima de otras ventanas (*Always-on-Top*), historial navegable de respuestas y captura de pantalla opcional para ejercicios técnicos.

[PENDIENTE: capturas de pantalla o video de demostración de la interfaz en ejecución]

[Volver al inicio](#at---ayudadetrabajo)

---

## Mapa general del proyecto

El siguiente diagrama muestra los módulos principales de la aplicación y cómo se agrupan desde la entrada de audio y archivos hasta la generación de respuestas.

```mermaid
flowchart TD
    A["Usuario en entrevista (Windows)"] --> B["Interfaz flotante PySide6 (src/ui.py)"]
    C["Audio del sistema (WASAPI Loopback)"] --> D["Captura y VAD (src/audio.py)"]
    E["CV en PDF/TXT y Vacante (src/cv_loader.py)"] --> F["Configuración local (src/config.py)"]
    G["Atajos globales (src/hotkeys.py)"] --> B
    H["Captura de pantalla opcional (src/screen.py)"] --> B
    D --> B
    F --> B
    B --> I["Constructor de prompts (src/prompts.py)"]
    I --> J["Cliente Gemini con streaming (src/ai_client.py)"]
```

[Volver al inicio](#at---ayudadetrabajo)

---

## Arquitectura

La aplicación ejecuta la interfaz en el hilo principal y delega la captura de audio, los atajos del teclado y las llamadas de red a hilos secundarios (**QThread** para tareas de IA y diagnóstico, y hilos en segundo plano para audio y teclado). De este modo la ventana nunca se congela durante una llamada.

El siguiente diagrama muestra cómo se comunican los componentes internos en tiempo de ejecución.

```mermaid
flowchart LR
    Audio["LoopbackAudioCapture (src/audio.py)"] -->|"Señales de nivel y segmento WAV"| Bridge["SignalBridge (src/ui.py)"]
    Hotkeys["GlobalHotkeyManager (src/hotkeys.py)"] -->|"Señales Ctrl+Shift+A/R/S/X"| Bridge
    Screen["capture_screen_jpeg (src/screen.py)"] -->|"Imagen JPEG opcional"| UI["MainWindow (src/ui.py)"]
    Bridge --> UI
    Config["AppConfig (src/config.py)"] -->|"CV, vacante y ajustes"| UI
    UI -->|"Lanza tarea asíncrona"| Worker["AIStreamWorker QThread (src/ui.py)"]
    Worker -->|"Solicita respuesta"| Client["GeminiAssistantClient (src/ai_client.py)"]
    Client -->|"Texto en streaming y bloques"| UI
```

**Persistencia local sin base de datos:** el proyecto no utiliza motor de base de datos. Guarda la configuración en el archivo `.env`, el texto del currículum en `cv_text.txt`, la descripción del puesto en `vacancy_text.txt` y los registros de diagnóstico rotativos en `logs/app.log`.

<details>
<summary>Detalles técnicos internos (buffer circular, VAD adaptativo y respaldo de modelos)</summary>

- **Normalización de audio:** el audio capturado por WASAPI Loopback se mezcla a un canal (mono) y se remuestrea a **16 kHz** en formato **PCM de 16 bits** dentro de `CircularAudioBuffer` (capacidad por defecto de 25 segundos).
- **VAD con piso de ruido adaptativo:** `VoiceActivityDetector` estima el ruido ambiental en reposo para evitar que el zumbido de una llamada bloquee la detección de pausas. Además, tolera ruidos breves de 100 ms (como una respiración o clic) durante una pausa antes de cancelar el disparo automático.
- **Cola pendiente sin traslapes:** si llega un nuevo disparo automático mientras una respuesta ya está en curso, la aplicación guarda una solicitud pendiente y la ejecuta apenas concluye la respuesta actual.
- **Respaldo automático de modelos (failover):** `GeminiAssistantClient` envía el audio directamente en **streaming** (recepción progresiva de texto conforme se genera) usando el SDK oficial `google-genai`. Si el modelo configurado responde con error HTTP `404`, `429` (límite de cuota) o `503` (alta demanda), cambia automáticamente entre `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, `gemini-3.6-flash` y `gemini-3.8-flash`.

</details>

[Volver al inicio](#at---ayudadetrabajo)

---

## Flujo principal de uso

El siguiente diagrama de secuencia muestra paso a paso qué ocurre desde que el entrevistador hace una pregunta hasta que los bloques de respuesta aparecen en pantalla.

```mermaid
sequenceDiagram
    participant Entrevistador as "Entrevistador (Audio Windows)"
    participant Audio as "LoopbackAudioCapture"
    participant UI as "MainWindow (PySide6)"
    participant Worker as "AIStreamWorker (QThread)"
    participant Gemini as "API de Google Gemini"

    Entrevistador->>Audio: "Formula pregunta hablada"
    Audio->>Audio: "Guarda en buffer circular (25 s) y detecta pausa (VAD)"
    Audio->>UI: "Notifica segmento detectado"
    UI->>Worker: "Envía últimos 15 s en WAV + CV + vacante"
    Worker->>Gemini: "Solicita respuesta en streaming"
    Gemini-->>Worker: "Devuelve fragmentos de texto estructurado"
    Worker-->>UI: "Actualiza método, proyecto y bloques en vivo"
    UI->>UI: "Guarda respuesta en el historial navegable"
```

[Volver al inicio](#at---ayudadetrabajo)

---

## Estructura de carpetas

A continuación se muestra el árbol real de archivos incluidos en el repositorio y la función de cada elemento.

```text
AT-AyudadeTrabajo/
├── .env.example              # Plantilla de variables de entorno sin secretos
├── .gitignore                # Exclusiones de Git (.env, CV local, logs, entorno virtual)
├── README.md                 # Documentación principal del proyecto
├── build_exe.bat             # Script de Windows para compilar un ejecutable con PyInstaller
├── main.py                   # Punto de entrada: inicializa logs, configuración y ventana
├── requirements.txt          # Dependencias de Python con versiones fijadas
├── run.bat                   # Lanzador de Windows con doble clic usando el entorno virtual
├── src/
│   ├── __init__.py           # Metadatos y versión del paquete
│   ├── ai_client.py          # Cliente streaming google-genai, failover y prueba de conexión
│   ├── audio.py              # Captura WASAPI Loopback, buffer circular 25 s y VAD con numpy
│   ├── config.py             # Carga y guardado de .env, cv_text.txt, vacancy_text.txt y logs
│   ├── cv_loader.py          # Extractor de texto para archivos CV en PDF, TXT y MD
│   ├── hotkeys.py            # Registro de atajos globales en segundo plano con pynput
│   ├── prompts.py            # Prompts del coach de entrevistas y analizador de bloques
│   ├── screen.py             # Captura de pantalla opcional en JPEG con mss y Pillow
│   └── ui.py                 # Interfaz PySide6, diálogos de CV/Vacante y Configuración
└── tests/
    ├── __init__.py           # Paquete de pruebas automatizadas
    ├── test_audio.py         # Pruebas de buffer circular, remuestreo, VAD y grabador
    ├── test_cv_loader.py     # Pruebas de lectura de CV en PDF y texto plano
    ├── test_prompts_and_ai.py # Pruebas de prompts, analizador de bloques y cliente con mocks
    └── test_ui_smoke.py      # Pruebas de interfaz PySide6 en modo sin pantalla (offscreen)
```

[Volver al inicio](#at---ayudadetrabajo)

---

## Requisitos previos

- **Sistema operativo:** Windows 10 u 11 de 64 bits (requerido por `PyAudioWPatch` para captura nativa WASAPI Loopback).
- **Python:** versión **3.11 o superior** (verificado en **Python 3.12.10**).
- **Clave de API de Google Gemini:** necesaria para las llamadas al modelo mediante `google-genai`.
- **Dispositivo de salida de audio activo:** audífonos o bocinas habilitados en Windows donde suene la videollamada.
- **Conexión a internet:** requerida para el envío de audio y la recepción de respuestas en streaming.

[Volver al inicio](#at---ayudadetrabajo)

---

## Instalación y ejecución

<details open>
<summary>Windows (PowerShell) - Instalación paso a paso</summary>

1. **Clonar el repositorio y entrar a la carpeta:**

```powershell
git clone https://github.com/RajeZ0/AT-AyudadeTrabajo.git
cd AT-AyudadeTrabajo
```

Resultado esperado: se crea la carpeta `AT-AyudadeTrabajo` con todos los archivos del proyecto.

2. **Crear y activar el entorno virtual (espacio aislado de paquetes de Python):**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Resultado esperado: el indicador de la terminal muestra `(.venv)` al inicio de la línea.

3. **Instalar las dependencias con versiones fijadas:**

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Resultado esperado: se instalan `PySide6`, `PyAudioWPatch`, `google-genai`, `mss`, `Pillow`, `pynput`, `python-dotenv`, `numpy`, `pypdf`, `pytest` y `pyinstaller` sin errores.

4. **Configurar el archivo de variables de entorno:**

```powershell
Copy-Item .env.example .env
```

Abre `.env` con un editor de texto y coloca tu clave real en `GEMINI_API_KEY`.

5. **Ejecutar la aplicación:**

```powershell
.\.venv\Scripts\python.exe main.py
```

También puedes abrirla con doble clic usando el archivo `run.bat` (usa `.venv\Scripts\pythonw.exe` para ocultar la consola).

Resultado esperado: se abre la ventana flotante **Coach de Entrevistas** centrada en pantalla con estado `Escuchando` y se genera el archivo `logs/app.log`.

</details>

<details>
<summary>Windows - Compilar ejecutable independiente (.exe) con PyInstaller</summary>

**PyInstaller** empaqueta el intérprete de Python y las dependencias en un archivo ejecutable único. Para generarlo, ejecuta `build_exe.bat` con doble clic o desde PowerShell:

```powershell
.\build_exe.bat
```

Resultado esperado: se crea el archivo `dist\LiveEnglishAssist.exe` y se copian `.env` y `.env.example` junto al ejecutable si existen en la raíz.

</details>

<details>
<summary>Linux y macOS - Estado de compatibilidad</summary>

Actualmente Linux y macOS **no están soportados** para la captura de audio del sistema porque el módulo `src/audio.py` depende de `PyAudioWPatch` y de la arquitectura WASAPI Loopback exclusiva de Windows.

</details>

[Volver al inicio](#at---ayudadetrabajo)

---

## Variables de entorno

Las variables se leen desde el archivo `.env` en la raíz del proyecto (o desde el diálogo **Configuración** dentro de la interfaz, que las guarda automáticamente). Nunca subas tu archivo `.env` real al repositorio.

| Variable | Obligatoria | Valor por defecto | Descripción |
| :--- | :--- | :--- | :--- |
| `GEMINI_API_KEY` | Sí | *(vacío)* | Clave de API de Google Gemini para generar respuestas. |
| `GEMINI_MODEL` | No | `gemini-3.5-flash-lite` | Modelo principal de Gemini a utilizar antes del respaldo automático. |
| `INTERVIEW_LANGUAGE` | No | `es` | Idioma inicial de las respuestas y de la interfaz (`es` o `en`). |
| `CV_FILENAME` | No | *(vacío)* | Nombre del último archivo de CV cargado desde la interfaz. |
| `AUTO_MODE` | No | `true` | Activa (`true`) o desactiva (`false`) el disparo automático por detección de voz y pausa. |
| `VAD_RMS_THRESHOLD` | No | `0.0120` | Umbral base de volumen RMS para distinguir voz del silencio. |
| `VAD_MIN_SPEECH_SEC` | No | `0.80` | Duración mínima de voz (en segundos) antes de aceptar una pausa como pregunta. |
| `VAD_SILENCE_PAUSE_SEC` | No | `0.80` | Segundos de silencio tras la voz para disparar la respuesta automática. |
| `AUDIO_BUFFER_SECONDS` | No | `25.0` | Duración máxima (en segundos) del buffer circular de audio en memoria. |
| `HOTKEY_ANSWER_SECONDS` | No | `20.0` | Segundos recientes de audio que envía el atajo manual `Ctrl+Shift+A`. |
| `REQUEST_TIMEOUT_SEC` | No | `25.0` | Tiempo máximo de espera (en segundos) para solicitudes a la API de Gemini. |
| `ALWAYS_ON_TOP` | No | `true` | Mantiene la ventana flotante encima de las demás aplicaciones al iniciar. |
| `WINDOW_OPACITY` | No | `0.96` | Nivel de opacidad de la ventana (rango válido entre `0.55` y `1.00`). |

[Volver al inicio](#at---ayudadetrabajo)

---

## Ejemplos de uso

### 1. Cargar tu CV y la vacante en tiempo real

1. Abre la aplicación con `run.bat`.
2. Haz clic en el botón **CV** en la barra superior.
3. Pulsa **Subir CV (PDF / TXT)** para seleccionar tu archivo local; el texto se extrae de inmediato.
4. Pega la descripción del puesto en el campo **Vacante objetivo** y pulsa **Guardar y Aplicar**.

Los datos quedan guardados localmente en `cv_text.txt` y `vacancy_text.txt` (excluidos de Git) y se aplican al instante sin reiniciar.

### 2. Uso automático durante una entrevista

1. Inicia tu llamada en Teams, Meet, Zoom o WhatsApp Desktop en Windows.
2. Verifica que la barra fina azul bajo el encabezado se mueva cuando habla el entrevistador.
3. Cuando el entrevistador termine una pregunta y haga una pausa breve (`0.8 s` por defecto), la aplicación mostrará en pantalla:
   - El **Método** seleccionado (por ejemplo, `STAR · Conductual`).
   - El **Proyecto** real de tu CV que mejor conecta con la vacante.
   - Los bloques estructurados listos para leer en voz alta.
4. Usa los botones de historial en la esquina superior derecha del panel para volver a respuestas anteriores.

### 3. Atajos globales de respaldo

Funcionan incluso cuando el foco está en la ventana de la videollamada:

| Atajo | Acción |
| :--- | :--- |
| `Ctrl+Shift+A` | Fuerza una respuesta inmediata usando los últimos 20 segundos de audio. |
| `Ctrl+Shift+R` | Genera una segunda versión alternativa u otro proyecto de tu CV para la última pregunta. |
| `Ctrl+Shift+S` | Captura la pantalla (oculta la ventana brevemente para no tapar el ejercicio) y la fija como contexto técnico. |
| `Ctrl+Shift+X` | Limpia el panel de respuesta actual. |

### 4. Ejecutar la suite de pruebas automatizadas

Las pruebas se ejecutan con **pytest** (marco de pruebas para Python) usando `QT_QPA_PLATFORM=offscreen` (**modo headless**, es decir, sin abrir ventanas reales):

```powershell
$env:QT_QPA_PLATFORM="offscreen"
.\.venv\Scripts\python.exe -m pytest -v
```

Resultado esperado: las **29 pruebas** finalizan en estado `PASSED` con código de salida `0`.

[Volver al inicio](#at---ayudadetrabajo)

---

## Solución de problemas frecuentes

<details>
<summary>La barra de volumen no se mueve o no detecta el audio de la llamada</summary>

- Abre el menú de **Configuración** dentro de la app y haz clic en el botón de actualizar dispositivos junto a **Salida de Audio**.
- Selecciona manualmente los audífonos o bocinas donde suena tu videollamada (en llamadas de WhatsApp o Bluetooth a veces Windows usa un dispositivo distinto al predeterminado).
- Ejecuta **Ejecutar Autoprueba** dentro de **Configuración** para confirmar que el flujo WASAPI Loopback está activo.

</details>

<details>
<summary>Aparece error de API (429 cuota excedida o 503 modelo no disponible)</summary>

- Revisa en **Configuración** que `GEMINI_API_KEY` sea válida y no tenga espacios adicionales.
- El cliente incluye respaldo automático entre modelos Flash (`gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, `gemini-3.6-flash`, `gemini-3.8-flash`). Si el problema persiste, cambia **Modelo Gemini** a `gemini-3.1-flash-lite` y ejecuta **Ejecutar Autoprueba**.
- Consulta el detalle exacto del error en `logs/app.log`.

</details>

<details>
<summary>No se dispara automáticamente o dispara demasiado tarde</summary>

- Verifica en **Configuración** que **Modo Automático** esté marcado.
- Si el volumen de la llamada es bajo, aumenta el control de **Sensibilidad Voz** (por ejemplo, hacia `85%` o `90%`).
- Si hay mucho ruido ambiental, reduce ligeramente la sensibilidad (hacia `65%` o `70%`) y ajusta **Pausa de Disparo** entre `0.8s` y `1.2s`.
- Como respaldo inmediato, presiona `Ctrl+Shift+A`.

</details>

<details>
<summary>Error al subir el CV en formato PDF</summary>

- Si el PDF fue escaneado como imagen sin capa de texto seleccionable, `pypdf` no podrá extraer caracteres. En ese caso, pega el texto de tu CV directamente en el cuadro editable del diálogo **CV y Vacante** o súbelo en formato `.txt`.

</details>

<details>
<summary>La captura de pantalla no adjunta imagen o falla en contenido protegido</summary>

- La captura de pantalla (`src/screen.py`) es tolerante a fallos: si una ventana está protegida contra captura o no hay monitor disponible, devuelve vacío sin interrumpir el modo de audio. Puedes seguir usando la app con normalidad solo con audio y texto.

</details>

[Volver al inicio](#at---ayudadetrabajo)

---

## Cómo contribuir, autores y licencia

### Hoja de ruta

- [x] Captura nativa de audio del sistema en Windows mediante WASAPI Loopback sin cables virtuales.
- [x] Buffer circular de 25 segundos y detección automática de voz y pausas (VAD) en `numpy`.
- [x] Carga de CV en tiempo real (PDF y TXT) separada de la vacante objetivo.
- [x] Respuestas estructuradas por metodología (STAR, Técnica, Sobre mí y Motivacional) en español e inglés.
- [x] Streaming de baja latencia con respaldo automático de modelos Gemini y navegación por historial.
- [x] Suite de 29 pruebas automatizadas con `pytest` y script de empaquetado `.exe`.
- [ ] [PENDIENTE: agregar capturas de pantalla o video de demostración en el repositorio]
- [ ] [PENDIENTE: agregar archivo LICENSE oficial]
- [ ] [PENDIENTE: definir guía de contribución en CONTRIBUTING.md]

### Cómo contribuir

[PENDIENTE: guía detallada de contribución (CONTRIBUTING.md) y política de ramas o revisión de pull requests]

Mientras se publica la guía formal, cualquier cambio propuesto debe mantener la suite `pytest -v` pasando al 100% y nunca incluir archivos con secretos (`.env`) ni datos personales (`cv_text.txt`, `vacancy_text.txt`).

### Autores

- Propietario del repositorio en GitHub: **RajeZ0**
- [PENDIENTE: nombres completos o lista oficial de autores y colaboradores adicionales si aplica]

### Licencia

[PENDIENTE: archivo LICENSE en la raíz del repositorio y definición formal del tipo de licencia]

[Volver al inicio](#at---ayudadetrabajo)
