"""Unit tests for Interview Coach prompts, structured block parser, and Gemini client."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from src.ai_client import AIClientError, GeminiAssistantClient
from src.prompts import (
    NO_QUESTION_TOKEN,
    build_alternative_user_prompt,
    build_audio_user_prompt,
    build_coach_system_prompt,
    build_typed_question_prompt,
    parse_response,
)
from src.screen import capture_screen_jpeg


def _make_mock_client(chunks: list[str] | None = None, side_effect: Exception | None = None):
    mock_client = MagicMock()

    def _fake_stream(*, model, contents, config):
        if side_effect is not None:
            raise side_effect
        for text in chunks or []:
            yield SimpleNamespace(text=text)

    mock_client.models.generate_content_stream.side_effect = _fake_stream
    mock_client.models.generate_content.return_value = SimpleNamespace(text="OK")
    return mock_client


class TestCoachPromptsAndParser:
    def test_spanish_coach_prompt_includes_all_four_methods_cv_vacancy_and_rules(self) -> None:
        prompt = build_coach_system_prompt(
            cv_text="Pfizer: administré parches con SCCM y PowerShell.",
            vacancy_text="Getecsa: Ing. de Soporte y Pruebas TI.",
            language="es",
        )
        assert "Eres mi coach de entrevistas" in prompt
        assert "STAR: Problema | Qué resolví | Cómo | Resultado" in prompt
        assert "Técnica: Idea clave | Cómo lo haría | Ejemplo de mi CV" in prompt
        assert "Sobre mí: Presente | Pasado | Futuro" in prompt
        assert "Motivacional: Por qué la empresa | Qué aporto | Evidencia" in prompt
        assert "SOLO hechos del CV" in prompt
        assert "[dato que falta]" in prompt
        assert "140 y 220 palabras" in prompt
        assert "Pfizer: administré parches con SCCM" in prompt
        assert "Getecsa: Ing. de Soporte" in prompt

    def test_english_coach_prompt_switches_language_and_labels(self) -> None:
        prompt = build_coach_system_prompt(
            cv_text="Pfizer: monthly Windows patching with SCCM.",
            vacancy_text="IT Support Engineer",
            language="en",
        )
        assert "Language: English" in prompt
        assert "Problem | What I solved | How | Result" in prompt
        assert "140 to 220 words" in prompt

    def test_parse_star_and_technical_blocks(self) -> None:
        raw_star = (
            "Pregunta: Cuéntame de una vez que resolviste un fallo tras un parcheo.\n"
            "Método: STAR · Conductual\n"
            "Proyecto: Pfizer · Ciclo mensual de parches\n"
            "Problema: Tras actualizaciones mensuales de Windows había riesgo de romper 25 apps críticas.\n"
            "Qué resolví: Estandaricé las pruebas de humo y validaciones en laboratorio antes de producción.\n"
            "Cómo: Desplegué parches por SCCM/Intune en laboratorio y automaticé reportes con PowerShell.\n"
            "Resultado: Mantuve la estabilidad operativa en producción sin incidentes críticos [métrica exacta].\n"
        )
        parsed = parse_response(raw_star)
        assert parsed.is_no_question is False
        assert "fallo tras un parcheo" in parsed.question
        assert parsed.method == "STAR · Conductual"
        assert "Pfizer" in parsed.project
        assert len(parsed.blocks) == 4
        assert parsed.blocks[0][0] == "Problema"
        assert parsed.blocks[3][0] == "Resultado"
        assert "[métrica exacta]" in parsed.blocks[3][1]

    def test_parse_no_question_and_partial_prefix(self) -> None:
        for variant in ("NO_QUESTION", "  no_question. ", "```\nNO_QUESTION\n```"):
            assert parse_response(variant).is_no_question is True

        partial = parse_response("NO_QUE")
        assert partial.is_no_question is False
        assert partial.blocks == []


class TestGeminiAssistantClient:
    def test_stream_audio_sends_cv_vacancy_and_parses_blocks(self) -> None:
        chunks = [
            "Pregunta: ¿Cómo automatizabas tareas en soporte?\n",
            "Método: Técnica\nProyecto: Pfizer · Automatización PowerShell\n",
            "Idea clave: Automatizo validaciones repetitivas para reducir errores manuales.\n",
            "Cómo lo haría: Usar scripts en PowerShell con alertas automáticas y bitácora.\n",
            "Ejemplo de mi CV: En Pfizer automaticé reportes y alertas con PowerShell y Power Automate.",
        ]
        mock_client = _make_mock_client(chunks=chunks)
        ai = GeminiAssistantClient(
            api_key="test-key",
            model="gemini-3.5-flash-lite",
            client=mock_client,
            language="es",
            cv_text="Pfizer: PowerShell y Power Automate",
            vacancy_text="Getecsa: Soporte y pruebas TI",
        )

        partials = []
        fake_wav = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 64
        res = ai.stream_audio_answer(
            wav_bytes=fake_wav,
            on_chunk=lambda raw, parsed: partials.append(parsed),
        )

        call_kwargs = mock_client.models.generate_content_stream.call_args.kwargs
        assert "Pfizer: PowerShell" in call_kwargs["config"].system_instruction
        assert "Getecsa: Soporte" in call_kwargs["config"].system_instruction
        assert len(call_kwargs["contents"]) == 2
        assert call_kwargs["contents"][1].inline_data.mime_type == "audio/wav"

        assert len(partials) == len(chunks)
        assert res.method == "Técnica"
        assert len(res.blocks) == 3

    def test_handles_no_question_and_network_errors(self) -> None:
        ai_noq = GeminiAssistantClient(api_key="k", client=_make_mock_client(chunks=[NO_QUESTION_TOKEN]))
        assert ai_noq.stream_audio_answer(wav_bytes=b"RIFFWAVE").is_no_question is True

        ai_net = GeminiAssistantClient(api_key="k", client=_make_mock_client(side_effect=ConnectionError("offline")))
        with pytest.raises(AIClientError, match="offline"):
            ai_net.stream_audio_answer(wav_bytes=b"RIFFWAVE")

        ai_to = GeminiAssistantClient(api_key="k", client=_make_mock_client(side_effect=TimeoutError("slow")))
        with pytest.raises(AIClientError, match="espera agotado"):
            ai_to.stream_audio_answer(wav_bytes=b"RIFFWAVE")

    def test_typed_question_and_optional_screenshot(self) -> None:
        mock_client = _make_mock_client(
            chunks=[
                "Pregunta: Explica este script PowerShell\n"
                "Método: Técnica\n"
                "Proyecto: Pfizer · PowerShell\n"
                "Idea clave: Revisa servicios detenidos y los reinicia de forma segura.\n"
                "Cómo lo haría: Agregaría Try/Catch y log en ServiceNow.\n"
                "Ejemplo de mi CV: En Pfizer automaticé alertas y reportes con PowerShell."
            ]
        )
        ai = GeminiAssistantClient(api_key="k", client=mock_client, language="es")
        res = ai.stream_text_question(
            question="Explica este script PowerShell",
            image_bytes=b"\xff\xd8\xff\xe0SCREEN",
        )
        contents = mock_client.models.generate_content_stream.call_args.kwargs["contents"]
        assert len(contents) == 2
        assert contents[1].inline_data.mime_type == "image/jpeg"
        assert len(res.blocks) == 3

    def test_alternative_regeneration_ctrl_shift_r(self) -> None:
        mock_client = _make_mock_client(
            chunks=[
                "Pregunta: Háblame de ti\n"
                "Método: Sobre mí\n"
                "Proyecto: COMECYT + Pfizer\n"
                "Presente: Soy pasante de Ingeniería en Computación enfocado en soporte L2 y pruebas.\n"
                "Pasado: En COMECYT atendí 125 municipios y en Pfizer llevé parches SCCM/Intune.\n"
                "Futuro: Busco aportar esa experiencia en Getecsa y crecer en automatización."
            ]
        )
        ai = GeminiAssistantClient(api_key="k", client=mock_client, language="es")
        res = ai.stream_alternative_answer(
            last_question="Háblame de ti",
            previous_answer="Versión previa.",
        )
        sent = mock_client.models.generate_content_stream.call_args.kwargs["contents"][0]
        assert "Háblame de ti" in sent
        assert "Versión previa." in sent
        assert res.method == "Sobre mí"
        assert len(res.blocks) == 3

        with pytest.raises(AIClientError, match="pregunta previa"):
            ai.stream_alternative_answer(last_question="  ")

    def test_screen_capture_graceful_fallback_and_prompt_helpers(self) -> None:
        with patch("mss.mss", side_effect=RuntimeError("DRM")):
            assert capture_screen_jpeg() is None
        assert "Pregunta / Método / Proyecto" in build_audio_user_prompt("es", False)
        assert "Question / Method / Project" in build_typed_question_prompt("Tell me about you", "en")
        assert "ALTERNATIVE" in build_alternative_user_prompt("Why us?", "Prev", "en")
