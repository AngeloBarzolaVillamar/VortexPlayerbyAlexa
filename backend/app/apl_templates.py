"""
Plantillas APL minimalistas basadas 100% en primitivos nativos (sin importar alexa-layouts)
optimizadas para Echo Show 5 (Vega OS, 960x480 dp / hubLandscapeSmall).
Usa formato de color rgba() / #RRGGBBAA y gráficos AVG en la sección superior `graphics`.
"""


def _avg_graphics_definitions() -> dict:
    """Definiciones AVG en el mapa `graphics` (VectorGraphic.source referencia estas claves)."""
    def _make_avg(path_data: str, fill: str) -> dict:
        return {
            "type": "AVG",
            "version": "1.0",
            "width": 24,
            "height": 24,
            "items": [{"type": "path", "pathData": path_data, "fill": fill}],
        }

    return {
        "iconPrev": _make_avg("M6 6h2v12H6zm3.5 6l8.5 6V6z", "#FFFFFF"),
        "iconNext": _make_avg("M6 18l8.5-6L6 6v12zM16 6v12h2V6h-2z", "#FFFFFF"),
        "iconPlay": _make_avg("M8 5v14l11-7z", "#0B0F17"),
        "iconPause": _make_avg("M6 19h4V5H6v14zm8-14v14h4V5h-4z", "#0B0F17"),
        "iconMic": _make_avg(
            "M12 14c1.66 0 3-1.34 3-3V5c0-1.66-1.34-3-3-3S9 3.34 9 5v6c0 1.66 1.34 3 3 3z"
            "m5.3-3c0 3-2.54 5.1-5.3 5.1S6.7 14 6.7 11H5c0 3.41 2.72 6.23 6 6.72V21h2v-3.28"
            "c3.28-.48 6-3.3 6-6.72h-1.7z",
            "#FFFFFF",
        ),
        "iconSpinner": {
            "type": "AVG",
            "version": "1.0",
            "width": 24,
            "height": 24,
            "items": [
                {
                    "type": "path",
                    "pathData": "M12 3a9 9 0 1 0 9 9",
                    "fill": "rgba(0,0,0,0)",
                    "stroke": "#FFFFFF",
                    "strokeWidth": 2.5,
                    "strokeLineCap": "round",
                }
            ],
        },
    }


def _build_circle_button(
    *,
    button_id: str,
    size: int,
    bg_color: str,
    icon_id: str,
    icon_source: str,
    icon_size: int,
    label: str,
    on_press: list,
    margin_left: int = 0,
) -> dict:
    btn = {
        "type": "TouchWrapper",
        "id": button_id,
        "style": "flatTouchable",
        "width": f"{size}dp",
        "height": f"{size}dp",
        "accessibilityLabel": label,
        "onPress": on_press,
        "item": {
            "type": "Frame",
            "width": f"{size}dp",
            "height": f"{size}dp",
            "borderRadius": f"{size // 2}dp",
            "backgroundColor": bg_color,
            "item": {
                "type": "Container",
                "width": "100%",
                "height": "100%",
                "justifyContent": "center",
                "alignItems": "center",
                "item": {
                    "type": "VectorGraphic",
                    "id": icon_id,
                    "source": icon_source,
                    "width": f"{icon_size}dp",
                    "height": f"{icon_size}dp",
                    "scale": "best-fit",
                    "align": "center",
                },
            },
        },
    }
    if margin_left:
        btn["marginLeft"] = f"{margin_left}dp"
    return btn


def _no_focus_styles() -> dict:
    """Evita el borde de foco celeste predeterminado en TouchWrapper/Frame."""
    return {
        "flatTouchable": {
            "values": [
                {"borderColor": "rgba(0,0,0,0)"},
                {"when": "${state.focused}", "borderColor": "rgba(0,0,0,0)"},
                {"when": "${state.pressed}", "opacity": 0.78},
            ]
        }
    }


