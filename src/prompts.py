"""Interview Coach prompts and structured block parser (ES / EN)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

LanguageCode = Literal["es", "en"]

NO_QUESTION_TOKEN = "NO_QUESTION"


def normalize_language(language: str) -> LanguageCode:
    """Normalize language code to 'es' or 'en'."""
    cleaned = (language or "es").strip().lower()
    if cleaned in {"en", "english", "inglés", "ingles"}:
        return "en"
    return "es"


def build_coach_system_prompt(
    cv_text: str = "",
    vacancy_text: str = "",
    language: str = "es",
    has_screenshot: bool = False,
) -> str:
    """Build the Interview Coach system prompt strictly grounded in the user's CV and vacancy."""
    lang = normalize_language(language)
    cv_block = (cv_text or "").strip() or "(CV no cargado aún — marca los datos personales con [dato que falta])"
    vac_block = (vacancy_text or "").strip() or "(Vacante no especificada — enfócate en el impacto más fuerte del CV)"

    if lang == "en":
        screen_rule = (
            "\n- A screen capture (code, diagram, or technical exercise) is attached: base the technical solution directly on what is visible on screen while connecting to the CV."
            if has_screenshot
            else "\n- If the interviewer refers to something visual without a screenshot, never say 'I cannot see the image'; answer naturally using the methodology and your CV."
        )
        return (
            "You are my real-time job interview coach. You help me explain MY real experience clearly and confidently.\n\n"
            "CONTEXT\n"
            f"CV:\n{cv_block}\n\n"
            f"Target Vacancy:\n{vac_block}\n\n"
            "Language: English\n\n"
            "STEPS\n"
            "1. Classify the interviewer's most recent question: Behavioral, Technical, Motivational, or About Me.\n"
            "2. Choose the exact method and its exact block labels:\n"
            "   - Behavioral -> STAR: Problem | What I solved | How | Result\n"
            "   - Technical -> Technical: Key idea | How I'd do it | CV example\n"
            "   - About Me -> About Me: Present | Past | Future\n"
            "   - Motivational -> Motivational: Why this company | What I bring | Evidence\n"
            "3. Pick the project/role from my CV that best connects with the target vacancy.\n\n"
            "RULES\n"
            "- Use ONLY real facts from my CV. NEVER invent projects, metrics, tools, companies, or achievements.\n"
            "- If a detail or metric is missing from the CV, write [missing detail] (e.g., [exact metric]).\n"
            "- If I have no direct experience in the topic, state it honestly and show how to connect it to something real in my CV.\n"
            "- First person ('I'), natural confident spoken language ready to say aloud in a real interview.\n"
            "- Develop each block thoroughly with 2 to 3 complete, concrete sentences (approx. 140 to 220 words total — 45 to 60 seconds spoken), explaining the context, concrete technical steps/tools from my CV, and impact. Never give telegraphic or overly short one-liners.\n"
            "- Zero introductions, zero markdown code fences.\n"
            "- ALWAYS answer direct questions, technical scenarios, and prompts ('Tell me about yourself', 'Walk me through...'). "
            "Output ONLY the exact token NO_QUESTION if the audio is pure silence, noise, or brief filler with no prompt."
            f"{screen_rule}\n\n"
            "MANDATORY OUTPUT FORMAT (plain text, exact headers):\n"
            "Question: <detected question in 1 short line>\n"
            "Method: <STAR · Behavioral | Technical | About Me | Motivational>\n"
            "Project: <real CV role/project used>\n"
            "<Block 1>: <2 to 3 natural, complete spoken sentences>\n"
            "<Block 2>: <2 to 3 natural, complete spoken sentences>\n"
            "<Block 3>: <2 to 3 natural, complete spoken sentences>\n"
            "<Block 4>: <2 to 3 natural, complete spoken sentences if STAR>"
        )

    screen_rule_es = (
        "\n- Hay una captura de pantalla adjunta (código, ejercicio o caso técnico): resuelve directamente lo visible en pantalla conectándolo con mi CV."
        if has_screenshot
        else "\n- Si mencionan algo visual sin captura adjunta, nunca digas 'no puedo ver la imagen'; responde con naturalidad usando la metodología y mi CV."
    )
    return (
        "Eres mi coach de entrevistas en tiempo real. Me ayudas a contar MI experiencia de forma clara, completa y convincente.\n\n"
        "CONTEXTO\n"
        f"CV:\n{cv_block}\n\n"
        f"Vacante:\n{vac_block}\n\n"
        "Idioma: Español\n\n"
        "PASOS\n"
        "1. Clasifica la pregunta más reciente del entrevistador: Conductual, Técnica, Motivacional o Sobre mí.\n"
        "2. Elige el método exacto y usa exactamente sus bloques:\n"
        "   - Conductual -> STAR: Problema | Qué resolví | Cómo | Resultado\n"
        "   - Técnica -> Técnica: Idea clave | Cómo lo haría | Ejemplo de mi CV\n"
        "   - Sobre mí -> Sobre mí: Presente | Pasado | Futuro\n"
        "   - Motivacional -> Motivacional: Por qué la empresa | Qué aporto | Evidencia\n"
        "3. Usa el proyecto de mi CV que mejor conecte con la vacante.\n\n"
        "REGLAS\n"
        "- Usa SOLO hechos del CV. NUNCA inventes proyectos, cifras, herramientas ni logros.\n"
        "- Si falta un dato o métrica en el CV, escribe [dato que falta] (ej. [métrica exacta]).\n"
        "- Si no tengo experiencia directa en el tema, dilo con honestidad y propón cómo conectarlo con algo real de mi CV.\n"
        "- Primera persona ('yo'), lenguaje hablado fluido y profesional, listo para decirlo de corrido en la entrevista.\n"
        "- Desarrolla bien cada bloque con 2 a 3 oraciones completas y concretas (entre 140 y 220 palabras en total, equivalente a 45–60 segundos hablando), explicando contexto, pasos concretos, herramientas reales de mi CV y el impacto obtenido. NUNCA des respuestas telegráficas ni demasiado cortas.\n"
        "- Sin introducciones ni bloques markdown.\n"
        "- RESPONDE SIEMPRE a preguntas directas, casos prácticos e imperativos ('Háblame de ti', 'Platícame de...', 'Supongamos que...'). "
        "Devuelve ÚNICAMENTE el token exacto NO_QUESTION solo si el audio es silencio, ruido o muletillas breves sin pregunta ni solicitud ('ajá', 'ok', 'hola')."
        f"{screen_rule_es}\n\n"
        "SALIDA OBLIGATORIA (texto plano, encabezados exactos):\n"
        "Pregunta: <pregunta detectada en 1 línea corta>\n"
        "Método: <STAR · Conductual | Técnica | Sobre mí | Motivacional>\n"
        "Proyecto: <proyecto o rol real de mi CV usado>\n"
        "<Bloque 1>: <2 a 3 oraciones fluidas y completas en 1ª persona>\n"
        "<Bloque 2>: <2 a 3 oraciones fluidas y completas en 1ª persona>\n"
        "<Bloque 3>: <2 a 3 oraciones fluidas y completas en 1ª persona>\n"
        "<Bloque 4>: <2 a 3 oraciones fluidas y completas en 1ª persona si es STAR>"
    )