def get_progress_apl_component() -> dict:
    """Línea de tiempo táctil con 40 segmentos Frame y seekTo local inmediato."""
    seek_time = "${Math.round(Math.max(0, Math.min(1, event.component.x / Math.max(1, event.component.width))) * progressDuration)}"
    shown_time = "(isScrubbing ? previewTime : progressTime)"
    elapsed_label = (
        "${Math.floor(" + shown_time + " / 60000) + ':' + "
        "(Math.floor(" + shown_time + " / 1000) % 60 < 10 ? '0' : '') + "
        "(Math.floor(" + shown_time + " / 1000) % 60)}"
    )
    duration_label = (
        "${progressDuration > 0 ? Math.floor(progressDuration / 60000) + ':' + "
        "(Math.floor(progressDuration / 1000) % 60 < 10 ? '0' : '') + "
        "(Math.floor(progressDuration / 1000) % 60) : '--:--'}"
    )
    segments = [
        {
            "type": "Frame",
            "id": f"timelineSegment{i}",
            "width": "5%",
            "height": "5dp",
            "backgroundColor": (
                "${progressDuration > 0 && "
                + shown_time + f" >= progressDuration * {i + 1} / 20 ? '#FFFFFF' : 'rgba(255, 255, 255, 0.25)'" + "}"
            ),
        }
        for i in range(20)
    ]

    return {
        "type": "Container",
        "id": "progressPanel",
        "position": "absolute",
        "bottom": "12dp",
        "left": "48dp",
        "right": "48dp",
        "height": "50dp",
        "items": [
            {
                "type": "TouchWrapper",
                "id": "timelineSeekArea",
                "style": "flatTouchable",
                "width": "100%",
                "height": "28dp",
                "accessibilityLabel": "Barra de reproducción. Toca o desliza para adelantar o retroceder.",
                "disabled": "${progressDuration <= 0}",
                "onDown": [
                    {"type": "SetValue", "componentId": "rootContainer", "property": "isScrubbing", "value": True},
                    {"type": "SetValue", "componentId": "rootContainer", "property": "previewTime", "value": seek_time},
                ],
                "onMove": [
                    {
                        "type": "SetValue",
                        "componentId": "rootContainer",
                        "property": "previewTime",
                        "when": "${isScrubbing && progressDuration > 0}",
                        "value": seek_time,
                    }
                ],
                "onUp": [
                    {
                        "type": "ControlMedia",
                        "componentId": "mainVideoPlayer",
                        "command": "seekTo",
                        "when": "${progressDuration > 0 && event.component.width > 0}",
                        "value": seek_time,
                    },
                    {"type": "SetValue", "componentId": "rootContainer", "property": "progressTime", "value": seek_time},
                    {"type": "SetValue", "componentId": "rootContainer", "property": "isScrubbing", "value": False},
                ],
                "onCancel": [
                    {"type": "SetValue", "componentId": "rootContainer", "property": "isScrubbing", "value": False},
                ],
                "item": {
                    "type": "Container",
                    "width": "100%",
                    "height": "28dp",
                    "justifyContent": "center",
                    "items": [
                        {
                            "type": "Container",
                            "id": "timelineTrack",
                            "direction": "row",
                            "width": "100%",
                            "height": "5dp",
                            "items": segments,
                        }
                    ],
                },
            },
            {
                "type": "Container",
                "direction": "row",
                "justifyContent": "spaceBetween",
                "width": "100%",
                "height": "20dp",
                "items": [
                    {
                        "type": "Text",
                        "id": "elapsedTimeText",
                        "width": "72dp",
                        "height": "20dp",
                        "fontSize": "14dp",
                        "color": "#E2E8F0",
                        "text": elapsed_label,
                    },
                    {
                        "type": "Text",
                        "id": "durationTimeText",
                        "width": "72dp",
                        "height": "20dp",
                        "textAlign": "right",
                        "fontSize": "14dp",
                        "color": "#94A3B8",
                        "text": duration_label,
                    },
                ],
            },
        ],
    }