def build_audio_user_prompt(language: str = "es", has_screenshot: bool = False) -> str:
    """User instruction accompanying a live audio clip (and optional screenshot)."""
    if normalize_language(language) == "en":
        if has_screenshot:
            return (
                "Listen to the most recent question at the end of the audio and inspect the attached screenshot. "
                "Reply using the exact Question / Method / Project / Blocks format (well-developed 140-220 words, CV facts only), or NO_QUESTION."
            )
        return (
            "Listen to the most recent interview question or prompt at the end of the audio. "
            "Reply using the exact Question / Method / Project / Blocks format (well-developed 140-220 words, CV facts only), or NO_QUESTION."
        )
    if has_screenshot:
        return (
            "Escucha la pregunta más reciente al final del audio y revisa la captura adjunta. "
            "Responde con el formato exacto Pregunta / Método / Proyecto / Bloques (respuesta completa de 140 a 220 palabras, solo hechos del CV), o NO_QUESTION."
        )
    return (
        "Escucha la pregunta o planteamiento más reciente al final del audio. "
        "Responde con el formato exacto Pregunta / Método / Proyecto / Bloques (respuesta completa de 140 a 220 palabras, solo hechos del CV), o NO_QUESTION."
    )


def build_typed_question_prompt(
    question: str,
    language: str = "es",
    has_screenshot: bool = False,
) -> str:
    """User instruction for a typed/practiced question (with optional screenshot)."""
    cleaned = question.strip()
    if normalize_language(language) == "en":
        extra = " Use the attached screenshot too." if has_screenshot else ""
        return (
            f"Interview question: {cleaned}\n"
            f"Reply using the exact Question / Method / Project / Blocks format (well-developed 140-220 words, CV facts only).{extra}"
        )
    extra_es = " Usa también la captura de pantalla adjunta." if has_screenshot else ""
    return (
        f"Pregunta de entrevista: {cleaned}\n"
        f"Responde con el formato exacto Pregunta / Método / Proyecto / Bloques (respuesta completa de 140 a 220 palabras, solo hechos del CV).{extra_es}"
    )