def _build_suggestion_card(idx: int) -> dict:
    num_label = str(idx + 1)
    return {
        "type": "TouchWrapper",
        "id": f"suggCard{idx}",
        "style": "flatTouchable",
        "width": f"${{sugg{idx}Visible ? '202dp' : '0dp'}}",
        "height": "62dp",
        "opacity": f"${{!sugg{idx}Visible ? 0 : (isLoading ? 0.55 : 1)}}",
        "disabled": f"${{!sugg{idx}Visible || isLoading}}",
        "accessibilityLabel": f"Reproducir recomendación {num_label}",
        "onPress": [
            {"type": "SetValue", "componentId": "rootContainer", "property": "isLoading", "value": True},
            {"type": "ControlMedia", "componentId": "mainVideoPlayer", "command": "pause", "when": "${!videoPaused}"},
            {
                "type": "SendEvent",
                "delay": 250,
                "arguments": [
                    "playSuggestion",
                    f"${{sugg{idx}Id}}",
                    f"${{sugg{idx}Title}}",
                    f"${{sugg{idx}Channel}}",
                ],
            },
        ],
        "item": {
            "type": "Frame",
            "width": "100%",
            "height": "100%",
            "backgroundColor": "rgba(255, 255, 255, 0.08)",
            "borderRadius": "10dp",
            "borderWidth": 0,
            "padding": "10dp",
            "item": {
                "type": "Container",
                "direction": "column",
                "justifyContent": "center",
                "width": "100%",
                "height": "100%",
                "items": [
                    {
                        "type": "Text",
                        "id": f"sugg{idx}TitleText",
                        "text": f"{num_label}. ${{sugg{idx}Title}}",
                        "fontSize": "12dp",
                        "fontWeight": "bold",
                        "color": "#FFFFFF",
                        "maxLines": 1,
                    },
                    {
                        "type": "Text",
                        "id": f"sugg{idx}ChannelText",
                        "text": f"${{sugg{idx}Channel}}",
                        "fontSize": "11dp",
                        "color": "#94A3B8",
                        "marginTop": "2dp",
                        "maxLines": 1,
                    },
                ],
            },
        },
    }


def _animated_pulse_dot(dot_id: str, delay_ms: int, margin_left: int = 8) -> dict:
    return {
        "type": "Frame",
        "id": dot_id,
        "width": "8dp",
        "height": "8dp",
        "borderRadius": "4dp",
        "marginLeft": f"{margin_left}dp",
        "backgroundColor": "#FFFFFF",
        "opacity": 0.3,
        "onMount": [
            {
                "type": "AnimateItem",
                "sequencer": f"seq_{dot_id}",
                "componentId": dot_id,
                "delay": delay_ms,
                "duration": 450,
                "repeatCount": 120,
                "repeatMode": "reverse",
                "easing": "ease-in-out",
                "value": [{"property": "opacity", "from": 0.25, "to": 1.0}],
            }
        ],
    }


def get_loading_apl_document(
    video_id: str,
    title: str,
    channel: str,
    thumbnail_url: str,
    *,
    failed: bool = False,
    check_delay_ms: int = 1500,
    backdrop_color: str = "#0B0F17",
) -> dict:
    """Pantalla temporal ultraligera con indicador visual animado (spinner + barras)."""
    loader_widget = (
        {
            "type": "Text",
            "text": "No se pudo cargar esta canción.",
            "fontSize": "17dp",
            "color": "#F87171",
            "marginTop": "18dp",
        }
        if failed
        else {
            "type": "Container",
            "direction": "row",
            "alignItems": "center",
            "marginTop": "22dp",
            "height": "32dp",
            "items": [
                {
                    "type": "VectorGraphic",
                    "id": "loadingSpinner",
                    "source": "iconSpinner",
                    "width": "28dp",
                    "height": "28dp",
                    "scale": "best-fit",
                    "onMount": [
                        {
                            "type": "AnimateItem",
                            "sequencer": "spinnerSeq",
                            "componentId": "loadingSpinner",
                            "duration": 900,
                            "repeatCount": 120,
                            "repeatMode": "restart",
                            "easing": "linear",
                            "value": [
                                {
                                    "property": "transform",
                                    "from": [{"rotate": 0}],
                                    "to": [{"rotate": 360}],
                                }
                            ],
                        }
                    ],
                },
                _animated_pulse_dot("eqDot0", 0, margin_left=14),
                _animated_pulse_dot("eqDot1", 150, margin_left=8),
                _animated_pulse_dot("eqDot2", 300, margin_left=8),
            ],
        }
    )

    return {
        "type": "APL",
        "version": "2023.1",
        "theme": "dark",
        "settings": {"idleTimeout": 120000},
        "graphics": _avg_graphics_definitions(),
        "mainTemplate": {
            "parameters": ["payload"],
            "items": [
                {
                    "type": "Frame",
                    "id": "loadingRoot",
                    "width": "100%",
                    "height": "100%",
                    "backgroundColor": backdrop_color,
                    "onMount": [] if failed else [
                        {
                            "type": "SendEvent",
                            "delay": max(300, int(check_delay_ms)),
                            "arguments": ["checkVideoReady", video_id],
                        }
                    ],
                    "item": {
                        "type": "Container",
                        "width": "100%",
                        "height": "100%",
                        "items": [
                            {
                                "type": "Frame",
                                "id": "loadingVignette",
                                "position": "absolute",
                                "top": 0,
                                "left": 0,
                                "width": "100%",
                                "height": "100%",
                                "background": {
                                    "type": "linear",
                                    "angle": 145,
                                    "colorRange": ["rgba(11, 15, 23, 0.14)", "rgba(11, 15, 23, 0.88)"],
                                    "inputRange": [0, 1],
                                },
                            },
                            {
                                "type": "Image",
                                "position": "absolute",
                                "left": "48dp",
                                "top": "100dp",
                                "width": "196dp",
                                "height": "196dp",
                                "borderRadius": "16dp",
                                "scale": "best-fill",
                                "source": thumbnail_url,
                            },
                            {
                                "type": "Container",
                                "position": "absolute",
                                "left": "280dp",
                                "right": "48dp",
                                "top": "128dp",
                                "direction": "column",
                                "items": [
                                    {
                                        "type": "Text",
                                        "text": title,
                                        "fontSize": "28dp",
                                        "fontWeight": "bold",
                                        "color": "#FFFFFF",
                                        "maxLines": 2,
                                    },
                                    {
                                        "type": "Text",
                                        "text": channel,
                                        "fontSize": "19dp",
                                        "color": "#CBD5E1",
                                        "marginTop": "8dp",
                                        "maxLines": 1,
                                    },
                                    loader_widget,
                                ],
                            },
                        ],
                    },
                }
            ],
        },
    }


def get_music_apl_document(
    video_url: str,
    title: str,
    channel: str,
    thumbnail_url: str,
    suggestions: list = None,
    *,
    backdrop_color: str = "#0B0F17",
) -> dict:
    """
    Reproductor minimalista sin alexa-layouts:
    - Fondo con carátula y scrim oscuro instantáneo (sin Blur GPU lento).
    - Iconos AVG definidos en `graphics` de nivel superior.
    - Colores en rgba() / #RRGGBB sin bordes celestes por foco ni errores #AARRGGBB.
    """
    sugg_list = suggestions or []
    s0 = sugg_list[0] if len(sugg_list) > 0 else {}
    s1 = sugg_list[1] if len(sugg_list) > 1 else {}
    s2 = sugg_list[2] if len(sugg_list) > 2 else {}

    return {
        "type": "APL",
        "version": "2023.1",
        "theme": "dark",
        "styles": _no_focus_styles(),
        "graphics": _avg_graphics_definitions(),
        "mainTemplate": {
            "parameters": ["payload"],
            "items": [
                {
                    "type": "Container",
                    "id": "rootContainer",
                    "width": "100%",
                    "height": "100%",
                    "bind": [
                        {"name": "currentTitle", "value": title},
                        {"name": "currentSubtitle", "value": channel},
                        {"name": "currentPoster", "value": thumbnail_url},
                        {"name": "backdropColor", "value": backdrop_color},
                        {"name": "sugg0Id", "value": s0.get("id", "")},
                        {"name": "sugg0Title", "value": s0.get("title", "")},
                        {"name": "sugg0Channel", "value": s0.get("channel", "")},
                        {"name": "sugg0Visible", "value": bool(s0.get("id"))},
                        {"name": "sugg1Id", "value": s1.get("id", "")},
                        {"name": "sugg1Title", "value": s1.get("title", "")},
                        {"name": "sugg1Channel", "value": s1.get("channel", "")},
                        {"name": "sugg1Visible", "value": bool(s1.get("id"))},
                        {"name": "sugg2Id", "value": s2.get("id", "")},
                        {"name": "sugg2Title", "value": s2.get("title", "")},
                        {"name": "sugg2Channel", "value": s2.get("channel", "")},
                        {"name": "sugg2Visible", "value": bool(s2.get("id"))},
                        {"name": "isLoading", "value": False},
                        {"name": "progressTime", "value": 0},
                        {"name": "progressDuration", "value": 0},
                        {"name": "isScrubbing", "value": False},
                        {"name": "previewTime", "value": 0},
                        {"name": "videoPaused", "value": True},
                        {"name": "videoStarted", "value": False},
                        {"name": "reportedVideoStart", "value": False},
                    ],
                    "onMount": [
                        {
                            "type": "SendEvent",
                            "sequencer": "videoMountDiagnostic",
                            "delay": 500,
                            "arguments": ["videoDocumentMounted"],
                        },
                        {
                            "type": "Sequential",
                            "sequencer": "videoStartWatchdog",
                            "commands": [
                                {"type": "Idle", "delay": 5500},
                                {
                                    "type": "SendEvent",
                                    "when": "${!videoStarted}",
                                    "arguments": ["mediaStartTimeout"],
                                },
                                {"type": "Idle", "delay": 6000},
                                {
                                    "type": "SendEvent",
                                    "when": "${!videoStarted}",
                                    "arguments": ["mediaStalled"],
                                },
                            ],
                        },
                    ],
                    "items": [
                        # 1. Fondo dinámico con color de la carátula + degradado oscuro nativo
                        {
                            "type": "Frame",
                            "id": "solidBackdrop",
                            "position": "absolute",
                            "top": 0,
                            "left": 0,
                            "width": "100%",
                            "height": "100%",
                            "backgroundColor": "${backdropColor}",
                        },
                        {
                            "type": "Frame",
                            "id": "backdropVignette",
                            "position": "absolute",
                            "top": 0,
                            "left": 0,
                            "width": "100%",
                            "height": "100%",
                            "background": {
                                "type": "linear",
                                "angle": 145,
                                "colorRange": ["rgba(11, 15, 23, 0.12)", "rgba(11, 15, 23, 0.88)"],
                                "inputRange": [0, 1],
                            },
                        },
                        # 2. Reproductor Video sin oclusión detrás de capas opacas (evita congelado del compositor en Vega OS)
                        {
                            "type": "Video",
                            "id": "mainVideoPlayer",
                            "position": "absolute",
                            "left": "4dp",
                            "top": "4dp",
                            "width": "16dp",
                            "height": "9dp",
                            "opacity": 0.02,
                            "source": [video_url],
                            "autoplay": True,
                            "screenLock": True,
                            "scale": "best-fill",
                            "audioTrack": "foreground",
                            "onPlay": [
                                {"type": "SetValue", "componentId": "rootContainer", "property": "videoPaused", "value": False},
                                {"type": "SetValue", "componentId": "rootContainer", "property": "videoStarted", "value": True},
                                {
                                    "type": "SendEvent",
                                    "sequencer": "videoStartedDiagnostic",
                                    "when": "${!reportedVideoStart}",
                                    "arguments": ["mediaStarted"],
                                },
                                {"type": "SetValue", "componentId": "rootContainer", "property": "reportedVideoStart", "value": True},
                            ],
                            "onPause": [
                                {"type": "SetValue", "componentId": "rootContainer", "property": "videoPaused", "value": True},
                            ],
                            "onTimeUpdate": [
                                {"type": "SetValue", "componentId": "rootContainer", "property": "progressTime", "value": "${Math.max(0, event.currentTime)}"},
                                {"type": "SetValue", "componentId": "rootContainer", "property": "progressDuration", "value": "${event.duration}"},
                            ],
                            "onTrackReady": [
                                {"type": "SendEvent", "sequencer": "videoReadyDiagnostic", "arguments": ["mediaReady"]},
                            ],
                            "onTrackFail": [
                                {
                                    "type": "SendEvent",
                                    "sequencer": "videoFailDiagnostic",
                                    "arguments": ["mediaFailed", "${event.errorCode}"],
                                }
                            ],
                            "onEnd": [
                                {
                                    "type": "SendEvent",
                                    "arguments": [
                                        "videoEnded",
                                        "${sugg0Id}",
                                        "${sugg0Title}",
                                        "${sugg0Channel}",
                                    ],
                                }
                            ],
                        },
                        # 3. Carátula principal nítida (izquierda)
                        {
                            "type": "Image",
                            "id": "thumbnailPoster",
                            "position": "absolute",
                            "left": "48dp",
                            "top": "58dp",
                            "width": "216dp",
                            "height": "216dp",
                            "borderRadius": "16dp",
                            "scale": "best-fill",
                            "source": "${currentPoster}",
                        },
                        # 5. Metadatos y controles (derecha)
                        {
                            "type": "Container",
                            "id": "infoAndControls",
                            "position": "absolute",
                            "left": "292dp",
                            "right": "40dp",
                            "top": "58dp",
                            "direction": "column",
                            "items": [
                                {
                                    "type": "Text",
                                    "id": "trackTitleText",
                                    "width": "100%",
                                    "text": "${currentTitle}",
                                    "fontSize": "28dp",
                                    "fontWeight": "bold",
                                    "color": "#FFFFFF",
                                    "maxLines": 2,
                                },
                                {
                                    "type": "Text",
                                    "id": "trackSubtitleText",
                                    "width": "100%",
                                    "text": "${currentSubtitle}",
                                    "fontSize": "18dp",
                                    "color": "#CBD5E1",
                                    "marginTop": "6dp",
                                    "maxLines": 1,
                                },
                                {
                                    "type": "Container",
                                    "id": "transportRow",
                                    "direction": "row",
                                    "alignItems": "center",
                                    "marginTop": "18dp",
                                    "height": "60dp",
                                    "items": [
                                        _build_circle_button(
                                            button_id="btnPrevious",
                                            size=52,
                                            bg_color="rgba(255, 255, 255, 0.16)",
                                            icon_id="icon_prev",
                                            icon_source="iconPrev",
                                            icon_size=24,
                                            label="Canción anterior",
                                            on_press=[
                                                {"type": "SetValue", "componentId": "rootContainer", "property": "isLoading", "value": True},
                                                {"type": "ControlMedia", "componentId": "mainVideoPlayer", "command": "pause", "when": "${!videoPaused}"},
                                                {"type": "SendEvent", "delay": 250, "arguments": ["prevTrack"]},
                                            ],
                                        ),
                                        _build_circle_button(
                                            button_id="btnPlayPause",
                                            size=60,
                                            bg_color="#FFFFFF",
                                            icon_id="playPauseIcon",
                                            icon_source="${videoPaused ? 'iconPlay' : 'iconPause'}",
                                            icon_size=28,
                                            label="Reproducir o pausar",
                                            margin_left=18,
                                            on_press=[
                                                {
                                                    "type": "ControlMedia",
                                                    "componentId": "mainVideoPlayer",
                                                    "command": "${videoPaused ? 'play' : 'pause'}",
                                                },
                                            ],
                                        ),
                                        _build_circle_button(
                                            button_id="btnNext",
                                            size=52,
                                            bg_color="rgba(255, 255, 255, 0.16)",
                                            icon_id="icon_next",
                                            icon_source="iconNext",
                                            icon_size=24,
                                            label="Siguiente canción",
                                            margin_left=18,
                                            on_press=[
                                                {"type": "SetValue", "componentId": "rootContainer", "property": "isLoading", "value": True},
                                                {"type": "ControlMedia", "componentId": "mainVideoPlayer", "command": "pause", "when": "${!videoPaused}"},
                                                {"type": "SendEvent", "delay": 250, "arguments": ["nextTrack"]},
                                            ],
                                        ),
                                        _build_circle_button(
                                            button_id="btnVoiceSearch",
                                            size=52,
                                            bg_color="rgba(255, 255, 255, 0.12)",
                                            icon_id="icon_mic",
                                            icon_source="iconMic",
                                            icon_size=22,
                                            label="Pedir otra canción",
                                            margin_left=18,
                                            on_press=[
                                                {"type": "ControlMedia", "componentId": "mainVideoPlayer", "command": "pause", "when": "${!videoPaused}"},
                                                {"type": "SendEvent", "delay": 250, "arguments": ["changeSong"]},
                                            ],
                                        ),
                                    ],
                                },
                            ],
                        },
                        # 6. Recomendaciones numeradas (sin borde celeste)
                        {
                            "type": "Container",
                            "id": "suggestionsWrapper",
                            "position": "absolute",
                            "left": "292dp",
                            "right": "40dp",
                            "bottom": "76dp",
                            "height": "88dp",
                            "display": "${(sugg0Visible || sugg1Visible || sugg2Visible) ? 'normal' : 'invisible'}",
                            "direction": "column",
                            "items": [
                                {
                                    "type": "Text",
                                    "text": "A continuación",
                                    "fontSize": "12dp",
                                    "fontWeight": "bold",
                                    "color": "#94A3B8",
                                    "marginBottom": "6dp",
                                },
                                {
                                    "type": "Container",
                                    "direction": "row",
                                    "justifyContent": "spaceBetween",
                                    "width": "100%",
                                    "height": "62dp",
                                    "items": [
                                        _build_suggestion_card(0),
                                        _build_suggestion_card(1),
                                        _build_suggestion_card(2),
                                    ],
                                },
                            ],
                        },
                        # 7. Línea de tiempo táctil inferior
                        get_progress_apl_component(),
                    ],
                }
            ],
        },
    }


get_video_apl_document = get_music_apl_document