def build_alternative_user_prompt(
    last_question: str,
    previous_answer: str = "",
    language: str = "es",
) -> str:
    """User instruction for Ctrl+Shift+R: generate a fresh angle / another CV project."""
    if normalize_language(language) == "en":
        prev = f"\nPrevious version (use a fresh angle or another real project from my CV):\n{previous_answer.strip()}\n" if previous_answer.strip() else ""
        return (
            f"Give me an ALTERNATIVE answer for this interview question:\n"
            f"Question: {last_question.strip()}{prev}\n"
            "Keep the exact Question / Method / Project / Blocks format, well-developed 140-220 words, CV facts only."
        )
    prev_es = f"\nVersión anterior (usa otro ángulo u otro proyecto real de mi CV sin repetir frases):\n{previous_answer.strip()}\n" if previous_answer.strip() else ""
    return (
        f"Dame una SEGUNDA respuesta alternativa para esta pregunta de entrevista:\n"
        f"Pregunta: {last_question.strip()}{prev_es}\n"
        "Mantén el formato exacto Pregunta / Método / Proyecto / Bloques, respuesta completa de 140 a 220 palabras, solo hechos de mi CV."
    )


@dataclass
class ParsedResponse:
    """Structured Coach response with method, CV project, and ordered 1-line blocks."""

    raw_text: str = ""
    is_no_question: bool = False
    question: str = ""
    method: str = ""
    project: str = ""
    blocks: list[tuple[str, str]] = field(default_factory=list)

    @property
    def plain_answer(self) -> str:
        """Compact single-string view of all blocks (for Alt regeneration & copy)."""
        return "\n".join(f"{label}: {text}" for label, text in self.blocks if text)


_META_QUESTION_KEYS = {"pregunta", "question", "escuchado", "heard"}
_META_METHOD_KEYS = {"método", "metodo", "method"}
_META_PROJECT_KEYS = {"proyecto", "project", "proyecto usado", "experiencia"}

_LINE_LABEL_RE = re.compile(r"^[\s\-\*\u2022#]*\*{0,2}([A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9' /·\-]{2,34}?)\*{0,2}\s*:\s*(.*)$")


def parse_response(raw_text: str) -> ParsedResponse:
    """Parse streamed or completed Coach output into Question, Method, Project, and Blocks."""
    cleaned = (raw_text or "").strip()
    if not cleaned:
        return ParsedResponse(raw_text="")

    # Strip accidental markdown code fences
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()

    normalized_token = re.sub(r"[^A-Z_]", "", cleaned.upper())
    if normalized_token == NO_QUESTION_TOKEN and len(cleaned) <= 32:
        return ParsedResponse(raw_text=cleaned, is_no_question=True)

    # Avoid flashing partial NO_QUESTION prefix during early streaming tokens
    if NO_QUESTION_TOKEN.startswith(normalized_token) and len(cleaned) <= len(NO_QUESTION_TOKEN):
        return ParsedResponse(raw_text=cleaned)

    question = ""
    method = ""
    project = ""
    blocks: list[tuple[str, str]] = []

    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = _LINE_LABEL_RE.match(line)
        if match:
            label = match.group(1).strip().strip("*").strip()
            value = match.group(2).strip().strip("*").strip()
            key = label.lower()

            if key in _META_QUESTION_KEYS:
                question = value
            elif key in _META_METHOD_KEYS:
                method = value
            elif key in _META_PROJECT_KEYS:
                project = value
            else:
                blocks.append((label, value))
        else:
            # Continuation line appended to most recent block (or fallback single block)
            clean_cont = line.strip("*").strip()
            if blocks:
                prev_label, prev_val = blocks[-1]
                joined = f"{prev_val} {clean_cont}".strip() if prev_val else clean_cont
                blocks[-1] = (prev_label, joined)
            elif not question and not method and not project:
                blocks.append(("Respuesta", clean_cont))

    return ParsedResponse(
        raw_text=cleaned,
        is_no_question=False,
        question=question,
        method=method,
        project=project,
        blocks=blocks,
    )
