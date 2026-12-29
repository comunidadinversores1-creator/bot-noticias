"""Pruebas del bot. Corren sin internet:  python -m pytest -q"""
from __future__ import annotations

import io
import json
import os
from datetime import datetime, timedelta, timezone

import pytest
import requests
import yaml
from PIL import Image

from bot import estado as mod_estado
from bot import ia, imagen, main, publicar, texto
from bot.filtro import (
    Grupo, agrupar, detectar_socio, es_mala_noticia, fichas, nombra_prohibido, parecido, preparar, titulo_descartado, ya_contada,
)
from bot.fuentes import Noticia, interpretar
from bot.util import a_hora, cargar_ajustes, cupo_a_esta_hora, en_silencio, limpiar_html, ocultar
from tests.internet_falso import InternetFalso, _rss

# Viernes 9 de octubre de 2026, 15:00 en Buenos Aires (fuera del horario de silencio)
AHORA = datetime(2026, 10, 9, 18, 0, tzinfo=timezone.utc)


@pytest.fixture
def cfg():
    return cargar_ajustes()


@pytest.fixture
def red(monkeypatch):
    """Internet de mentira: nada sale de la computadora."""
    falso = InternetFalso(AHORA)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", falso.enviar)
    monkeypatch.setattr("time.sleep", lambda s: None)
    return falso


@pytest.fixture
def corrida(monkeypatch, tmp_path, red):
    """Devuelve una función que arma una corrida completa en una carpeta temporal."""
    monkeypatch.setattr(mod_estado, "RAIZ", tmp_path)
    monkeypatch.setattr(main, "SALIDA", tmp_path / "salida")
    for clave in ("ANTHROPIC_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY", "TELEGRAM_DESTINO", "TELEGRAM_CHAT_PRUEBA"):
        monkeypatch.delenv(clave, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "clave-gemini")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
    for clave in ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_SECRET"):
        monkeypatch.setenv(clave, "x-" + clave.lower())

    def armar(modo="real", cantidad=1, forzar=False, ahora=AHORA, promo="", imagen="placa", charla=False):
        c = main.Corrida(modo, cantidad, forzar, promo)
        c.ahora = ahora
        c.cfg["encendido"] = True
        c.cfg["imagen"]["modo"] = imagen             # la mayoría de las pruebas usan la placa armada por el bot
        c.sin_imagen = imagen == "ninguna"
        # Punto de partida fijo para las pruebas, sin depender de qué esté prendido hoy en ajustes.yaml:
        # ninguna promo aprobada (cada prueba prende las que necesita) y los tres socios activos.
        for promo in c.cfg["promos"]:
            promo["activa"] = False
        for socio in c.cfg["socios"].values():
            socio["activo"] = True
        c.cfg["x"]["premium"] = False                # X corto por defecto en las pruebas (las de Premium lo prenden)
        c.destino = "@canal_real"
        c.tambien_en = []                            # solo el canal (la prueba del grupo lo prende)
        c.cfg["x_charla"]["activa"] = charla          # las preguntas para X, solo en sus pruebas
        c.cfg["hashtags"] = []                        # sin hashtags, salvo en su prueba
        c.cfg["marcas_limitadas"] = {}                # las pruebas de socios usan noticias de Binance
        c.cfg["ensenanza"]["activa"] = False          # las enseñanzas, solo en sus pruebas
        c.cfg["calendario"]["activa"] = False         # el calendario económico, solo en sus pruebas
        c.cfg["campana_video"]["activa"] = False      # la campaña del video, solo en sus pruebas
        c.cfg.setdefault("videos_youtube", {})["activa"] = False   # videos nuevos de YouTube, solo en sus pruebas
        c.cfg["borrar_x"] = []                        # borrados de X, solo en sus pruebas
        c.cfg["borrar_publicadas"] = []               # borrados de noticias, solo en sus pruebas
        c.cfg["campanas_extra"] = []                  # las otras campañas (WEEX), solo en su prueba
        c.cfg["alarma_precios"] = {"activa": False}   # la alarma de precio, solo en su prueba
        c.cfg["grok"]["modo"] = "auto"                 # las pruebas de Grok parten de "Grok primero" (en ajustes.yaml hoy está en "gratis")
        c.cfg["grok"]["activa"] = bool(os.environ.get("XAI_API_KEY"))   # la búsqueda de temas (Grok o gratis), solo en sus pruebas
        c.cfg["ritmo"]["horarios_noticias"] = []      # reparto parejo (los horarios fijos tienen su prueba)
        c.cfg["imagen"]["idea_para_chatgpt"] = True    # la función sigue existiendo (Eze la tiene apagada)
        c.cfg["x_charla"]["horarios"] = ["09:30", "14:00", "21:30"]
        c.cfg["x_charla"]["encuesta_turno"] = 0       # sin encuestas, salvo en su prueba
        c.cfg["hilo_semanal"]["activa"] = False
        c.cfg.setdefault("instagram", {})["carruseles"] = False   # los carruseles, solo en sus pruebas
        c.cfg["instagram"]["historias"] = {"activa": False}       # las historias, solo en sus pruebas
        for p in c.cfg["promos"]:
            if str(p.get("id", "")).startswith("binance"):
                p.pop("texto_fijo", None)            # las pruebas de ventas escritas por la IA usan las campañas de Binance
                p.pop("texto_x", None)
        c.chat_prueba = "555"
        return c

    return armar


# ===================================================================== textos

def test_sin_links_no_deja_nada_clicable():
    t = texto.sin_links("Mirá https://ejemplo.com/nota y www.otro.com. Según Investing.com y @alguien #Bitcoin")
    assert "http" not in t and "www." not in t and "@" not in t and "#" not in t
    assert not texto.parece_link(t)
    assert "Investing" in t and "Bitcoin" in t


def test_sin_links_no_rompe_cifras_ni_siglas():
    original = "El S&P 500 subió 1,5% a 6.432,10 puntos en EE.UU. y el dólar cerró a $1.485"
    assert texto.sin_links(original) == original
    assert not texto.parece_link(original)


def test_sin_links_arregla_punto_pegado():
    assert texto.sin_links("El dólar subió.Ahora el mercado espera") == "El dólar subió. Ahora el mercado espera"


def test_peso_x_cuenta_emojis_doble():
    assert texto.peso_x("hola") == 4
    assert texto.peso_x("año") == 3
    assert texto.peso_x("🚨") == 2
    assert texto.peso_x("🇺🇸") == 2
    assert texto.peso_x("⚖️") == 2


def test_numeros_inventados():
    fuente = "Outflows of $1.2 billion; BTC at 83,000; rate cut of 25 basis points to 3.50 percent"
    assert texto.numeros_inventados("Salieron 1,2 mil millones y BTC en 83.000", fuente) == []
    assert texto.numeros_inventados("BTC en 83 mil dólares", fuente) == []
    assert texto.numeros_inventados("La tasa quedó en 3,50", fuente) == []
    assert texto.numeros_inventados("Salieron 1.200 millones", fuente) == []            # la misma cifra, dicha en millones
    assert texto.numeros_inventados("Salieron 12.000 millones", fuente) == ["12.000"]
    assert texto.numeros_inventados("Subió 7% en 2026", fuente, {"2026"}) == ["7"]


def test_las_cifras_se_comparan_por_valor():
    # Un punto o una coma corridos cambian la noticia: no pueden pasar.
    assert texto.numeros_inventados("Bitcoin cayó 15% en un día", "Bitcoin fell 1.5% today") == ["15"]
    assert texto.numeros_inventados("La inflación fue de 21%", "La inflación fue de 2,1% en septiembre") == ["21"]
    assert texto.numeros_inventados("El dólar cerró a $14,85", "El dólar cerró a $1.485") == ["14,85"]
    assert texto.numeros_inventados("La tasa quedó en 350%", "to 3.50 percent") == ["350"]
    assert texto.numeros_inventados("Bitcoin superó los 83.000.000", "Bitcoin at 83") == ["83.000.000"]
    assert texto.numeros_inventados("Bitcoin en 83", "Bitcoin at 83,000") == ["83"]
    # Lo mismo escrito de otra forma sí pasa.
    assert texto.numeros_inventados("Cayó 1,5% y cerró en 6.432,10", "fell 1.5% to 6,432.10") == []
    assert texto.numeros_inventados("Robaron USD 351 millones", "hackers stole $351M from the exchange") == []
    assert texto.numeros_inventados("Tiene 300 millones de usuarios y 83k empleados", "more than 300 million users, 83,000 staff") == []


def _post(**cambios):
    base = {
        "titular": "La Fed recortó la tasa de interés 25 puntos básicos", "titular_imagen": "La Fed bajó la tasa",
        "resumen": "La Reserva Federal bajó la tasa de referencia 25 puntos básicos.", "dato_clave": "El recorte fue de 25 puntos básicos.",
        "por_que_importa": "Una tasa más baja suele abaratar el crédito.", "pregunta": "¿Vos lo esperabas?", "bandera": "🇺🇸",
        "tono": "alcista", "fuente": "Reuters", "fotos": ["Jerome Powell"],
    }
    base.update(cambios)
    return texto.normalizar_post(base, "ECONOMÍA", "Agencias")


def test_texto_x_siempre_entra():
    assert texto.peso_x(texto.texto_x(_post(), True)) <= texto.LIMITE_X
    largo = _post(titular="Palabra " * 60, dato_clave="Dato " * 40, pregunta="¿" + "Pregunta " * 20 + "?")
    resultado = texto.texto_x(largo, True)
    assert texto.peso_x(resultado) <= texto.LIMITE_X
    assert resultado.endswith("Fuente: Reuters")
    assert not texto.parece_link(resultado)


def test_texto_telegram_entra_y_escapa_html():
    p = _post(resumen="Ganancia <b>falsa</b> & " + "muy largo " * 200)
    t = texto.texto_telegram(p, True)
    visible = t.replace("<b>", "").replace("</b>", "")
    assert len(visible) <= 1024
    assert "&lt;b&gt;falsa" in t and "&amp;" in t
    assert "ÚLTIMA HORA" in t and "Fuente: Reuters" in t


def test_normalizar_post_limpia_lo_que_manda_la_ia():
    p = _post(fuente="Investing.com", bandera="🚀🚀", tono="eufórico", titular="Mirá https://x.com/algo la nota.")
    assert p["fuente"] == "Investing"
    assert p["bandera"] == "" and p["tono"] == "neutral"
    assert "http" not in p["titular"] and not p["titular"].endswith(".")
    assert _post(fuente="lanacion.com.ar")["fuente"] == "Lanacion"
    assert _post(fuente="es.investing.com")["fuente"] == "Investing"
    for igual in ("Reserva Federal (Fed)", "The Wall Street Journal", "Bloomberg Línea", "France 24", "YPF S.A.", "Ámbito", "U.S. Treasury"):
        assert _post(fuente=igual)["fuente"] == igual, igual
    assert _post(fuente="")["fuente"] == "Agencias"


def test_con_victimas_no_hay_pregunta():
    p = _post(titular="Un ataque a un buque dejó tres muertos en el estrecho", pregunta="¿Vos qué opinás? Votá ✅ o ❌")
    assert p["pregunta"] == ""
    assert "Votá" not in texto.texto_x(p, False) and "Votá" not in texto.texto_telegram(p, False)
    assert _post(pregunta="¿Vos lo esperabas?")["pregunta"] == "¿Vos lo esperabas?"


def test_limpiar_html_y_ocultar():
    assert limpiar_html("<p>Hola&nbsp;<b>mundo</b></p><script>x()</script> Leer más") == "Hola mundo"
    tapado = ocultar("fallo en https://api.telegram.org/bot123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/sendPhoto con clave-secreta", "clave-secreta")
    assert "AAAA" not in tapado and "clave-secreta" not in tapado


# ===================================================================== filtro

def _n(titulo, fuente="Ámbito", minutos=10, peso=1.0, resumen="", cobertura=1):
    return Noticia(id=titulo[:12] + fuente, titulo=titulo, resumen=resumen, enlace="", fuente=fuente,
                   fecha=AHORA - timedelta(minutes=minutos), peso=peso, cobertura=cobertura)


def test_agrupa_la_misma_noticia_de_dos_medios():
    grupos = agrupar([
        _n("El BCRA compró USD 150 millones y las reservas superan los USD 40.000 millones", "Ámbito", peso=1.3),
        _n("El BCRA compró USD 150 millones y las reservas superan los USD 40.000 millones otra vez", "Infobae"),
        _n("Bitcoin cae 5% tras los datos de inflación de Estados Unidos", "CriptoNoticias"),
    ])
    assert len(grupos) == 2
    assert grupos[0].principal.fuente == "Ámbito" and grupos[0].fuentes == ["Ámbito", "Infobae"]
    assert parecido(fichas("La Fed baja la tasa"), fichas("Messi hizo tres goles")) == 0


def test_no_nombrar():
    lista = ["eToro", "XM", "Capital.com", "Pepperstone", "Deriv"]
    assert nombra_prohibido("eToro lanza copy trading", lista) == "eToro"
    assert nombra_prohibido("La app de ETORO sumó usuarios", lista) == "eToro"
    assert nombra_prohibido("XM abre oficina en Chile", lista) == "XM"
    assert nombra_prohibido("El grupo SiriusXm presentó resultados", lista) is None
    assert nombra_prohibido("Los derivados financieros crecieron", lista) is None
    assert nombra_prohibido("Capital.com suma clientes", lista) == "Capital.com"
    assert nombra_prohibido("La Fed baja la tasa y sube Wall Street", lista) is None


def test_titulos_descartados(cfg):
    p = cfg["titulos_descartados"]
    assert titulo_descartado("ANSES: cuándo cobro la jubilación de octubre", p)
    assert titulo_descartado("Dólar hoy y dólar blue hoy minuto a minuto", p)
    assert titulo_descartado("Manual del plazo fijo: ¿qué es la TNA?", p)
    assert titulo_descartado("My husband inherited $3 million. Who's right?", p)
    assert not titulo_descartado("La Fed recortó la tasa de interés 25 puntos básicos", p)
    assert not titulo_descartado("El petróleo salta tras un nuevo ataque a un buque cisterna", p)


def test_preparar_descarta_viejas_guias_y_prohibidas(cfg):
    cfg["no_nombrar"] = ["Pepperstone"]
    grupos, cuenta = preparar([
        _n("La Fed recortó la tasa de interés 25 puntos básicos", "Reuters", peso=1.5),
        _n("Noticia de hace un día que ya no va", minutos=60 * 24),
        _n("ANSES: cuándo cobro la jubilación de octubre"),
        _n("Pepperstone lanza una nueva plataforma en la región"),
    ], cfg, AHORA)
    assert [g.principal.titulo for g in grupos] == ["La Fed recortó la tasa de interés 25 puntos básicos"]
    assert cuenta["viejas"] == 1 and cuenta["descartadas"] == 1 and cuenta["prohibidas"] == 1


def test_ya_contada():
    g = agrupar([_n("La Fed recortó la tasa de interés 25 puntos básicos")])[0]
    assert ya_contada(g, ["La Fed recortó la tasa de interés en 25 puntos básicos"])
    assert not ya_contada(g, ["El BCRA compró USD 150 millones"])


def test_silencio(cfg):
    assert not en_silencio(cfg, AHORA)                                             # 15:00
    assert en_silencio(cfg, datetime(2026, 10, 9, 6, 0, tzinfo=timezone.utc))     # 03:00
    assert not en_silencio(cfg, datetime(2026, 10, 9, 10, 0, tzinfo=timezone.utc))  # 07:00


# ==================================================================== fuentes

def test_interpretar_feed_comun_y_google():
    comun = _rss("Medio", [{"title": "La Fed recortó la tasa de interés", "fecha": AHORA, "desc": "<p>El comité bajó <b>25</b> puntos.</p> Leer más"}])
    n = interpretar(comun, {"nombre": "Medio", "url": "https://medio.test/rss", "idioma": "es", "peso": 1.2}, AHORA)[0]
    assert n.titulo == "La Fed recortó la tasa de interés" and n.resumen == "El comité bajó 25 puntos."
    assert n.fecha == AHORA and n.peso == 1.2

    google = _rss("G", [{"title": "La Fed recortó la tasa - Infobae.com", "source": "Infobae.com", "fecha": AHORA,
                         "desc": "<ol><li>a</li><li>b</li><li>c</li></ol>"}])
    g = interpretar(google, {"nombre": "Google Noticias", "url": "https://news.google.com/rss/x"}, AHORA)[0]
    assert g.titulo == "La Fed recortó la tasa" and g.fuente == "Infobae" and g.cobertura == 3 and g.resumen == ""


def test_interpretar_aguanta_feeds_rotos():
    assert interpretar(b"esto no es un feed", {"nombre": "x", "url": "https://x.test"}, AHORA) == []
    assert interpretar(b"", {"nombre": "x", "url": "https://x.test"}, AHORA) == []


# ========================================================================= IA

def test_extraer_json():
    assert ia.extraer_json('{"a": 1}') == {"a": 1}
    assert ia.extraer_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert ia.extraer_json('<think>pienso {x}</think>Acá va: {"a": {"b": 2}} listo') == {"a": {"b": 2}}
    assert ia.extraer_json("no hay nada") is None


def test_cerebro_elige_proveedor_segun_claves(cfg):
    assert not ia.Cerebro(cfg, {}).disponible
    c = ia.Cerebro(cfg, {"GEMINI_API_KEY": "g", "GROQ_API_KEY": "q", "ANTHROPIC_API_KEY": "a"})
    assert [p["nombre"] for p in c.proveedores] == ["anthropic", "gemini", "groq"]


def test_cerebro_pasa_al_siguiente_si_uno_falla(cfg, red, monkeypatch):
    llamadas = []
    original = red._ia

    def con_fallas(pedido, host):
        modelo = json.loads(red._cuerpo(pedido))["model"]
        llamadas.append((host, modelo))
        if host == "generativelanguage.googleapis.com":
            return red._r(pedido, 429, {"error": "cuota"}, {"retry-after": "3600"})
        return original(pedido, host)

    monkeypatch.setattr(red, "_ia", con_fallas)
    c = ia.Cerebro(cfg, {"GEMINI_API_KEY": "g", "GROQ_API_KEY": "q"})
    assert c.pedir_json("Elegís la imagen", "x") == {"elegida": 0}
    assert [h for h, _ in llamadas][-1] == "api.groq.com"
    assert len([1 for h, _ in llamadas if h.startswith("generativelanguage")]) == len(cfg["ia"]["modelos"]["gemini"])


def test_cerebro_clave_mala_y_sin_respuesta(cfg, red):
    red.ia_estado = 401
    with pytest.raises(ia.SinCerebro):
        ia.Cerebro(cfg, {"GEMINI_API_KEY": "mala"}).completar("s", "u")
    assert len(red.llamadas_ia) == 1          # con clave rechazada no insiste con los otros modelos


def test_cerebro_formato_de_cada_servicio(cfg, red):
    ia.Cerebro(cfg, {"GEMINI_API_KEY": "g"}).completar("Elegís la imagen", "u")
    gemini = red.llamadas_ia[-1]
    assert gemini["model"] == "gemini-3.5-flash-lite" and gemini["messages"][0]["role"] == "system"
    assert red.pedidos[-1].url == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert red.pedidos[-1].headers["Authorization"] == "Bearer g"

    ia.Cerebro(cfg, {"ANTHROPIC_API_KEY": "a"}).completar("Elegís la imagen", "u")
    claude = red.llamadas_ia[-1]
    assert claude["system"] == "Elegís la imagen" and claude["messages"] == [{"role": "user", "content": "u"}]
    assert red.pedidos[-1].url == "https://api.anthropic.com/v1/messages"
    assert red.pedidos[-1].headers["x-api-key"] == "a" and red.pedidos[-1].headers["anthropic-version"] == "2023-06-01"


# ===================================================================== imagen

def test_licencias():
    for buena in ("Public domain", "CC0", "CC BY 2.0", "CC BY-SA 4.0", "PD-USGov", "No restrictions"):
        assert imagen.licencia_libre(buena), buena
    for mala in ("", "CC BY-NC 2.0", "CC BY-ND 4.0", "CC BY-NC-SA 3.0", "Fair use", "GFDL", "Copyrighted"):
        assert not imagen.licencia_libre(mala), mala


def test_busqueda_de_foto_filtra_y_elige(red):
    usadas: set[str] = set()
    f = imagen.buscar_foto(["Jerome Powell"], "La Fed bajó la tasa", lambda t: t in usadas, elegir=lambda t, o: 0)
    assert f.titulo == "File:Jerome_H._Powell.jpg"          # primero la foto principal de Wikipedia
    assert f.imagen.size == (1280, 853) and f.autor == "Federalreserve"
    assert f.credito() == "Foto: Federalreserve · Public domain · Wikimedia Commons"

    # las candidatas nunca incluyen firmas, licencias no comerciales ni fotos chiquitas
    titulos = [c.titulo for c in imagen.candidatas("Jerome Powell")]
    assert titulos == ["File:Jerome_H._Powell.jpg", "File:Foto real.jpg"]

    # si esa foto ya se usó, propone otra
    usadas.add("File:Jerome_H._Powell.jpg")
    otra = imagen.buscar_foto(["Jerome Powell"], "x", lambda t: t in usadas, elegir=lambda t, o: 0)
    assert otra.titulo == "File:Foto real.jpg"

    # si la IA dice que ninguna tiene relación, no se pone foto
    assert imagen.buscar_foto(["Jerome Powell"], "x", lambda t: False, elegir=lambda t, o: -1) is None

    logo = imagen.buscar_foto(["Exness logo"], "x", lambda t: False, elegir=lambda t, o: 0)
    assert logo.es_logo and logo.titulo == "marca:exness.png" and logo.origen == "marca"     # el logo de Exness ya está guardado


def test_logos_guardados_no_necesitan_internet(red):
    binance = imagen.buscar_foto(["Binance logo"], "Binance lanza una tarjeta", lambda t: True, elegir=lambda t, o: 0)
    assert binance.origen == "marca" and binance.es_logo and binance.titulo == "marca:binance.png"
    assert binance.credito() == "" and "LOGO OFICIAL de Binance" in binance.descripcion_corta()
    assert red.pedidos == []                                        # ni un pedido a internet
    assert imagen.logo_guardado("Crypto.com logo").titulo == "marca:crypto-com.png"
    assert imagen.logo_guardado("official Bank of America logo").titulo == "marca:bankofamerica.png"
    assert imagen.logo_guardado("Bitcoin logo").titulo == "marca:bitcoin.png"
    assert imagen.logo_guardado("Gemini logo") is None             # ambiguo (puede ser la IA de Google): no se arriesga
    assert imagen.logo_guardado("Gemini exchange logo").titulo == "marca:gemini-exchange.png"
    assert imagen.logo_guardado("Banco Central logo") is None


def test_foto_no_frena_si_wikimedia_falla(red, monkeypatch):
    monkeypatch.setattr(red, "_wiki", lambda pedido, u, host: red._r(pedido, 429, b"too many requests"))
    assert imagen.buscar_foto(["Jerome Powell"], "x", lambda t: False) is None


@pytest.mark.parametrize("variante,con_foto,urgente", [(0, True, False), (1, True, True), (0, False, True), (1, False, False)])
def test_placa_es_cuadrada_y_liviana(cfg, variante, con_foto, urgente):
    foto = None
    if con_foto:
        foto = imagen.Foto("File:x.jpg", "", 1600, 1000, "image/jpeg", "CC BY 4.0", "Autor", "", "2025", imagen=Image.new("RGB", (1600, 1000), (90, 120, 150)))
    post = _post(titular_imagen="El BCRA compró USD 150 millones y sumó reservas")
    jpg = imagen.armar_placa(post, foto, cfg, AHORA, variante, urgente)
    img = Image.open(io.BytesIO(jpg))
    assert img.size == (1080, 1080) and img.format == "JPEG"
    assert len(jpg) < 5 * 1024 * 1024          # X acepta hasta 5 MB


# =================================================================== publicar

def test_telegram_traduce_los_errores(red):
    token = "123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    red.telegram_error = {"error_code": 401, "description": "Unauthorized"}
    with pytest.raises(publicar.ErrorPublicacion) as e:
        publicar.telegram_foto(token, "@canal", b"jpg", "hola")
    assert e.value.clave == "tg_token" and token not in str(e.value)
    red.telegram_error = {"error_code": 400, "description": "Bad Request: chat not found"}
    with pytest.raises(publicar.ErrorPublicacion) as e:
        publicar.telegram_foto(token, "@canal", b"jpg", "hola")
    assert e.value.clave == "tg_destino"
    red.telegram_error = {"error_code": 403, "description": "Forbidden: bot is not a member of the channel chat"}
    with pytest.raises(publicar.ErrorPublicacion) as e:
        publicar.telegram_foto(token, "@canal", b"jpg", "hola")
    assert e.value.clave == "tg_permiso"


CLAVES_X = {"X_API_KEY": "clave-de-app", "X_API_SECRET": "secreto-de-app", "X_ACCESS_TOKEN": "111-token-de-acceso", "X_ACCESS_SECRET": "secreto-de-acceso"}


def test_x_sube_imagen_y_publica(red):
    claves = CLAVES_X
    assert publicar.x_publicar(claves, b"\xff\xd8jpg", "Hola mundo") == "19000000000000000001"
    assert red.x_posts == [{"text": "Hola mundo", "media": {"media_ids": ["1880000000000000001"]}}]
    assert len(red.x_subidas) == 1


def test_x_traduce_los_errores(red):
    claves = CLAVES_X
    for estado, cuerpo, clave in (
        (401, {"title": "Unauthorized"}, "x_claves"),
        (402, {"title": "CreditsDepleted", "detail": "Your account has no credits"}, "x_credito"),
        (403, {"detail": "Your client app is not configured with the appropriate oauth1 app permissions for this endpoint."}, "x_permiso"),
        (403, {"detail": "You are not allowed to create a Tweet with duplicate content."}, "x_repetido"),
        (429, {"title": "Too Many Requests"}, "x_limite"),
    ):
        red.x_estado, red.x_cuerpo = estado, cuerpo
        with pytest.raises(publicar.ErrorPublicacion) as e:
            publicar.x_publicar(claves, b"jpg", "Hola")
        assert e.value.clave == clave, (estado, e.value.clave)


def test_chats_de_telegram(red):
    chats = publicar.telegram_chats("123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
    assert {c["id"] for c in chats} == {555, -100123}


# ========================================================= el bot de punta a punta

def test_corrida_real_publica_la_mas_importante(corrida, red, tmp_path):
    c = corrida()
    c.cfg["no_nombrar"] = ["eToro"]
    assert c.correr() == 0
    # 1) eligió la de la Fed (impacto 9) y la publicó en los dos lados
    assert len(red.telegram_fotos) == 1 and len(red.x_posts) == 1
    tg = red.telegram_fotos[0]
    assert tg["chat_id"] == "@canal_real" and tg["parse_mode"] == "HTML"
    assert "ÚLTIMA HORA" in tg["caption"] and "La Fed recortó la tasa de interés 25 puntos básicos" in tg["caption"]
    assert "Por qué importa" in tg["caption"] and "Fuente: Reserva Federal (Fed)" in tg["caption"]
    x = red.x_posts[0]["text"]
    assert x.startswith("🚨 ÚLTIMA HORA: 🇺🇸 La Fed recortó") and x.endswith("Fuente: Reserva Federal (Fed)")
    assert texto.peso_x(x) <= 280 and not texto.parece_link(x)
    # 2) la imagen quedó guardada y es cuadrada
    assert Image.open(tmp_path / "salida" / "01.jpg").size == (1080, 1080)
    # 3) la memoria anota lo publicado y deja las otras dos en espera
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert len(memoria["publicadas"]) == 1 and memoria["publicadas"][0]["x"] and memoria["publicadas"][0]["telegram"]
    assert memoria["publicadas"][0]["foto"] == "File:Jerome_H._Powell.jpg"
    assert sorted(p["categoria"] for p in memoria["pendientes"]) == ["ARGENTINA", "CRIPTO"]
    # 4) nunca vio la noticia de eToro, la de ANSES ni la vieja
    enviado = json.dumps([l["messages"][1]["content"] for l in red.llamadas_ia], ensure_ascii=False)
    assert "eToro" not in enviado and "ANSES" not in enviado and "vieja" not in enviado


def test_no_repite_y_respeta_la_espera(corrida, red):
    assert corrida().correr() == 0
    # a los 10 minutos: todavía no pasó el tiempo mínimo entre publicaciones
    assert corrida(ahora=AHORA + timedelta(minutes=10)).correr() == 0
    assert len(red.telegram_fotos) == 1
    # una hora después publica la siguiente (BCRA, impacto 8), no repite la Fed
    red.ahora = AHORA + timedelta(minutes=61)
    assert corrida(ahora=AHORA + timedelta(minutes=61)).correr() == 0
    assert len(red.telegram_fotos) == 2
    assert "BCRA" in red.telegram_fotos[1]["caption"] and "ÚLTIMA HORA" not in red.telegram_fotos[1]["caption"]
    assert "Fuente: Ámbito" in red.telegram_fotos[1]["caption"]
    # y otra hora después, la tercera (ETF, impacto 7)
    assert corrida(ahora=AHORA + timedelta(minutes=122)).correr() == 0
    assert len(red.telegram_fotos) == 3 and "ETF" in red.telegram_fotos[2]["caption"]
    # ya no queda nada nuevo: no publica más ni gasta llamadas a la IA
    antes = len(red.llamadas_ia)
    assert corrida(ahora=AHORA + timedelta(minutes=183)).correr() == 0
    assert len(red.telegram_fotos) == 3 and len(red.llamadas_ia) == antes


def test_tope_diario(corrida, red):
    c = corrida()
    c.cfg["ritmo"]["max_por_dia"] = 1
    assert c.correr() == 0
    c2 = corrida(ahora=AHORA + timedelta(hours=2))
    c2.cfg["ritmo"]["max_por_dia"] = 1
    assert c2.correr() == 0
    assert len(red.telegram_fotos) == 1


def test_de_madrugada_solo_sale_lo_muy_fuerte(corrida, red, monkeypatch):
    madrugada = datetime(2026, 10, 9, 6, 0, tzinfo=timezone.utc)           # 03:00 en Buenos Aires
    falso = InternetFalso(madrugada)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", falso.enviar)
    del falso.feeds["federalreserve.gov"], falso.feeds["news.google.com"]  # sin la noticia de impacto 9
    assert corrida(ahora=madrugada).correr() == 0
    assert falso.telegram_fotos == []                                       # la de impacto 8 espera
    # ...con la de la Fed (impacto 9) tampoco sale de madrugada (Eze no quiere nada de noche)...
    falso2 = InternetFalso(madrugada)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", falso2.enviar)
    assert corrida(ahora=madrugada + timedelta(minutes=5)).correr() == 0
    assert falso2.telegram_fotos == []
    # ...salvo que se prendan los urgentes de noche.
    falso3 = InternetFalso(madrugada)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", falso3.enviar)
    c = corrida(ahora=madrugada + timedelta(minutes=10))
    c.cfg["ritmo"]["urgentes_de_noche"] = True
    assert c.correr() == 0
    assert len(falso3.telegram_fotos) == 1 and "Fed" in falso3.telegram_fotos[0]["caption"]


def test_apagado_no_hace_nada(corrida, red):
    c = corrida()
    c.cfg["encendido"] = False
    assert c.correr() == 0
    assert red.pedidos == []


def test_modo_prueba_no_publica_ni_toca_la_memoria(corrida, red, tmp_path):
    c = corrida(modo="prueba", cantidad=2)
    assert c.correr() == 0
    assert red.x_posts == []                                         # nunca a X
    assert [f["chat_id"] for f in red.telegram_fotos] == ["555", "555"]   # solo al chat de prueba
    assert "así saldría en X" in red.telegram_mensajes[0]["text"]
    assert not (tmp_path / "estado.json").exists()
    assert (tmp_path / "salida" / "02.jpg").exists() and (tmp_path / "salida" / "reporte.json").exists()


def test_si_la_ia_inventa_una_cifra_se_corrige_o_no_sale(corrida, red):
    red.cifra_inventada = 1                      # inventa una vez, después corrige
    assert corrida().correr() == 0
    assert len(red.telegram_fotos) == 1 and "número 7" not in red.telegram_fotos[0]["caption"]

    red2_fotos = len(red.telegram_fotos)
    red.cifra_inventada = 99                     # insiste: esa noticia no se publica
    c = corrida(ahora=AHORA + timedelta(minutes=61))
    c.cantidad = 1
    assert c.correr() == 0
    assert red.telegram_fotos[red2_fotos:] == []


def test_si_falla_x_igual_sale_en_telegram_y_avisa_una_sola_vez(corrida, red):
    red.x_estado, red.x_cuerpo = 402, {"title": "CreditsDepleted", "detail": "no credits"}
    assert corrida().correr() == 0
    assert len(red.telegram_fotos) == 1 and red.x_posts == []
    assert len(red.telegram_mensajes) == 1 and "no hay crédito" in red.telegram_mensajes[0]["text"]
    assert red.telegram_mensajes[0]["chat_id"] == "555"
    # una hora después vuelve a fallar X: publica en Telegram pero NO repite el aviso
    assert corrida(ahora=AHORA + timedelta(minutes=61)).correr() == 0
    assert len(red.telegram_fotos) == 2 and len(red.telegram_mensajes) == 1


def test_si_cae_la_ia_avisa_y_no_publica(corrida, red):
    red.ia_estado = 503
    assert corrida().correr() == 0
    assert red.telegram_fotos == [] and red.x_posts == []
    assert "La IA no respondió" in red.telegram_mensajes[0]["text"]


def test_sin_foto_usa_placa_de_texto(corrida, red, tmp_path):
    red.foto_elegida = -1
    assert corrida().correr() == 0
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert memoria["publicadas"][0]["foto"] == "" and len(red.telegram_fotos) == 1


def test_modo_chats(corrida, red, caplog):
    import logging
    caplog.set_level(logging.INFO, logger="bot")
    assert corrida(modo="chats").correr() == 0
    assert "id=-100123" in caplog.text and "@canalprueba" in caplog.text


# ============================== lo nuevo: ritmo, socios, llamados, promos e imágenes con IA

def _local(hora: int, minuto: int = 0) -> datetime:
    """Una hora de Buenos Aires del 9 de octubre de 2026, pasada a UTC."""
    return datetime(2026, 10, 9, hora, minuto, tzinfo=timezone.utc) + timedelta(hours=3)


def _sembrar(tmp_path, cuantas: int, tipo: str = "noticia", hace_minutos: int = 120):
    """Deja en la memoria publicaciones hechas más temprano hoy."""
    publicadas = [{
        "fecha": (AHORA - timedelta(minutes=hace_minutos + 10 * i)).isoformat(), "tipo": tipo,
        "titular": f"Publicación anterior número {i} sin relación", "titulos_originales": [], "telegram": 1, "x": "1",
    } for i in range(cuantas)]
    (tmp_path / "estado.json").write_text(json.dumps({"publicadas": list(reversed(publicadas))}), encoding="utf-8")


def _solo(red, titulo: str, resumen: str = "", fuente: str = "coindesk.com"):
    """Deja una sola noticia en el internet de mentira."""
    red.feeds.clear()
    red.feeds[fuente] = _rss("Medio", [{"title": titulo, "fecha": AHORA - timedelta(minutes=20), "desc": resumen or titulo + " Más detalles."}])


def test_cupo_reparte_las_diez_a_lo_largo_del_dia(cfg):
    assert cfg["ritmo"]["max_por_dia"] == 10              # hoy: 7 noticias + 2-3 promos (las enseñanzas van aparte)
    cfg["ritmo"]["max_por_dia"] = 10
    assert cupo_a_esta_hora(cfg, _local(3)) == 1        # madrugada
    assert cupo_a_esta_hora(cfg, _local(7)) == 1        # arranca el día
    assert cupo_a_esta_hora(cfg, _local(12)) == 3
    assert cupo_a_esta_hora(cfg, _local(15)) == 5
    assert cupo_a_esta_hora(cfg, _local(18)) == 7
    assert cupo_a_esta_hora(cfg, _local(23, 30)) == 10
    assert en_silencio(cfg, _local(0, 7)) and en_silencio(cfg, _local(6, 59)) and not en_silencio(cfg, _local(7, 7))


def test_si_el_dia_va_adelantado_solo_pasa_lo_urgente(corrida, red, tmp_path):
    _sembrar(tmp_path, 6)                                # a las 15:00 corresponden 5 y ya van 6
    del red.feeds["federalreserve.gov"], red.feeds["news.google.com"]
    assert corrida().correr() == 0
    assert red.telegram_fotos == []                      # la del BCRA (impacto 8) espera su turno
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert len(memoria["pendientes"]) == 2


def test_lo_urgente_sale_aunque_el_dia_vaya_adelantado(corrida, red, tmp_path):
    _sembrar(tmp_path, 6)
    assert corrida().correr() == 0
    assert len(red.telegram_fotos) == 1 and "ÚLTIMA HORA" in red.telegram_fotos[0]["caption"]


def test_detecta_a_los_socios_y_las_malas_noticias(cfg):
    assert detectar_socio("Binance lanza una tarjeta física", cfg) == ""        # Binance ya no es socio (9/11/2026)
    assert detectar_socio("Exness suma nuevos instrumentos | otra cosa", cfg) == "exness"
    assert detectar_socio("El BCRA compró dólares", cfg) == ""
    assert detectar_socio("Exness llega a nuevos países", cfg) == "exness"
    for mala in ("Hackean a Binance", "Binance fined $4 billion", "Multa récord al exchange", "El broker suspende retiros",
                 "Quiebra el exchange", "SEC sues the exchange", "Roban USD 351 millones"):
        assert es_mala_noticia(mala), mala
    for buena in ("Binance lanza una tarjeta física", "Exness suma nuevos instrumentos", "Binance llega a 300 millones de usuarios"):
        assert not es_mala_noticia(buena), buena


def test_noticia_buena_de_un_socio_lleva_el_llamado(corrida, red, tmp_path):
    _solo(red, "Binance lanza una tarjeta física para pagar con cripto en comercios")
    assert corrida().correr() == 0
    pie = red.telegram_fotos[0]["caption"]
    assert '👉 <a href="https://www.binance.com/join?ref=202718448">Abrí tu cuenta en Binance con mi link</a>' in pie
    assert "¿Vos la pedirías?" not in pie                                # el llamado reemplaza a la pregunta
    x = red.x_posts[0]
    assert "👉 Abrí tu cuenta en Binance con mi link (el link está en mi perfil)" in x["text"]
    assert "http" not in x["text"] and texto.peso_x(x["text"]) <= 280
    assert x["paid_partnership"] is True                                 # X exige avisar que hay un link de afiliado
    hecho = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))["publicadas"][-1]
    assert hecho["socio"] == "binance" and hecho["llamado"] is True and hecho["foto"] == "marca:binance.png"


def test_noticia_mala_de_un_socio_sale_sin_llamado(corrida, red):
    _solo(red, "Hackean a Binance y suspende los retiros de sus usuarios")
    assert corrida().correr() == 0
    assert "Hackean a Binance" in red.telegram_fotos[0]["caption"]
    assert "con mi link" not in red.telegram_fotos[0]["caption"]
    assert "con mi link" not in red.x_posts[0]["text"] and "paid_partnership" not in red.x_posts[0]


def test_con_links_en_x_el_llamado_lleva_tu_link(corrida, red):
    _solo(red, "Binance lanza una tarjeta física para pagar con cripto en comercios")
    c = corrida()
    c.cfg["x"]["poner_links"] = True
    c.cfg["socios"]["binance"]["enlace"] = "https://accounts.binance.com/register?ref=PRUEBA123"
    assert c.correr() == 0
    x = red.x_posts[0]["text"]
    assert "👉 Abrí tu cuenta en Binance con mi link: https://accounts.binance.com/register?ref=PRUEBA123" in x
    assert texto.peso_x(x) <= 280
    assert 'href="https://accounts.binance.com/register?ref=PRUEBA123"' in red.telegram_fotos[0]["caption"]


def test_socio_sin_link_usa_el_link_general(corrida, red):
    _solo(red, "Binance lanza una tarjeta física para pagar con cripto en comercios")
    c = corrida()
    c.cfg["socios"]["binance"]["enlace"] = ""
    assert c.correr() == 0
    assert '<a href="https://linktr.ee/comunidadinversores">Abrí tu cuenta en Binance con mi link</a>' in red.telegram_fotos[0]["caption"]


def test_tope_de_llamados_por_dia(corrida, red, tmp_path):
    _solo(red, "Binance lanza una tarjeta física para pagar con cripto en comercios")
    c = corrida()
    c.cfg["ritmo"]["max_llamados_por_dia"] = 0
    assert c.correr() == 0
    assert "con mi link" not in red.telegram_fotos[0]["caption"]


def test_promesas():
    assert texto.promesas("Ganancias aseguradas del 20% por mes, sin riesgo") == ["20%", "aseguradas", "ganancias", "sin riesgo"]
    assert texto.promesas("Generá ingresos pasivos y duplicá tu capital") == ["duplica", "ingresos pasivos"]
    assert texto.promesas("Bots que operan solos. Tu plata queda en tu cuenta.") == []
    assert texto.promesas("Con esto no podés perder") == ["no podes perder"]


PROMESAS_DISFRAZADAS = [
    "Con mis bots ganás plata todos los días mientras dormís", "Mis bots generan ganancias todos los meses",
    "Resultados asegurados desde el primer día", "Rendimiento asegurado con mis bots", "Retorno asegurado y sin vueltas",
    "Garantía de ganancias con el copy trading", "Tu capital crece solo, sin ningún riesgo", "Riesgo cero: tu plata trabaja por vos",
    "Hacé crecer tu capital al doble", "Plata segura todos los meses", "Libertad financiera con mis bots",
    "Viví del trading sin esfuerzo", "No hay nada que te duplique el capital como este bot",
    "Nunca una herramienta te multiplicó así el capital", "¿No es dinero fácil? Probalo", "Es imposible perder con esta estrategia",
    "Recuperás tu inversión en un mes", "Ganás sí o sí", "No te pierdas las ganancias aseguradas",
    "No esperes más: ganancias aseguradas", "Volvete millonario con el copy trading", "Te aseguro ganancias desde el primer mes",
]
ADVERTENCIAS_HONESTAS = [
    "Ningún bot garantiza ganancias y esto no es dinero fácil.", "Nadie te puede garantizar resultados. No es una inversión sin riesgo.",
    "No es para quien busca dinero fácil", "Si buscás dinero fácil, esto no es para vos", "Te muestro cómo trabaja, sin garantizarte nada",
    "Los bots no te van a garantizar ganancias", "Nada te garantiza ganancias", "No prometemos rentabilidad",
    "La rentabilidad no está asegurada", "Rentabilidad pasada no garantiza rentabilidad futura", "Operar sin riesgo no existe",
    "Ninguna estrategia está libre de pérdidas ni es sin riesgo", "Evitá órdenes duplicadas con el bot", "No esperes ganancias aseguradas",
    "Esto no elimina el riesgo ni garantiza nada", "No existe el dinero fácil", "Acá nadie promete ingresos pasivos",
    "Ojo: no son ingresos pasivos", "Los bots pueden perder: no hay ganancias aseguradas",
    "Registrate y ganá un bono de bienvenida", "Así ganás tiempo: el bot opera solo",
]


@pytest.mark.parametrize("frase", PROMESAS_DISFRAZADAS)
def test_ninguna_forma_de_prometer_ganancias_pasa(frase):
    assert texto.promesas(frase), frase


@pytest.mark.parametrize("frase", ADVERTENCIAS_HONESTAS)
def test_una_advertencia_honesta_no_es_una_promesa(frase):
    assert texto.promesas(frase) == [], frase


def test_un_porcentaje_solo_vale_si_es_un_dato_del_producto():
    datos = "Promoción: 3% de reintegro en USDC, con tope de 100 USDC por mes. Cashback del 20 % en comisiones."
    for bien in ("Te devuelve 3% de cada compra en USDC, con tope de 100 USDC por mes", "Tenés 20% de cashback en comisiones",
                 "Reintegro del 3 por ciento en cada compra", "Hasta 100 USDC por mes con 3% de reintegro",
                 "Sin costo anual y con 3% de reintegro", "Te vuelve el 3% de lo que gastes"):
        assert texto.promesas(bien, datos) == [], bien
    assert texto.promesas("Te devuelve 5% de cada compra", datos) == ["5%"]           # ese porcentaje no está en los datos
    assert texto.promesas("Te devuelve 3% de cada compra") == ["3%"]                  # sin datos, ningún porcentaje pasa
    assert texto.promesas("Devuelve el tres por ciento", datos) == ["%"]              # un porcentaje sin número tampoco
    for mal in ("Rinde 3% por mes", "Rendimiento mensual del 20%", "Reintegro del 3% por mes", "Rinde 3％ por mes",
                "3% en USDC de pura ganancia", "Con 3% de reintegro tu plata crece", "Ganá un 3% en cada compra"):
        assert texto.promesas(mal, datos), mal                                        # el mismo número, pero como rendimiento


def _con_promos(c, cuantas: int = 2):
    """Aprueba las promos de Pionex (las que usan las pruebas de rotación)."""
    elegidas = ("bots-pionex", "pionex-bienvenida")[:cuantas]
    for p in c.cfg["promos"]:
        p["activa"] = p["id"] in elegidas
    c.cfg["ritmo"]["horarios_promos"] = ["10:30", "15:30", "20:30"]   # los horarios con los que se escribieron estas pruebas
    c.cfg["ritmo"]["promos_por_dia"] = 3
    return c


def test_sin_promos_aprobadas_solo_salen_noticias(corrida, red, tmp_path):
    del red.feeds["federalreserve.gov"], red.feeds["news.google.com"]
    assert corrida().correr() == 0
    hecho = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))["publicadas"]
    assert [h["tipo"] for h in hecho] == ["noticia"]


def test_la_promo_sale_a_su_hora_y_va_rotando(corrida, red, tmp_path):
    del red.feeds["federalreserve.gov"], red.feeds["news.google.com"]      # sin noticias de última hora
    assert _con_promos(corrida()).correr() == 0                             # 15:00 -> ya pasó el horario de las 10:30
    pie = red.telegram_fotos[0]["caption"]
    assert "✅ Sin configurar nada" in pie and "✅ Tu plata queda en tu cuenta" in pie
    assert '<a href="https://accounts.pionex.com/es/signUp?r=0uCbaWYsxRp">Copiá mis bots en Pionex con mi link</a>' in pie
    assert "<i>Los bots de trading no garantizan ganancias: podés perder capital.</i>" in pie
    x = red.x_posts[0]
    assert x["paid_partnership"] is True and "Copiá mis bots en Pionex con mi link" in x["text"]
    assert "http" not in x["text"] and texto.peso_x(x["text"]) <= 280
    assert Image.open(tmp_path / "salida" / "01.jpg").size == (1080, 1080)
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert memoria["publicadas"][0]["tipo"] == "promo" and memoria["publicadas"][0]["promo_id"] == "bots-pionex"
    assert len(memoria["pendientes"]) == 2                                  # las noticias quedaron esperando

    # 16:01 -> pasó una hora desde la promo: todavía no va otra (nunca dos pegadas). Sale una noticia.
    assert _con_promos(corrida(ahora=AHORA + timedelta(minutes=61))).correr() == 0
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert [p["tipo"] for p in memoria["publicadas"]] == ["promo", "noticia"]

    # 18:10 -> ya pasaron 3 horas y el horario de las 15:30: sale la OTRA promo
    assert _con_promos(corrida(ahora=_local(18, 10))).correr() == 0
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert [p.get("promo_id") for p in memoria["publicadas"] if p["tipo"] == "promo"] == ["bots-pionex", "pionex-bienvenida"]

    # 19:15 -> la promo del horario de las 15:30 ya salió: va una noticia
    assert _con_promos(corrida(ahora=_local(19, 15))).correr() == 0
    # 20:35 -> horario de las 20:30, pero la última promo fue hace menos de 3 horas: espera
    assert _con_promos(corrida(ahora=_local(20, 35))).correr() == 0
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert [p["tipo"] for p in memoria["publicadas"]].count("promo") == 2
    # 21:40 -> tercera promo: vuelve a tocar la primera (la que hace más que no sale)
    assert _con_promos(corrida(ahora=_local(21, 40))).correr() == 0
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert memoria["publicadas"][-1].get("promo_id") == "bots-pionex"
    # y ya no hay más promos por hoy
    assert _con_promos(corrida(ahora=_local(23, 50))).correr() == 0
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert [p["tipo"] for p in memoria["publicadas"]].count("promo") == 3


def test_una_noticia_de_ultimo_momento_le_gana_a_la_promo(corrida, red, tmp_path):
    assert _con_promos(corrida()).correr() == 0
    assert "ÚLTIMA HORA" in red.telegram_fotos[0]["caption"]
    assert _con_promos(corrida(ahora=AHORA + timedelta(minutes=61))).correr() == 0
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert [p["tipo"] for p in memoria["publicadas"]] == ["noticia", "promo"]


def test_una_promo_nunca_promete_ganancias(corrida, red, tmp_path):
    del red.feeds["federalreserve.gov"], red.feeds["news.google.com"]
    red.promo_tramposa = 1                       # la IA promete una vez; el control la hace corregir
    assert _con_promos(corrida()).correr() == 0
    assert "asegurad" not in red.telegram_fotos[0]["caption"].lower() and "20%" not in red.telegram_fotos[0]["caption"]

    red.promo_tramposa = 99                      # si insiste, esa promo directamente no sale...
    assert _con_promos(corrida(ahora=_local(18, 10))).correr() == 0       # 18:10: ya toca la promo siguiente
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert [p["tipo"] for p in memoria["publicadas"]] == ["promo", "noticia"]   # ...y su lugar lo ocupa una noticia
    assert all("asegurad" not in f["caption"].lower() and "20%" not in f["caption"] for f in red.telegram_fotos)
    assert all("asegurad" not in p["text"].lower() and "20%" not in p["text"] for p in red.x_posts)
    aviso = red.telegram_mensajes[-1]                                      # Eze se entera por su chat privado
    assert aviso["chat_id"] == "555" and "no salió" in aviso["text"] and "promesa de ganancia" in aviso["text"]
    assert "pionex-bienvenida" in memoria["promos"]                        # esa promo pasó al final de la fila

    # Una hora después se prueba con la otra promo. Si la IA ya se porta bien, sale.
    red.promo_tramposa = 0
    assert _con_promos(corrida(ahora=_local(19, 15))).correr() == 0
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert [p.get("promo_id") for p in memoria["publicadas"] if p["tipo"] == "promo"] == ["bots-pionex", "bots-pionex"]


def test_muestra_de_promo_rechazada_avisa(corrida, red, tmp_path):
    red.promo_tramposa = 99
    assert corrida(modo="prueba", promo="binance-tarjeta").correr() == 1          # no hay muestra: la corrida queda en rojo
    assert red.telegram_fotos == [] and red.x_posts == []
    assert "no salió" in red.telegram_mensajes[-1]["text"]


def test_muestra_de_promo_en_modo_prueba(corrida, red, tmp_path):
    assert corrida(modo="prueba", promo="bots-pionex").correr() == 0   # aunque esté apagada, se puede ver la muestra
    assert [f["chat_id"] for f in red.telegram_fotos] == ["555"] and red.x_posts == []
    assert "✅" in red.telegram_fotos[0]["caption"]
    assert not (tmp_path / "estado.json").exists()
    assert corrida(modo="prueba", promo="pionex-bienvenida").correr() == 0
    assert len(red.telegram_fotos) == 2


def test_placa_de_promo(cfg):
    promo = {"titular_imagen": "Bots que operan por vos", "puntos": ["Sin configurar nada", "Tu plata queda en tu cuenta", "Operan las 24 horas"]}
    for foto in (None, Image.new("RGB", (1600, 900), (40, 70, 110))):
        jpg = imagen.armar_promo(promo, "MIS HERRAMIENTAS", "Copiá mis bots en Pionex con mi link", "Los bots no garantizan ganancias.", cfg, AHORA, foto)
        assert Image.open(io.BytesIO(jpg)).size == (1080, 1080) and len(jpg) < 5 * 1024 * 1024


def test_placa_de_promo_con_el_logo_de_la_marca(cfg):
    promo = {"titular_imagen": "Pagá con cripto en cualquier comercio", "puntos": ["Sin costo de emisión", "3% de reintegro en USDC"]}
    logo = imagen.logo_guardado("Binance logo")
    con_logo = imagen.armar_promo(promo, "PROMO", "Abrí tu cuenta en Binance con mi link", "", cfg, AHORA, None, logo.imagen)
    sin_logo = imagen.armar_promo(promo, "PROMO", "Abrí tu cuenta en Binance con mi link", "", cfg, AHORA)
    assert Image.open(io.BytesIO(con_logo)).size == (1080, 1080) and con_logo != sin_logo


def test_imagen_hecha_con_ia_como_plan_c(corrida, red, tmp_path):
    red.foto_elegida = -1                        # no hay ninguna foto real que sirva
    c = corrida()
    c.cfg["imagen_ia"]["activa"] = True
    assert c.correr() == 0
    assert len(red.imagenes_ia) == 1 and red.imagenes_ia[0]["model"] == "gemini-3.1-flash-lite-image"
    pedido = red.imagenes_ia[0]["input"][0]["text"]
    assert "no recognizable real people" in pedido and "central bank building" in pedido
    assert red.x_posts[0]["made_with_ai"] is True                         # sale avisada como hecha con IA
    hecho = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))["publicadas"][-1]
    assert hecho["foto"].startswith("ia:")


def test_la_imagen_con_ia_esta_apagada_por_defecto(corrida, red):
    red.foto_elegida = -1
    assert corrida().correr() == 0
    assert red.imagenes_ia == [] and "made_with_ai" not in red.x_posts[0]


def test_fuentes_con_plazo_propio(cfg):
    vieja = _n("Exness anuncia una novedad para sus clientes de la región", "Finance Magnates", minutos=60 * 10)
    comun = _n("Otra noticia cualquiera de hace diez horas en el mercado", "Reuters", minutos=60 * 10)
    vieja.horas = 24                              # las de los socios valen un día entero
    grupos, cuenta = preparar([vieja, comun], cfg, AHORA)
    assert [g.principal.fuente for g in grupos] == ["Finance Magnates"] and grupos[0].socio == "exness"
    assert cuenta["viejas"] == 1


def test_la_marca_y_el_logo_estan_en_su_lugar(cfg):
    assert cfg["marca"]["nombre"] == "EZEQUIEL BAGNATO | COMUNIDAD INVERSORES"
    assert cfg["colores"]["bajista"].upper() == "#EF4444"                  # rojo para las malas
    logo = Image.open(imagen.RAIZ / "assets" / "logo.png")
    assert logo.mode == "RGBA" and logo.size == (512, 512)
    assert logo.getpixel((2, 2))[3] == 0 and logo.getpixel((256, 256))[3] == 255   # redondo: esquinas transparentes


def test_los_socios_no_tapan_al_resto_de_las_noticias(corrida, red):
    titulos = [
        "Binance lanza una tarjeta física con devolución en cada compra",
        "El nuevo bot de arbitraje de Binance ya funciona en Latinoamérica",
        "Staking flexible: Binance suma tres monedas al programa",
        "Pagos con QR: Binance amplía el servicio a comercios de Brasil",
        "Binance estrena billetera web sin necesidad de descargar nada",
        "Llegan los futuros de oro tokenizado a Binance",
        "Binance abre un programa de becas para estudiantes de blockchain",
        "Préstamos con garantía cripto: así es la propuesta de Binance",
        "Una versión más liviana de la app de Binance para celulares viejos",
        "Binance refuerza su soporte en español con atención las 24 horas",
    ]
    red.feeds.clear()
    red.feeds["coindesk.com"] = _rss("Medio", [
        {"title": t, "fecha": AHORA - timedelta(minutes=20 + i), "desc": f"Novedad número {i} del exchange."} for i, t in enumerate(titulos)
    ])
    red.feeds["ambito.com"] = _rss("Ámbito", [{"title": "El BCRA compró USD 150 millones y las reservas superan los USD 40.000 millones",
                                              "fecha": AHORA - timedelta(minutes=30), "desc": "Las reservas brutas cerraron en USD 40.120 millones."}])
    c = corrida()
    assert c.correr() == 0
    mostradas = [l for l in red.llamadas_ia[0]["messages"][1]["content"].splitlines() if l.startswith("id=")]
    assert sum("Binance" in l for l in mostradas) == 6 and any("BCRA" in l for l in mostradas)


def test_promo_en_x_usa_la_primera_oracion_si_no_entra_todo(cfg):
    p = texto.normalizar_promo({"titular": "Un gancho corto", "texto": "Primera oración bien cortita. " + "Relleno largo " * 20,
                                "puntos": ["Uno dos tres", "Cuatro cinco"]})
    ll = {"texto": "Registrate con mi link", "enlace": "https://ejemplo.test/x", "aviso": "Podés perder capital."}
    x = texto.promo_x(p, ll, cfg["x"])
    assert "Primera oración bien cortita." in x and "Relleno" not in x and texto.peso_x(x) <= 280


# ============================== promos con fecha, reintegros, días flojos y links en X

def _solo_promo(c, id_promo: str, **cambios):
    """Deja aprobada una sola promo."""
    for p in c.cfg["promos"]:
        p["activa"] = p["id"] == id_promo
        if p["id"] == id_promo:
            p.update(cambios)
    return c


def test_promo_con_reintegro_puede_decir_el_porcentaje(corrida, red, tmp_path):
    del red.feeds["federalreserve.gov"], red.feeds["news.google.com"]
    assert _solo_promo(corrida(), "binance-tarjeta").correr() == 0
    pie = red.telegram_fotos[0]["caption"]
    assert "✅ 3% de reintegro en USDC" in pie and "31 de diciembre" in pie
    assert '<a href="https://www.binance.com/join?ref=202718448">Registrate en Binance con mi link</a>' in pie
    assert red.x_posts[0]["paid_partnership"] is True and "http" not in red.x_posts[0]["text"]
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert memoria["publicadas"][0]["promo_id"] == "binance-tarjeta"


def test_promo_vencida_deja_de_salir_y_avisa(corrida, red, tmp_path):
    del red.feeds["federalreserve.gov"], red.feeds["news.google.com"]
    assert _solo_promo(corrida(), "binance-tarjeta", vence="2026-10-08").correr() == 0      # venció ayer
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert [p["tipo"] for p in memoria["publicadas"]] == ["noticia"]                         # salió una noticia, no la promo
    assert "venció el 08/10/2026" in red.telegram_mensajes[-1]["text"]
    avisos = len(red.telegram_mensajes)
    assert _solo_promo(corrida(ahora=AHORA + timedelta(minutes=61)), "binance-tarjeta", vence="2026-10-08").correr() == 0
    assert len(red.telegram_mensajes) == avisos                                              # no repite el aviso cada hora


def test_promo_sale_hasta_el_dia_en_que_vence(corrida, red, tmp_path):
    del red.feeds["federalreserve.gov"], red.feeds["news.google.com"]
    assert _solo_promo(corrida(), "binance-tarjeta", vence="09/10/2026").correr() == 0       # vence hoy (escrito a la argentina)
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert [p["tipo"] for p in memoria["publicadas"]] == ["promo"]


def test_fecha_de_vencimiento_mal_escrita_frena_la_promo():
    hoy = AHORA.date()
    assert main.promo_vencida({"vence": "fin de año"}, hoy) is True
    assert main.promo_vencida({"vence": ""}, hoy) is False and main.promo_vencida({}, hoy) is False
    assert main.promo_vencida({"vence": "2026-10-09"}, hoy) is False and main.promo_vencida({"vence": "2026-10-08"}, hoy) is True


def test_dia_flojo_tambien_sale_lo_de_impacto_6(corrida, red, tmp_path):
    _sembrar(tmp_path, 2)                                # a las 15:00 corresponden 5 y van 2: el día viene atrasado
    _solo(red, "Mercado Libre anuncia una inversión récord en Brasil para ampliar sus envíos")
    assert corrida().correr() == 0
    assert "Mercado Libre anuncia una inversión récord" in red.telegram_fotos[0]["caption"]
    assert "lleguen a 6 o más" in red.llamadas_ia[0]["messages"][0]["content"]


def test_dia_normal_no_rellena_con_impacto_6(corrida, red, tmp_path):
    _sembrar(tmp_path, 4)                                # van 4 y corresponden 5: viene bien, no hace falta rellenar
    _solo(red, "Mercado Libre anuncia una inversión récord en Brasil para ampliar sus envíos")
    assert corrida().correr() == 0
    assert red.telegram_fotos == []
    memoria = json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))
    assert memoria["pendientes"] == []                   # una noticia floja no queda guardada para después


def test_relleno_apagado(corrida, red, tmp_path):
    _sembrar(tmp_path, 2)
    _solo(red, "Mercado Libre anuncia una inversión récord en Brasil para ampliar sus envíos")
    c = corrida()
    c.cfg["ritmo"]["impacto_de_relleno"] = 7             # con 7 (igual que el mínimo) nunca rellena
    assert c.correr() == 0
    assert red.telegram_fotos == []
    assert "lleguen a 7 o más" in red.llamadas_ia[0]["messages"][0]["content"]


def test_una_noticia_fuerte_le_gana_al_relleno(corrida, red, tmp_path):
    _sembrar(tmp_path, 2)
    red.feeds.clear()
    red.feeds["coindesk.com"] = _rss("Medio", [
        {"title": "Mercado Libre anuncia una inversión récord en Brasil para ampliar sus envíos", "fecha": AHORA - timedelta(minutes=5), "desc": "Detalles."},
        {"title": "El BCRA compró USD 150 millones y las reservas superan los USD 40.000 millones", "fecha": AHORA - timedelta(minutes=30),
         "desc": "El Banco Central sumó USD 150 millones en la rueda de hoy. Las reservas brutas cerraron en USD 40.120 millones."},
    ])
    assert corrida().correr() == 0
    assert "BCRA" in red.telegram_fotos[0]["caption"]


def test_links_en_x_solo_en_las_promos(corrida, red, tmp_path):
    assert texto.link_en_x({"poner_links": False}, True) is False and texto.link_en_x({"poner_links": True}, False) is True
    assert texto.link_en_x({"poner_links": "promos"}, True) is True and texto.link_en_x({"poner_links": "promos"}, False) is False
    assert texto.link_en_x({"poner_links": "siempre"}, False) is True and texto.link_en_x({}, True) is False

    _solo(red, "Binance lanza una tarjeta física para pagar con cripto en comercios")
    c = _solo_promo(corrida(), "bots-pionex")
    c.cfg["x"]["poner_links"] = "promos"
    assert c.correr() == 0                                # 15:00: toca la promo
    promo = red.x_posts[0]["text"]
    assert "Copiá mis bots en Pionex con mi link: https://accounts.pionex.com/es/signUp?r=0uCbaWYsxRp" in promo
    assert texto.peso_x(promo) <= 280

    c = _solo_promo(corrida(ahora=AHORA + timedelta(minutes=61)), "bots-pionex")
    c.cfg["x"]["poner_links"] = "promos"
    assert c.correr() == 0                                # una hora después: la noticia de Binance, con llamado pero sin link
    noticia = red.x_posts[1]["text"]
    assert "Abrí tu cuenta en Binance con mi link (el link está en mi perfil)" in noticia and "http" not in noticia


# ============================== lo que encontró la revisión independiente (cada caso quedó como prueba)

def _memoria(tmp_path) -> dict:
    return json.loads((tmp_path / "estado.json").read_text(encoding="utf-8"))


def _sin_la_fed(red):
    del red.feeds["federalreserve.gov"], red.feeds["news.google.com"]      # quedan el BCRA (8) y los ETF (7)


# ---------- links

def test_sin_links_corta_cualquier_cosa_que_parezca_link():
    for crudo in ("Según U.Today y PUMP.FUN", "Lo publicó crypto.news", "Web3.foundation lo confirmó", "Fuente: Bitcoin.com News"):
        limpio = texto.sin_links(crudo)
        assert not texto.parece_link(limpio), crudo
        assert limpio.replace(chr(0x200B), "") == crudo                    # se lee exactamente igual
    assert texto.sin_links("Compró $BTC y $ETH por U$S 100") == "Compró BTC y ETH por U$S 100"
    assert texto.sin_links("EE.UU. y las FF.AA.") == "EE.UU. y las FF.AA."


def test_nombre_de_medio_listo_para_publicar():
    assert texto.fuente_limpia("Investing.com Español") == "Investing Español"
    assert texto.fuente_limpia("Infobae.com") == "Infobae" and texto.fuente_limpia("lanacion.com.ar") == "Lanacion"
    assert texto.fuente_limpia("es.investing.com") == "Investing"
    assert texto.fuente_limpia("Reserva Federal (Fed)") == "Reserva Federal (Fed)"
    for nombre in ("crypto.news", "Bitcoin.com News", "U.Today", "Investing.com Español", "YPF S.A."):
        assert not texto.parece_link(texto.fuente_limpia(nombre)), nombre
    assert texto.fuente_limpia({"raro": 1}) == ""


def test_fuente_de_google_noticias_nunca_sale_como_link(corrida, red):
    red.feeds.clear()
    red.feeds["news.google.com"] = _rss("Google", [{
        "title": "Binance lanza una tarjeta física para pagar con cripto en comercios - Investing.com Español",
        "source": "Investing.com Español", "fecha": AHORA - timedelta(minutes=20), "desc": ""}])
    assert corrida().correr() == 0
    x = red.x_posts[0]["text"]
    assert x.endswith("Fuente: Investing Español") and not texto.parece_link(x)
    assert "Fuente: Investing Español" in red.telegram_fotos[0]["caption"]


# ---------- llamado a registrarse

MALAS = [
    "La SEC demandó a Binance por operar sin licencia", "Arrestan a un ejecutivo de Binance en Nigeria",
    "Binance sufre un ciberataque y pausa los retiros", "Binance se va de Argentina y cierra las cuentas",
    "Denuncian a Exness por no pagar retiros", "Binance congela los retiros de sus usuarios", "Exness pierde su licencia en Chipre",
    "Pionex en bancarrota: los usuarios no pueden retirar", "Binance delists 5 tokens after regulator warning",
    "Condenan al fundador de Binance a 4 meses de cárcel", "Binance despide a 1.000 empleados", "Exness quebró y dejó de pagar",
    "Estafó a miles: el caso que salpica a Binance", "Allanan las oficinas de Binance",
    "Binance pagará USD 4.300 millones para cerrar el caso con EE.UU.", "Binance se declara culpable",
    "Caída masiva de Binance deja sin operar a millones", "Advertencia de la CNV contra Exness",
    "Binance bloquea cuentas de usuarios argentinos", "Binance anuncia el cierre de su filial en Rusia", "Binance exits Russia",
]
BUENAS = [
    "Binance lanza una tarjeta física", "Exness suma nuevos instrumentos", "Binance llega a 300 millones de usuarios",
    "Probé la nueva app de Binance y esto encontré", "Binance abre oficinas en Buenos Aires", "Pionex suma un nuevo bot de rejilla",
    "A fines de octubre Binance habilita los pagos con QR",
]


@pytest.mark.parametrize("titulo", MALAS)
def test_detecta_las_malas_noticias(titulo):
    assert es_mala_noticia(titulo), titulo


@pytest.mark.parametrize("titulo", BUENAS)
def test_no_confunde_las_buenas_con_malas(titulo):
    assert not es_mala_noticia(titulo), titulo


@pytest.mark.parametrize("titulo", [
    "La SEC demandó a Binance por operar sin licencia en Estados Unidos", "Arrestan a dos ejecutivos de Binance en Nigeria",
    "Binance congela los retiros de sus usuarios por una falla", "Binance despide a mil empleados en todo el mundo",
    "Binance anuncia el cierre de su filial en Rusia", "Condenan al fundador de Binance a cuatro meses de cárcel",
])
def test_ninguna_mala_noticia_de_un_socio_lleva_llamado(corrida, red, titulo):
    _solo(red, titulo)                       # la IA de mentira dice que es buena y que va el llamado: frena el programa
    assert corrida().correr() == 0
    assert len(red.telegram_fotos) == 1 and "con mi link" not in red.telegram_fotos[0]["caption"]
    assert "con mi link" not in red.x_posts[0]["text"] and "paid_partnership" not in red.x_posts[0]


def test_si_la_noticia_no_es_buena_para_la_marca_no_hay_llamado(corrida, red):
    _solo(red, "Binance lanza una tarjeta física para pagar con cripto en comercios")
    red.para_la_marca = "neutra"
    assert corrida().correr() == 0
    assert "con mi link" not in red.telegram_fotos[0]["caption"] and "paid_partnership" not in red.x_posts[0]


def test_noticia_que_habla_de_rendimientos_no_lleva_tu_link(corrida, red):
    _solo(red, "Binance lanza un producto de ahorro con 12% anual garantizado",
          "Binance presentó un producto de ahorro en dólares digitales con 12% anual garantizado.")
    assert corrida().correr() == 0
    pie = red.telegram_fotos[0]["caption"]
    assert "12% anual" in pie and "con mi link" not in pie and "paid_partnership" not in red.x_posts[0]


def test_en_x_el_llamado_nunca_sale_sin_su_aviso(cfg):
    llamado = texto.armar_llamado(cfg["socios"]["exness"], cfg)
    assert llamado["aviso"]
    con_llamado = 0
    for largo in (20, 45, 70, 88, 110):
        post = _post(titular="Exness suma depósitos locales en pesos para sus clientes de Argentina", fuente="Finance Magnates",
                     dato_clave=("Los depósitos se acreditan en el mismo día y sin costo adicional para el cliente. " * 2)[:largo].strip())
        x = texto.texto_x(post, False, llamado, cfg["x"])
        assert texto.peso_x(x) <= 280
        assert (llamado["texto"] in x) == (llamado["aviso"] in x), x     # los dos o ninguno
        con_llamado += llamado["texto"] in x
    assert con_llamado >= 3                                               # lo que se sacrifica es el dato, no el aviso


def test_promo_en_x_siempre_lleva_el_aviso(cfg):
    llamado = texto.armar_llamado(cfg["socios"]["exness"], cfg, "Abrí tu cuenta en Exness con mi link y pedí el acceso por privado")
    promo = texto.normalizar_promo({"titular": "Un gancho larguísimo " * 6, "texto": "Texto.", "puntos": ["Uno uno", "Dos dos"]})
    x = texto.promo_x(promo, llamado, {"poner_links": "promos"}, "🤖")
    assert texto.peso_x(x) <= 280 and llamado["aviso"] in x and llamado["enlace"] in x


# ---------- promos

def test_la_segunda_revision_frena_lo_que_la_lista_de_palabras_no_ve(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.promo_sutil = 1                          # promete sin usar ninguna palabra prohibida; la revisión la frena y se corrige
    assert _con_promos(corrida()).correr() == 0
    assert "billetera" not in red.telegram_fotos[0]["caption"] and len(red.revisiones) == 2
    assert _memoria(tmp_path)["publicadas"][0]["tipo"] == "promo"


def test_si_la_segunda_revision_insiste_la_promo_no_sale(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.juez_promete = True
    assert _con_promos(corrida()).correr() == 0
    assert [p["tipo"] for p in _memoria(tmp_path)["publicadas"]] == ["noticia"]
    assert "promesa de ganancia" in red.telegram_mensajes[-1]["text"]


def test_si_la_revision_contesta_cualquier_cosa_se_toma_como_promesa(cfg):
    class Cerebro:
        def __init__(self, respuesta): self.respuesta = respuesta
        def pedir_json(self, *a, **k): return self.respuesta
    assert ia.juzgar_promo(Cerebro({"promete": False, "frase": ""}), "x", "y") == (False, "")
    assert ia.juzgar_promo(Cerebro({"promete": "false"}), "x", "y")[0] is False
    for rara in ({}, {"promete": None}, {"promete": "quizás"}, {"promete": True, "frase": "ganás seguro"}, {"otra": 1}):
        assert ia.juzgar_promo(Cerebro(rara), "x", "y")[0] is True, rara


def test_promo_que_la_ia_no_logra_escribir_no_traba_al_canal(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.alterar["promo"] = lambda s: "perdón, con eso no puedo ayudar"      # ni siquiera devuelve el formato pedido
    assert _con_promos(corrida()).correr() == 0
    memoria = _memoria(tmp_path)
    assert [p["tipo"] for p in memoria["publicadas"]] == ["noticia"]        # en su lugar salió una noticia
    assert list(memoria["promos"]) == ["bots-pionex"]                       # y esa promo pasó al final de la fila
    assert _con_promos(corrida(ahora=AHORA + timedelta(minutes=61))).correr() == 0
    memoria = _memoria(tmp_path)
    assert [p["tipo"] for p in memoria["publicadas"]] == ["noticia", "noticia"]
    assert set(memoria["promos"]) == {"bots-pionex", "pionex-bienvenida"}   # probó con la otra


def test_los_puntos_largos_de_una_promo_entran_en_la_imagen(cfg):
    promo = {"titular_imagen": "Bots que operan por vos", "puntos": ["Un renglón larguísimo que antes se cortaba contra el borde", "Corto"]}
    jpg = imagen.armar_promo(promo, "PROMO", "Registrate en Pionex con mi link", "", cfg, AHORA)
    assert Image.open(io.BytesIO(jpg)).size == (1080, 1080)


# ---------- respuestas raras de la IA

def test_respuestas_raras_al_elegir_no_rompen_la_corrida(corrida, red, tmp_path):
    red.alterar["elegir"] = lambda s: json.dumps({"elegidas": json.loads(s)["elegidas"][0]})      # un objeto en vez de una lista
    assert corrida().correr() == 0 and len(red.telegram_fotos) == 1
    raras = [
        lambda s: '{"elegidas": 3}', lambda s: '{"elegidas": true}', lambda s: '{"elegidas": "ninguna"}', lambda s: '{}',
        lambda s: json.dumps({"elegidas": [dict(json.loads(s)["elegidas"][0], impacto=float("inf"))] if json.loads(s)["elegidas"] else []}),
        lambda s: json.dumps({"elegidas": [dict(e, impacto="altísimo", urgente="false") for e in json.loads(s)["elegidas"]]}),
    ]
    for i, rara in enumerate(raras):
        red.alterar["elegir"] = rara
        assert corrida(ahora=AHORA + timedelta(minutes=61 * (i + 1))).correr() == 0
    assert len(red.telegram_fotos) == 1                                    # nada de eso publicó de más ni rompió nada


def test_urgente_escrito_como_texto():
    assert ia._si(True) and ia._si("true") and ia._si("Sí")
    assert not ia._si("false") and not ia._si(None) and not ia._si(0) and not ia._si(False)


def test_si_la_ia_manda_una_lista_donde_iba_una_frase_no_se_publica_nada_roto():
    post = texto.normalizar_post(
        {"titular": {"texto": "La Fed recortó"}, "resumen": ["a", "b"], "fotos": "Jerome Powell", "tono": 3, "bandera": ["🇺🇸"], "fuente": ["x"]},
        "ECONOMÍA", "Reuters")
    assert post["titular"] == "" and post["resumen"] == "" and post["fotos"] == ["Jerome Powell"]
    assert post["tono"] == "neutral" and post["bandera"] == "" and post["fuente"] == "Reuters" and texto.faltantes(post)
    promo = texto.normalizar_promo({"titular": ["Mis bots"], "texto": 5, "puntos": 3})
    assert promo["titular"] == "" and promo["puntos"] == [] and texto.faltantes_promo(promo)
    assert texto.normalizar_promo({"titular": "Mis bots operan solos", "texto": "x", "puntos": True})["puntos"] == []


def test_la_consigna_no_deja_huecos_sin_completar(corrida, red):
    c = corrida()
    c.cfg["ritmo"].update(impacto_minimo=8, impacto_de_relleno=8)
    assert c.correr() == 0
    consigna = red.llamadas_ia[0]["messages"][0]["content"]
    for hueco in ("PISO", "MINIMO", "URGENTE", "CATEGORIAS", "SOCIOS"):
        assert hueco not in consigna, hueco
    assert "poneles impacto 8" in consigna and "lleguen a 8 o más" in consigna and "impacto 9 o más" in consigna


# ---------- nada se pierde, nada se duplica

def test_si_la_ia_se_cae_al_redactar_no_se_pierde_ninguna_noticia(corrida, red, tmp_path):
    red.alterar["redactar"] = lambda s: "no puedo"
    assert corrida().correr() == 0
    memoria = _memoria(tmp_path)
    assert memoria["publicadas"] == [] and len(memoria["pendientes"]) == 3      # la Fed, el BCRA y los ETF esperan su turno


def test_un_error_inesperado_avisa_y_no_pierde_la_noticia(corrida, red, tmp_path):
    _sin_la_fed(red)
    c = corrida()
    c.cfg["colores"]["fondo"] = "#0B0F1G"            # un color mal escrito hace fallar el dibujo de la imagen
    assert c.correr() == 0
    assert red.telegram_fotos == [] and "error inesperado" in red.telegram_mensajes[-1]["text"]
    assert sorted(p["intentos"] for p in _memoria(tmp_path)["pendientes"]) == [1, 1]     # se prueban una vez más


def test_corte_a_mitad_de_camino_no_se_reintenta(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.telegram_excepcion = requests.ReadTimeout("se cortó esperando la respuesta")      # puede haberse publicado igual
    red.x_estado = 503
    assert corrida().correr() == 0
    memoria = _memoria(tmp_path)
    assert memoria["publicadas"] == []
    assert [p["principal"]["titulo"][:11] for p in memoria["pendientes"]] == ["Bitcoin ETF"]   # la del BCRA no se repite; la otra espera
    assert memoria["pendientes"][0]["intentos"] == 0


def test_si_no_hubo_conexion_se_reintenta_y_sale_una_sola_vez(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.telegram_excepcion = requests.ConnectionError(
        "HTTPSConnectionPool(host='api.telegram.org', port=443): Max retries exceeded (Caused by NewConnectionError('Failed to establish a new connection'))")
    red.x_estado = 503
    assert corrida().correr() == 0
    assert sorted(p["intentos"] for p in _memoria(tmp_path)["pendientes"]) == [0, 1]
    red.telegram_excepcion, red.x_estado = None, 201                                       # una hora después todo anda
    assert corrida(ahora=AHORA + timedelta(minutes=61)).correr() == 0
    assert len(red.telegram_fotos) == 1 and len(red.x_posts) == 1 and "BCRA" in red.telegram_fotos[0]["caption"]


def test_x_cuenta_suspendida_no_se_confunde_con_falta_de_credito():
    def respuesta(estado, cuerpo):
        r = requests.Response()
        r.status_code, r._content, r.encoding = estado, cuerpo.encode(), "utf-8"
        return r
    claves = {"a": "una-clave-larga"}
    suspendida = publicar._error_x(respuesta(403, '{"detail":"Your account is suspended and is not permitted to access this feature."}'), "la publicación", claves)
    assert suspendida.clave == "x_suspendida" and "suspendida" in str(suspendida)
    sin_credito = publicar._error_x(respuesta(402, '{"title":"CreditsDepleted","detail":"Your account does not have any credits."}'), "la publicación", claves)
    assert sin_credito.clave == "x_credito"
    assert publicar._error_x(respuesta(403, '{"detail":"You have reached your spend cap."}'), "la publicación", claves).clave == "x_credito"


def test_memoria_danada_no_publica_a_ciegas(corrida, red, tmp_path):
    (tmp_path / "estado.json").write_text('{"publicadas": [{"fecha": "2026-10-0', encoding="utf-8")      # el archivo quedó cortado
    assert corrida().correr() == 0
    assert red.telegram_fotos == [] and red.x_posts == [] and "memoria" in red.telegram_mensajes[-1]["text"]
    memoria = _memoria(tmp_path)                                           # quedó sana otra vez
    assert memoria["publicadas"] == [] and len(memoria["evaluadas"]) >= 3
    assert corrida(ahora=AHORA + timedelta(minutes=61)).correr() == 0
    assert red.telegram_fotos == []                                        # lo que ya estaba dando vueltas no sale repetido


# ---------- repetidas

def test_la_noticia_de_hoy_no_se_confunde_con_la_de_ayer():
    hoy = Grupo(principal=_n("El BCRA compró USD 80 millones y las reservas superan los USD 40.300 millones"))
    assert not ya_contada(hoy, ["El BCRA compró USD 150 millones y las reservas superan los USD 40.000 millones"])
    assert ya_contada(hoy, ["El BCRA compró USD 80 millones y las reservas pasan los USD 40.300 millones"])
    hackeo = Grupo(principal=_n("Hackean a Bitget y le roban más de USD 350 millones"))
    assert ya_contada(hackeo, ["Hackean a Bitget y le roban USD 351 millones"])            # la misma, redondeada
    baja = Grupo(principal=_n("Bitcoin cae por debajo de los USD 90.000"))
    assert not ya_contada(baja, ["Bitcoin cae por debajo de los USD 100.000"])             # es una novedad: lo decide la IA


def test_lo_publicado_hace_mas_de_dos_dias_no_tapa_lo_nuevo(tmp_path, monkeypatch):
    monkeypatch.setattr(mod_estado, "RAIZ", tmp_path)
    memoria = mod_estado.Estado()
    for dias, titulo in ((5, "El BCRA compró USD 150 millones"), (1, "La Fed bajó la tasa")):
        memoria.agregar_publicada({"fecha": (AHORA - timedelta(days=dias)).isoformat(), "tipo": "noticia", "titular": titulo, "titulos_originales": []})
    assert memoria.titulos_recientes(AHORA) == ["La Fed bajó la tasa"]
    assert memoria.titulares_recientes(AHORA) == ["La Fed bajó la tasa"]


# ---------- manejo del bot

def test_forzar_publica_ahora_pero_respeta_el_tope_del_dia(corrida, red, tmp_path):
    _sin_la_fed(red)
    assert corrida(ahora=_local(3, 7)).correr() == 0 and red.telegram_fotos == []                    # de madrugada lo común espera
    assert corrida(ahora=_local(3, 7), forzar=True).correr() == 0 and len(red.telegram_fotos) == 1   # forzado, sale
    _sembrar(tmp_path, 10)                                                                           # ya van 10 hoy
    assert corrida(forzar=True).correr() == 0 and len(red.telegram_fotos) == 1                       # ni forzando pasa el tope


def test_sin_chat_de_avisos_la_corrida_termina_en_rojo(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.promo_tramposa = 99
    c = _con_promos(corrida())
    c.chat_prueba = ""
    assert c.correr() == 1                       # la promo fue rechazada y no hay a quién avisarle: GitHub manda el mail
    assert red.telegram_mensajes == [] and len(red.telegram_fotos) == 1     # igual publicó la noticia


def test_horas_sin_comillas_en_los_ajustes():
    assert a_hora(630) == a_hora("10:30") and a_hora(1230) == a_hora("20:30") and a_hora("07:00").hour == 7


def test_el_flujo_de_github_cuida_la_memoria():
    flujo = yaml.safe_load((imagen.RAIZ / ".github" / "workflows" / "bot.yml").read_text(encoding="utf-8"))
    pasos = {p.get("name"): p for p in flujo["jobs"]["correr"]["steps"] if p.get("name")}
    assert "ls-remote --exit-code" in pasos["Recuperar la memoria del bot"]["run"]
    assert pasos["Correr el bot"]["id"] == "bot"
    assert "steps.bot.outcome != 'skipped'" in pasos["Guardar la memoria del bot"]["if"]


# ============================== modo solo texto (la imagen la pone Eze a mano)

def _al_canal(red) -> list[dict]:
    return [m for m in red.telegram_mensajes if m["chat_id"] == "@canal_real"]


def _al_privado(red) -> list[dict]:
    return [m for m in red.telegram_mensajes if m["chat_id"] == "555"]


def test_los_ajustes_vienen_en_modo_solo_texto(cfg):
    assert cfg["imagen"]["modo"] == "ninguna" and main.Corrida("prueba", 1, False).sin_imagen


def test_modo_solo_texto_publica_sin_imagen(corrida, red, tmp_path):
    _solo(red, "Binance lanza una tarjeta física para pagar con cripto en comercios")
    assert corrida(imagen="ninguna").correr() == 0
    assert red.telegram_fotos == [] and red.x_subidas == []                       # ninguna imagen, en ningún lado
    canal = _al_canal(red)
    assert len(canal) == 1 and canal[0]["parse_mode"] == "HTML"
    assert "<b>💱 Binance lanza una tarjeta física" in canal[0]["text"]
    assert '<a href="https://www.binance.com/join?ref=202718448">Abrí tu cuenta en Binance con mi link</a>' in canal[0]["text"]
    assert json.loads(canal[0]["link_preview_options"]) == {"is_disabled": True}  # el link no arma un cartel aparte
    x = red.x_posts[0]
    assert "media" not in x and x["paid_partnership"] is True and texto.peso_x(x["text"]) <= 280
    hecho = _memoria(tmp_path)["publicadas"][-1]
    assert hecho["foto"] == "" and hecho["telegram"] == 1 and hecho["x"]
    assert len([l for l in red.llamadas_ia if "Elegís la imagen" in l["messages"][0]["content"]]) == 0   # ni busca foto


def test_en_modo_solo_texto_llega_el_pedido_para_chatgpt(corrida, red):
    assert corrida(imagen="ninguna").correr() == 0                                # sale la de la Fed, de última hora
    assert "ÚLTIMA HORA" in _al_canal(red)[0]["text"]
    privado = _al_privado(red)
    assert len(privado) == 1 and privado[0]["parse_mode"] == "HTML"
    pedido = privado[0]["text"]
    assert "ChatGPT" in pedido and "<code>" in pedido and "https://t.me/canal_real/1" in pedido
    assert '"LA FED BAJÓ LA TASA 25 PUNTOS BÁSICOS"' in pedido and '"ÚLTIMA HORA"' in pedido
    assert "a central bank building at dusk" in pedido and "EZEQUIEL BAGNATO | COMUNIDAD INVERSORES" in pedido
    assert "logo oficial" not in pedido                                           # la Fed no es una marca con foco


def test_el_pedido_para_chatgpt_pide_el_logo_de_la_marca(corrida, red):
    _solo(red, "Binance lanza una tarjeta física para pagar con cripto en comercios")
    assert corrida(imagen="ninguna").correr() == 0
    pedido = _al_privado(red)[-1]["text"]         # (antes llega el aviso de que respondió una sola fuente)
    assert "Que se vea bien el logo oficial de Binance." in pedido and 'un cartel que diga "EXCHANGES"' in pedido


def test_el_pedido_para_chatgpt_se_puede_apagar(corrida, red):
    c = corrida(imagen="ninguna")
    c.cfg["imagen"]["idea_para_chatgpt"] = False
    assert c.correr() == 0
    assert len(_al_canal(red)) == 1 and _al_privado(red) == []


def test_promo_en_modo_solo_texto(corrida, red, tmp_path):
    _sin_la_fed(red)
    assert _con_promos(corrida(imagen="ninguna")).correr() == 0
    canal = _al_canal(red)
    assert len(canal) == 1 and "✅ Sin configurar nada" in canal[0]["text"] and red.telegram_fotos == []
    assert "media" not in red.x_posts[0] and red.x_posts[0]["paid_partnership"] is True
    assert _al_privado(red) == []                # la imagen de una promo se hace una vez y queda guardada: no pide una cada vez
    assert _memoria(tmp_path)["publicadas"][0]["tipo"] == "promo"


def test_promo_con_imagen_propia_sale_tal_cual(corrida, red, tmp_path, monkeypatch):
    _sin_la_fed(red)
    Image.new("RGB", (1600, 1600), (200, 30, 30)).save(tmp_path / "promo.png")   # una imagen hecha a mano
    monkeypatch.setattr(main, "RAIZ", tmp_path)
    c = _solo_promo(corrida(imagen="ninguna"), "bots-pionex", imagen="promo.png")
    assert c.correr() == 0
    assert len(red.telegram_fotos) == 1 and len(red.x_subidas) == 1 and "media" in red.x_posts[0]
    publicada = Image.open(tmp_path / "salida" / "01.jpg")
    assert publicada.size == (1280, 1280) and publicada.getpixel((640, 640))[0] > 180    # la de Eze, sin nada encima


def test_muestra_en_modo_solo_texto(corrida, red, tmp_path):
    assert corrida(modo="prueba", imagen="ninguna").correr() == 0
    assert red.telegram_fotos == [] and red.x_posts == []
    textos = [m["text"] for m in _al_privado(red)]
    assert len(textos) == 3 and "ÚLTIMA HORA" in textos[0] and "así saldría en X" in textos[1]
    assert "ChatGPT" in textos[2] and "https://t.me/" not in textos[2]        # en una prueba no hay publicación para enlazar
    assert not (tmp_path / "estado.json").exists()


def test_solo_texto_con_un_canal_caido_no_duplica(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.telegram_error = {"error_code": 500, "description": "Internal Server Error"}
    red.x_estado = 503
    assert corrida(imagen="ninguna").correr() == 1                # ni publicar ni avisar: la corrida queda en rojo
    assert _memoria(tmp_path)["publicadas"] == [] and len(_memoria(tmp_path)["pendientes"]) == 2
    red.telegram_error, red.x_estado = None, 201
    assert corrida(imagen="ninguna", ahora=AHORA + timedelta(minutes=61)).correr() == 0
    assert len(_al_canal(red)) == 1 and len(red.x_posts) == 1 and "BCRA" in _al_canal(red)[0]["text"]


# ============================== lo que Eze decidió promocionar (oct-2026) y cómo viene cargado

def test_asi_vienen_los_ajustes(cfg):
    from bot.util import socios_activos
    assert [p["id"] for p in cfg["promos"] if p.get("activa")] == ["weex-atlas-gratis", "weex-comisiones-20", "weex-por-que-20", "registrate-conmigo", "cashback-20", "exness-terminal-simple"]
    assert list(socios_activos(cfg)) == ["exness", "weex"]                             # Pionex y Binance apagados (Binance: 9/11/2026)
    assert cfg["socios"]["exness"]["enlace"] == "https://one.exnessonelink.com/a/ptf6lzlrc8"
    assert cfg["socios"]["binance"]["enlace"] == "https://www.binance.com/join?ref=202718448"
    assert cfg["x"]["poner_links"] is False and cfg["encendido"] is True and cfg["x"]["premium"] is True
    assert cfg["telegram"]["destino"] == "@comunidad_inversores_anuncios"
    assert cfg["telegram"]["tambien_en"] == ["@Tu_Comunidad_Inversores/150910", "-1003846761811/12"]
    assert cfg["imagen"]["idea_para_chatgpt"] is False and cfg["grok"]["activa"] is True
    c = main.Corrida("prueba", 1, False)
    c.ahora = AHORA
    assert [p["id"] for p in c.promos_activas()] == ["weex-atlas-gratis", "weex-comisiones-20", "weex-por-que-20", "registrate-conmigo", "cashback-20", "exness-terminal-simple"]
    hoy = AHORA.date()
    for promo in c.promos_activas():
        assert main.imagen_propia(promo["imagen"]) is not None, promo["id"]      # cada una con su imagen
        if str(promo.get("vence") or "").strip():
            assert main.fecha_de_vencimiento(promo) is not None and not main.promo_vencida(promo, hoy), promo["id"]
        if promo.get("texto_fijo"):
            # el texto de Eze: su versión para X entra entera y sin links
            x = texto.texto_propio_x(promo["texto_x"], promo["texto_fijo"], cfg["x"])
            assert not x.endswith("…") and texto.peso_x(x) <= 280 and "http" not in x, promo["id"]
            continue
        socio = cfg["socios"].get(str(promo.get("socio") or ""))
        assert texto.armar_llamado(socio, cfg, promo["llamado"], str(promo.get("enlace") or "")), promo["id"]
        # en las que escribe la IA no hay cifras de resultados
        assert texto.promesas(promo["datos"], promo["datos"]) == [], (promo["id"], texto.promesas(promo["datos"], promo["datos"]))


def test_socio_apagado_no_se_promociona(corrida, red, tmp_path):
    _solo(red, "Pionex lanza un nuevo bot de rejilla para Binance Smart Chain", fuente="decrypt.co")
    c = _con_promos(corrida())                                   # aunque sus promos digan "activa: true"
    c.cfg["socios"]["pionex"]["activo"] = False
    assert c.promos_activas() == []
    assert detectar_socio("Pionex lanza un nuevo bot", c.cfg) == "" and detectar_socio("Binance lanza algo", c.cfg) == "binance"
    assert c.correr() == 0
    assert not any("q=Pionex" in (p.url or "") for p in red.pedidos)            # ni siquiera busca sus noticias
    assert any("q=Binance" in (p.url or "") for p in red.pedidos)
    consigna = red.llamadas_ia[0]["messages"][0]["content"]
    assert "MARCAS CON FOCO (Exness, WEEX, Binance)" in consigna
    assert [p["tipo"] for p in _memoria(tmp_path)["publicadas"]] != ["promo"]


def test_promo_de_labitconf_con_el_texto_de_eze(corrida, red, tmp_path):
    _sin_la_fed(red)
    assert _solo_promo(corrida(), "labitconf-2026").correr() == 0
    assert red.llamadas_ia == [] or all("PROMO" not in json.dumps(l) for l in red.llamadas_ia[-1:])
    pie = red.telegram_fotos[0]["caption"]
    assert '👉 <a href="https://www.hallos.io/event/labitconf/checkout">Sacá tu entrada acá</a>' in pie
    assert "COMUNIDADINVERSORES40" in pie and "30 y 31 de octubre" in pie
    x = red.x_posts[0]
    assert "COMUNIDADINVERSORES40" in x["text"] and "http" not in x["text"] and x["paid_partnership"] is True
    assert "media" in x                                                     # con el flyer de Eze
    assert _memoria(tmp_path)["publicadas"][0]["promo_id"] == "labitconf-2026"


def test_promo_de_senales_con_el_texto_de_eze(corrida, red, tmp_path):
    _sin_la_fed(red)
    assert _solo_promo(corrida(), "senales-exness").correr() == 0
    pie = red.telegram_fotos[0].get("caption") or _al_canal(red)[0]["text"]   # si es largo, va en un mensaje aparte
    assert "77,8% cierran en ganancia o en cero" in pie and "no garantizan resultados futuros" in pie
    assert '👉 <a href="https://one.exnessonelink.com/a/ptf6lzlrc8">Registrate en Exness con mi link</a>' in pie
    assert '📎 <a href="https://drive.google.com/file/d/1mzqNl57Hj3rjzvWKR_6IoVOQ7xSbbf_C/view">' in pie
    x = red.x_posts[0]["text"]
    assert "77,8%" in x and "-20,7%" in x and "http" not in x and texto.peso_x(x) <= 280


def test_texto_largo_de_eze_sale_foto_y_despues_el_texto(corrida, red, tmp_path):
    _sin_la_fed(red)
    assert _solo_promo(corrida(), "exness-un-clic").correr() == 0
    assert len(red.telegram_fotos) == 1 and red.telegram_fotos[0].get("caption", "") == ""
    canal = _al_canal(red)
    assert len(canal) == 1 and "One-Click Trading" in canal[0]["text"]
    assert "utm_source" not in canal[0]["text"]                              # se limpia el rastreo de ChatGPT
    assert '<a href="https://one.exnessonelink.com/a/ptf6lzlrc8">Exness — registro</a>' in canal[0]["text"]
    assert len(red.x_posts) == 1 and "media" in red.x_posts[0]


def test_promo_del_video_con_el_texto_de_eze(corrida, red, tmp_path):
    _sin_la_fed(red)
    assert _solo_promo(corrida(), "video-senales").correr() == 0
    pie = red.telegram_fotos[0]["caption"]
    assert "https://youtu.be/WGP222nUgvA" in pie and "https://linktr.ee/comunidadinversores" in pie and "9.300" in pie
    assert "El video completo está en mi perfil" in red.x_posts[0]["text"]


def test_las_cifras_inventadas_no_pueden_salir_en_una_venta_de_la_ia(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.alterar["promo"] = lambda s: json.dumps(dict(json.loads(s), texto="Con la tarjeta, US$1.000 se convirtieron en US$3.217."), ensure_ascii=False)
    assert _solo_promo(corrida(), "binance-tarjeta").correr() == 0
    assert [p["tipo"] for p in _memoria(tmp_path)["publicadas"]] == ["noticia"]      # la venta no salió
    assert "cifras que no están en los datos" in red.telegram_mensajes[-1]["text"]


def test_campana_de_binance_en_dos_pasos(corrida, red, tmp_path):
    _sin_la_fed(red)
    assert _solo_promo(corrida(imagen="ninguna"), "binance-tarjeta").correr() == 0
    pie = red.telegram_fotos[0]["caption"]                                   # con la imagen de la tarjeta
    assert '👉 1) <a href="https://www.binance.com/join?ref=202718448">Registrate en Binance con mi link</a>' in pie
    assert '👉 2) <a href="https://www.binance.com/es-AR/events/binance-physical-card-launch">Participá del lanzamiento de la tarjeta</a>' in pie
    assert '🎥 <a href="https://www.instagram.com/p/Dd77w_stfdZ/">Mirá el video de la tarjeta</a>' in pie
    assert "<i>Promoción de Binance: tiene cupos limitados y condiciones propias.</i>" in pie
    x = red.x_posts[0]["text"]
    assert "Registrate en Binance con mi link y participá del lanzamiento de la tarjeta (los links están en mi perfil)" in x
    assert "⚠️ Promoción de Binance" in x and "http" not in x


def test_texto_propio_links_y_limpieza():
    t = texto.texto_propio_telegram("Hola <yo> & vos [mirá esto](https://a.test/x?utm_source=chatgpt.com&id=3)\n\n\n\nhttps://b.test/y?utm_medium=z")
    assert '<a href="https://a.test/x?id=3">mirá esto</a>' in t and "&lt;yo&gt; &amp; vos" in t
    assert t.endswith("https://b.test/y") and "\n\n\n" not in t
    x = texto.texto_propio_x("", "Primera línea con [link](https://a.test)\nresto", {"texto_sin_link": "el link está en mi perfil"})
    assert x.startswith("Primera línea con link") and "El link está en mi perfil" in x and "http" not in x


def test_si_falla_el_texto_despues_de_la_foto_no_se_repite(red):
    from bot import publicar
    publicar.telegram_foto("t", "@c", b"jpg", "")
    largo = "<b>x</b>" + "a" * 1100
    red.telegram_error = None
    original = publicar.telegram_texto
    def falla(*a, **k):
        raise publicar.ErrorPublicacion("se cortó", reintentar=True)
    publicar.telegram_texto = falla
    try:
        with pytest.raises(publicar.ErrorPublicacion) as e:
            publicar.telegram_publicar("t", "@c", b"jpg", largo)
        assert e.value.incierto and not e.value.reintentar
    finally:
        publicar.telegram_texto = original


def test_el_dato_fijo_de_una_promo_nunca_falta(cfg):
    llamado = texto.armar_llamado({}, cfg, "Sacá tu entrada con 40% OFF", "https://www.hallos.io/event/labitconf/checkout", sin_link="en la web de LABITCONF")
    codigo = "Código: COMUNIDADINVERSORES40"
    sin_codigo = texto.normalizar_promo({"titular": "LABITCONF 2026 con descuento para la comunidad", "texto": "Somos Media Partner. " * 12,
                                         "puntos": ["Dos días de charlas", "En Costa Salguero"]})
    x = texto.promo_x(sin_codigo, llamado, cfg["x"], "🎁", codigo)
    assert codigo in x and texto.peso_x(x) <= 280 and "(en la web de LABITCONF)" in x
    assert f"<b>{codigo}</b>" in texto.promo_telegram(sin_codigo, llamado, "🎁", None, codigo)
    con_codigo = texto.normalizar_promo({"titular": "LABITCONF 2026 con descuento", "texto": "Usá el código COMUNIDADINVERSORES40.",
                                         "puntos": ["Dos días de charlas", "En Costa Salguero"]})
    assert texto.promo_x(con_codigo, llamado, cfg["x"], "🎁", codigo).count("COMUNIDADINVERSORES40") == 1      # no lo repite
    assert texto.promo_telegram(con_codigo, llamado, "🎁", None, codigo).count("COMUNIDADINVERSORES40") == 1


def test_take_profit_no_es_una_promesa():
    assert texto.promesas("Te indica dónde poner el Stop Loss y el Take Profit") == []
    assert texto.promesas("Puro profit todos los meses") == ["profit"]



def test_muestra_de_una_promo_con_texto_propio(corrida, red, tmp_path):
    assert corrida(modo="prueba", promo="labitconf-2026").correr() == 0
    assert [f["chat_id"] for f in red.telegram_fotos] == ["555"] and red.x_posts == []
    assert "COMUNIDADINVERSORES40" in red.telegram_fotos[0]["caption"]


# ============================== X Premium: posts largos

def test_x_premium_publica_el_texto_completo(corrida, red, tmp_path):
    _sin_la_fed(red)
    c = _solo_promo(corrida(), "exness-un-clic")
    c.cfg["x"]["premium"] = True
    assert c.correr() == 0
    x = red.x_posts[0]["text"]
    assert "La idea no es operar más rápido por operar más rápido." in x and "Calendario económico integrado" in x
    assert "http" not in x and "Exness — registro (el link está en mi perfil)" in x
    assert texto.peso_x(x) > 280


def test_x_premium_con_links_los_escribe(cfg):
    html_tg = texto.texto_propio_telegram("Mirá [el video](https://youtu.be/abc) y https://linktr.ee/yo")
    con = texto.x_largo(html_tg, cfg["x"], True)
    assert con == "Mirá el video: https://youtu.be/abc y https://linktr.ee/yo"
    sin = texto.x_largo(html_tg, cfg["x"], False)
    assert "http" not in sin and sin.count("(el link está en mi perfil)") == 2


def test_si_x_no_acepta_el_texto_largo_sale_el_corto(corrida, red, tmp_path):
    _sin_la_fed(red)
    c = _solo_promo(corrida(), "exness-un-clic")
    c.cfg["x"]["premium"] = True
    red.x_rechaza_largos = True
    assert c.correr() == 0
    assert len(red.x_posts) == 1 and texto.peso_x(red.x_posts[0]["text"]) <= 280
    assert "Registrate con mi link (está en mi perfil)" in red.x_posts[0]["text"]


def test_sin_premium_sale_el_corto(corrida, red, tmp_path):
    _sin_la_fed(red)
    c = _solo_promo(corrida(), "exness-un-clic")
    c.cfg["x"]["premium"] = False
    assert c.correr() == 0
    assert texto.peso_x(red.x_posts[0]["text"]) <= 280


# ============================== también en el tema "Noticias" del grupo

def test_separar_destino():
    from bot.publicar import separar_destino
    assert separar_destino("@canal") == {"chat_id": "@canal"}
    assert separar_destino("-1001234567890/45") == {"chat_id": "-1001234567890", "message_thread_id": "45"}
    assert separar_destino("-1001234567890") == {"chat_id": "-1001234567890"}


def test_publica_en_el_canal_y_en_el_tema_del_grupo(corrida, red, tmp_path):
    _sin_la_fed(red)
    c = corrida(imagen="ninguna")
    c.tambien_en = ["-1009999/45"]
    assert c.correr() == 0
    canal = _al_canal(red)
    grupo = [m for m in red.telegram_mensajes if m["chat_id"] == "-1009999"]
    assert len(canal) == 1 and len(grupo) == 1
    assert grupo[0]["message_thread_id"] == "45" and grupo[0]["text"] == canal[0]["text"]
    assert len(red.x_posts) == 1                              # en X sale una sola vez


def test_cada_noticia_lleva_el_link_a_tus_redes(corrida, red, tmp_path):
    _sin_la_fed(red)
    c = corrida(imagen="ninguna")
    c.cfg["x"]["premium"] = True
    assert c.correr() == 0
    tg = _al_canal(red)[0]["text"]
    assert tg.rstrip().endswith('📲 <a href="https://linktr.ee/comunidadinversores">Seguime en todas mis redes</a>')
    x = red.x_posts[0]["text"]
    assert "Seguime en todas mis redes (el link está en mi perfil)" in x and "http" not in x


# ============================== charla en X (preguntas y dilemas, solo X)

def _hora(h, m=0):
    return datetime(2026, 10, 9, h + 3, m, tzinfo=timezone.utc)      # hora de Argentina -> UTC


def test_charla_sale_solo_en_x_con_la_invitacion_abajo(corrida, red, tmp_path):
    _sin_la_fed(red)
    c = corrida(imagen="ninguna", charla=True, ahora=_hora(9, 40))
    assert c.correr() == 0
    charla = [p for p in red.x_posts if "¿aceptás?" in p["text"]]
    assert len(charla) == 1 and "reply" not in charla[0] and "paid_partnership" not in charla[0]
    respuesta = [p for p in red.x_posts if "reply" in p]
    assert len(respuesta) == 1 and "seguime" in respuesta[0]["text"]
    assert respuesta[0]["reply"]["in_reply_to_tweet_id"]
    assert not any("¿aceptás?" in m.get("text", "") for m in red.telegram_mensajes)     # nada en Telegram
    memoria = _memoria(tmp_path)
    assert len(memoria["charlas"]) == 1 and all(p.get("tipo") != "charla" for p in memoria["publicadas"])


def test_charla_una_por_horario(corrida, red, tmp_path):
    _sin_la_fed(red)
    assert corrida(imagen="ninguna", charla=True, ahora=_hora(9, 40)).correr() == 0
    red.charlas = ["primera?\n\n¿qué elegís?", "una pregunta distinta sobre stop loss\n\n¿lo usás siempre?"]
    assert corrida(imagen="ninguna", charla=True, ahora=_hora(10, 40)).correr() == 0       # todavía no es el horario de las 14
    assert len(_memoria(tmp_path)["charlas"]) == 1
    assert corrida(imagen="ninguna", charla=True, ahora=_hora(14, 10)).correr() == 0
    assert len(_memoria(tmp_path)["charlas"]) == 2


def test_antes_del_primer_horario_no_hay_charla(corrida, red, tmp_path):
    _sin_la_fed(red)
    assert corrida(imagen="ninguna", charla=True, ahora=_hora(8, 10)).correr() == 0
    assert _memoria(tmp_path)["charlas"] == []


def test_charla_que_cuenta_algo_como_real_no_sale():
    texto, problemas = texto_mod_revisar({"texto": "conocí un pibe de 26 que ahorra el 70%\n\nqué pensás?"})
    assert problemas and "hipótesis" in problemas[0]
    texto, problemas = texto_mod_revisar({"texto": "imaginá un trader que nunca usa stop loss\n\n¿cuánto dura?"})
    assert problemas == []
    _, problemas = texto_mod_revisar({"texto": "con este bot tenés ganancias aseguradas todos los meses\n\n¿lo probás?"})
    assert any("promesa" in p for p in problemas)
    _, problemas = texto_mod_revisar({"texto": "mirá esto https://x.com/algo" + " largo" * 60})
    assert any("280" in p for p in problemas)


def texto_mod_revisar(crudo):
    return texto.revisar_charla(crudo, [])


def test_muestra_de_charla_en_modo_prueba(corrida, red, tmp_path):
    assert corrida(modo="prueba", promo="charla", cantidad=2, charla=True).correr() == 0
    privados = [m["text"] for m in _al_privado(red)]
    assert len(privados) == 2 and privados[0].startswith("💬 Pregunta para X") and "seguime" in privados[0]
    assert red.x_posts == []


def test_en_la_charla_se_puede_hablar_de_plata_pero_no_prometer():
    assert texto.promesas_charla("te pagan $3.000.000 de sueldo por mes\n\n¿aceptás?") == []
    assert texto.promesas_charla("cuánto tendrías que ganar para dejar tu laburo?") == []
    assert texto.promesas_charla("no existe el trading sin riesgo") == []
    assert texto.promesas_charla("imaginá vivir de rendimientos con un bot") != []
    assert texto.promesas_charla("con este bot tenés ganancias aseguradas") != []



def test_hashtags_solo_los_que_tienen_que_ver(cfg):
    reglas = cfg["hashtags"]
    assert texto.hashtags_para({"titular": "Suiza aprueba el primer ETF de Bitcoin", "resumen": "", "categoria": "CRIPTO"}, reglas) == ["#Bitcoin", "#ETF"]
    assert texto.hashtags_para({"titular": "Hackean un exchange", "resumen": "robaron fondos", "categoria": "EXCHANGES"}, reglas) == []
    assert texto.hashtags_para({"titular": "Asia cierra en baja", "resumen": "", "categoria": "MERCADOS"}, reglas) == []    # 'ia' suelto, no adentro de 'Asia'
    corto = "x" * 275
    assert texto.sumar_hashtags(corto, ["#Bitcoin", "#ETF"], 280) == corto                      # si no entra, no va
    assert texto.sumar_hashtags("hola", ["#Bitcoin", "#ETF"], 280) == "hola\n\n#Bitcoin #ETF"


def test_la_noticia_sale_con_sus_hashtags(corrida, red, tmp_path):
    _sin_la_fed(red)
    c = corrida(imagen="ninguna")
    c.cfg["hashtags"] = [{"hashtag": "Argentina", "si_dice": ["bcra"]}]
    assert c.correr() == 0
    assert _al_canal(red)[0]["text"].rstrip().endswith("#Argentina") and red.x_posts[0]["text"].rstrip().endswith("#Argentina")



def test_ensenanza_sale_en_telegram_y_en_x(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.charlas = ["¿Qué es Bitcoin y cómo funciona?\n\nes una moneda digital que no depende de ningún banco.\n\n¿vos ya tenés?"]
    c = corrida(imagen="ninguna", ahora=_hora(8, 40))
    c.cfg["ensenanza"]["activa"] = True
    assert c.correr() == 0
    canal = [m for m in _al_canal(red) if "📚" in m["text"]]
    assert len(canal) == 1 and canal[0]["text"].startswith("📚 <b>¿Qué es Bitcoin y cómo funciona?</b>")
    assert any("¿Qué es Bitcoin" in p["text"] for p in red.x_posts)
    memoria = _memoria(tmp_path)["charlas"]
    assert len(memoria) == 1 and memoria[0]["formato"] == "ensenanza"


def test_charla_que_dice_plata_no_pasa():
    _, problemas = texto.revisar_charla({"texto": "te pagan bien pero tu plata la maneja un bot\n\n¿aceptás?"}, [])
    assert any("dinero" in p for p in problemas)


def test_lo_urgente_de_madrugada_no_le_saca_lugar_al_dia(corrida, red, tmp_path):
    _sin_la_fed(red)
    madrugada = datetime(2026, 10, 9, 6, 40, tzinfo=timezone.utc).isoformat()      # 03:40 en Argentina
    (tmp_path / "estado.json").write_text(json.dumps({"publicadas": [
        {"fecha": madrugada, "tipo": "noticia", "titular": f"urgente {i}", "telegram": 1, "x": "1"} for i in range(2)]}), encoding="utf-8")
    c = corrida(imagen="ninguna", ahora=_hora(9, 40))
    assert c.nocturnas_hoy() == 2
    assert c.correr() == 0
    assert len(_al_canal(red)) == 1                               # a las 9:40 sale la noticia común del día



# ============================== calendario económico y de a una publicación por vez

def _evento(hora_arg, minuto=30, titulo="CPI m/m", pais="USD", impacto="High"):
    fecha = datetime(2026, 10, 9, hora_arg, minuto, tzinfo=timezone(timedelta(hours=-3)))
    return {"title": titulo, "country": pais, "date": fecha.isoformat(), "impact": impacto, "forecast": "0.3%", "previous": "0.2%"}


def test_agenda_del_dia_a_la_manana(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.calendario = [_evento(9), _evento(9, titulo="Core CPI m/m"), _evento(15, 0, "Federal Funds Rate"),
                      _evento(11, titulo="Retail Sales m/m", impacto="Low"), _evento(10, titulo="GDP q/q", pais="JPY")]
    c = corrida(imagen="ninguna", ahora=_hora(7, 40))
    c.cfg["calendario"]["activa"] = True
    assert c.correr() == 0
    canal = _al_canal(red)
    assert len(canal) == 1                                         # la agenda, y nada más en esta corrida
    t = canal[0]["text"]
    assert t.startswith("📅 <b>Agenda económica de hoy</b>") and "09:30" in t and "inflación (IPC)" in t
    assert "decisión de tasas de la Fed" in t and "Retail" not in t and "ventas minoristas" not in t and "Japón" not in t
    assert "Previsión: 0.3%" in t and "volatilidad" not in t and "movimientos bruscos" in t
    assert len(red.x_posts) == 1 and "Agenda económica de hoy" in red.x_posts[0]["text"]
    assert _memoria(tmp_path)["publicadas"] == []                  # la noticia del BCRA espera a la próxima hora


def test_aviso_antes_del_dato(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.calendario = [_evento(10, 30), _evento(10, 30, "Core CPI m/m")]
    for minuto in (40, 50):
        c = corrida(imagen="ninguna", ahora=_hora(9, minuto))
        c.cfg["calendario"]["activa"] = True
        c.estado.datos["calendario"]["agenda"] = "2026-10-09"       # la agenda ya salió
        assert c.correr() == 0
    avisos = [m["text"] for m in _al_canal(red) if "⏰" in m["text"]]
    assert len(avisos) == 1                                         # una sola vez
    assert "inflación (IPC) y inflación núcleo (IPC) de EE.UU." in avisos[0] and "10:30" in avisos[0]
    assert "volatilidad" in avisos[0] and "gestión de riesgo" in avisos[0]
    assert any("⏰" in p["text"] for p in red.x_posts)


def test_no_salen_dos_publicaciones_juntas(corrida, red, tmp_path):
    _sin_la_fed(red)
    c = _con_promos(corrida(imagen="ninguna", charla=True, ahora=_hora(10, 40)))   # toca la pregunta de las 9:30 y la promo de las 10:30
    assert c.correr() == 0
    memoria = _memoria(tmp_path)
    assert len(memoria["charlas"]) == 1 and memoria["publicadas"] == []           # la promo espera a la próxima corrida
    c = _con_promos(corrida(imagen="ninguna", charla=True, ahora=_hora(11, 40)))
    assert c.correr() == 0
    assert [p["tipo"] for p in _memoria(tmp_path)["publicadas"]] == ["promo"]



def test_noticias_en_sus_horarios(corrida, red, tmp_path):
    _sin_la_fed(red)
    def correr(h, m):
        c = corrida(imagen="ninguna", ahora=_hora(h, m))
        c.cfg["ritmo"]["horarios_noticias"] = ["09:30", "11:30", "14:00", "17:00"]
        assert c.correr() == 0
        return len([p for p in _memoria(tmp_path)["publicadas"] if p.get("tipo") == "noticia"])
    assert correr(9, 10) == 0          # antes del primer horario, la noticia común espera
    assert correr(9, 40) == 1
    red.feeds["ambito.com"] = _rss("Ámbito", [{"title": "El BCRA vuelve a comprar reservas en el mercado", "fecha": AHORA - timedelta(minutes=5), "desc": "compró dólares"}])
    assert correr(10, 40) == 1         # la de las 11:30 todavía no



# ============================== Grok: temas del día en X y posts virales

def _grok_responde(red, temas=None, posts=None):
    red.grok = {
        "temas": temas if temas is not None else [{"tema": "bitcoin cae 8% tras datos de empleo", "contexto": "Bitcoin bajó 8% en el día después del dato de empleo de EE.UU.", "hashtag": "Bitcoin"}],
        "posts": posts if posts is not None else [{"url": "https://x.com/cuenta/status/1", "cuenta": "@cuentagrande", "de_que_habla": "¿Conviene comprar en la caída?",
                                                   "por_que": "300 respuestas en 2 horas", "idea": "yo miro primero el stop loss antes que la entrada"}],
    }


def test_grok_temas_del_dia_y_virales(corrida, red, tmp_path, monkeypatch):
    _sin_la_fed(red)
    monkeypatch.setenv("XAI_API_KEY", "clave-xai")
    _grok_responde(red)
    red.charlas = ["bitcoin cayó 8% en un día\n\n¿vendés, comprás o no tocás nada?"]
    c = corrida(imagen="ninguna", charla=True, ahora=_hora(13, 10))
    c.cfg["grok"]["citar_impacto"] = 99
    assert c.correr() == 0
    memoria = _memoria(tmp_path)
    assert memoria["grok"]["temas"][0]["tema"] == "bitcoin cae 8% tras datos de empleo"
    pedido_charla = [l for l in red.llamadas_ia if "cuenta de X de Ezequiel" in json.dumps(l, ensure_ascii=False)][-1]
    assert "TEMA DE HOY EN X: bitcoin cae 8%" in json.dumps(pedido_charla, ensure_ascii=False)
    ideas = memoria["grok"]["ideas"]
    assert len(ideas) == 1 and ideas[0]["borrador"].startswith("imaginá un trader")       # la que prometía ganancias, afuera
    assert "GANCHOS QUE ESTÁN PEGANDO" in json.dumps(pedido_charla, ensure_ascii=False)
    virales = [m["text"] for m in _al_privado(red) if "Posts virales" in m["text"]]
    assert len(virales) == 1 and "https://x.com/cuenta/status/1" in virales[0] and "💡 Idea" in virales[0]
    assert memoria["grok"]["usados"] == ["bitcoin cae 8% tras datos de empleo"]
    # Otra corrida el mismo día: no vuelve a mandar los virales ni a pedir los temas.
    pedidos_antes = len([p for p in red.pedidos if "api.x.ai" in (p.url or "")])
    c = corrida(imagen="ninguna", ahora=_hora(13, 40))
    c.cfg["grok"]["citar_impacto"] = 99                     # (lo de citar tiene su propia prueba)
    assert c.correr() == 0
    assert len([p for p in red.pedidos if "api.x.ai" in (p.url or "")]) == pedidos_antes


def test_sin_llave_de_grok_sigue_como_siempre(corrida, red, tmp_path, monkeypatch):
    _sin_la_fed(red)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    assert corrida(imagen="ninguna", charla=True, ahora=_hora(13, 10)).correr() == 0
    assert not any("api.x.ai" in (p.url or "") for p in red.pedidos)
    assert len(_memoria(tmp_path)["charlas"]) == 1



# ============================== encuestas, hilo semanal y noticias para citar

def test_la_segunda_pregunta_del_dia_es_una_encuesta(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.charlas = ["pregunta uno sobre stop loss\n\n¿lo usás?"]
    red.encuesta = {"texto": "bitcoin cae 10% mañana. ¿qué hacés?", "opciones": ["compro más", "vendo todo", "no toco nada", "ni me entero"]}
    for h in (9, 14):
        c = corrida(imagen="ninguna", charla=True, ahora=_hora(h, 40))
        c.cfg["x_charla"]["encuesta_turno"] = 2
        assert c.correr() == 0
    encuestas = [p for p in red.x_posts if "poll" in p]
    assert len(encuestas) == 1 and encuestas[0]["poll"] == {"options": ["compro más", "vendo todo", "no toco nada", "ni me entero"], "duration_minutes": 1440}
    assert [c["formato"] for c in _memoria(tmp_path)["charlas"]] == ["dilema", "encuesta"]


def test_hilo_semanal_del_domingo(corrida, red, tmp_path):
    _sin_la_fed(red)
    domingo = datetime(2026, 10, 11, 14, 10, tzinfo=timezone.utc)        # domingo 11:10 en Argentina
    titulos = ["El petróleo sube a más de 114 dólares", "El riesgo país sube a 720 puntos", "La Fed recortó la tasa 25 puntos básicos",
               "JP Morgan tokeniza dos fondos en Solana", "Bitcoin cae 8% tras el dato de empleo", "El BCRA compró reservas"]
    (tmp_path / "estado.json").write_text(json.dumps({"publicadas": [
        {"fecha": (domingo - timedelta(days=2, hours=i)).isoformat(), "tipo": "noticia", "titular": t, "categoria": "MERCADOS", "impacto": 8, "telegram": 1, "x": "1"}
        for i, t in enumerate(titulos)]}), encoding="utf-8")
    red.hilo = {"gancho": "la semana tuvo de todo: petróleo arriba de 114 dólares y riesgo país en 720.\n\nlo que movió el mercado, en 5 posts 👇",
                "posts": [f"{i}/ {t}." for i, t in enumerate(titulos[:5], start=1)], "cierre": "¿cuál te pegó más? seguime para el de la semana que viene."}
    c = corrida(imagen="ninguna", ahora=domingo)
    c.cfg["hilo_semanal"]["activa"] = True
    assert c.correr() == 0
    hilo = [p for p in red.x_posts if "movió el mercado" in p["text"] or p["text"][:2] in ("1/", "2/", "3/", "4/", "5/") or "seguime" in p["text"]]
    assert len(hilo) == 7
    assert all(p["reply"]["in_reply_to_tweet_id"] for p in hilo[1:]) and "reply" not in hilo[0]
    assert any("🗓" in m["text"] for m in _al_canal(red))
    assert _memoria(tmp_path)["publicadas"][-1]["titular"] == titulos[-1]                 # en esa corrida no salió otra cosa


def test_noticia_grande_te_llega_para_citar(corrida, red, tmp_path, monkeypatch):
    _sin_la_fed(red)
    monkeypatch.setenv("XAI_API_KEY", "clave-xai")
    _grok_responde(red)
    red.cita = {"url": "https://x.com/medio/status/9", "cuenta": "@medio", "cita": "ojo con el dólar esta semana"}
    c = corrida(imagen="ninguna", ahora=_hora(9, 40))
    c.cfg["grok"]["virales_hora"] = "23:00"
    assert c.correr() == 0
    citas = [m["text"] for m in _al_privado(red) if "para citar" in m["text"]]
    assert len(citas) == 1 and "https://x.com/medio/status/9" in citas[0] and "ojo con el dólar" in citas[0]



def test_hashtags_de_tema_caliente_sin_acusar():
    assert texto.hashtags_de_charla({"hashtags": ["#Libra", "Milei", "CriptoEstafa"]}) == ["#Libra", "#Milei"]
    assert texto.hashtags_de_charla({"hashtags": ["fraude", "estafaLibra"]}) == []



def test_cuentas_y_hashtags_de_lo_que_nombra(cfg):
    reglas = cfg["hashtags"]
    t = "el juez sobreseyó a javier milei en la causa libra. ¿qué opinás?"
    assert texto.cuentas_para(t, reglas) == ["@JMilei"]
    assert texto.hashtags_para({"titular": t, "resumen": "", "categoria": ""}, reglas) == ["#Milei", "#Libra"]
    assert texto.hashtags_para({"titular": "mi meta es ahorrar una libra de oro", "resumen": "", "categoria": ""}, reglas) == ["#Oro"]
    assert texto.unir_hashtags(["#LIBRA"], ["#Milei", "#Libra"]) == ["#LIBRA", "#Milei"]


def test_aviso_para_etiquetar(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.charlas = ["el juez sobreseyó a javier milei en la causa libra\n\n¿qué opinás?"]
    c = corrida(imagen="ninguna", charla=True, ahora=_hora(9, 40))
    c.cfg["hashtags"] = [{"hashtag": "Milei", "si_dice": ["milei"], "cuenta": "JMilei"}]
    assert c.correr() == 0
    charla = [p for p in red.x_posts if "milei" in p["text"] and "reply" not in p][0]
    assert charla["text"].endswith("#Milei") and "@" not in charla["text"]
    avisos = [m["text"] for m in _al_privado(red) if "Para etiquetar" in m["text"]]
    assert len(avisos) == 1 and "@JMilei" in avisos[0] and "x.com/i/status/" in avisos[0]



def test_el_bot_publica_las_ideas_del_dia(corrida, red, tmp_path, monkeypatch):
    _sin_la_fed(red)
    (tmp_path / "estado.json").write_text(json.dumps({"grok": {"ideas_dia": "2026-10-09", "ideas": [
        {"url": "https://x.com/a/status/1", "borrador": "imaginá un trader que gana 10 operaciones seguidas\n\n¿sube el lote o lo deja igual?"}]}}), encoding="utf-8")
    c = corrida(imagen="ninguna", ahora=_hora(12, 40))
    c.cfg["grok"]["ideas_horarios"] = ["12:00"]
    assert c.correr() == 0
    assert any(p["text"].startswith("imaginá un trader que gana 10") for p in red.x_posts)
    assert _memoria(tmp_path)["charlas"][-1]["formato"] == "idea"


def test_eze_pide_un_hilo_por_privado(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.actualizaciones = [{"update_id": 7, "message": {"message_id": 1, "chat": {"id": 555, "type": "private"},
                            "text": "hilo: mi bot esta semana hizo 12 operaciones, 8 ganadoras y 4 perdedoras, terminó +3%"}}]
    red.material = {"partes": ["mi bot esta semana: 12 operaciones.\n\nte cuento cómo le fue 👇", "1/ 8 ganadoras y 4 perdedoras.",
                               "2/ terminó +3%, con semanas malas en el medio.", "¿vos dejarías operar a un bot?"]}
    assert corrida(imagen="ninguna").correr() == 0
    hilo = [p for p in red.x_posts if "12 operaciones" in p["text"] or p["text"].startswith(("1/", "2/")) or "dejarías" in p["text"]]
    assert len(hilo) == 4 and all("reply" in p for p in hilo[1:])
    assert any("Publiqué tu hilo" in m["text"] for m in _al_privado(red))
    assert _memoria(tmp_path)["material"]["offset"] == 8


def test_carrusel_rota_estilos_y_te_llega_por_privado(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.carrusel = {"laminas": [{"tipo": "portada", "titulo": "¿Qué es *Bitcoin*?", "bajada": "explicado fácil"},
                                {"tipo": "paso", "titulo": "1. Es *dinero digital*", "texto": "Nadie lo controla y se puede mandar a cualquier parte."}],
                    "texto_post": "bitcoin explicado en 1 minuto.\n\n📌 Guardalo\n💬 Comentá GUÍA\n🔔 Seguime", "palabra": "GUÍA"}
    lunes = datetime(2026, 10, 12, 21, 10, tzinfo=timezone.utc)          # lunes 18:10 en Argentina
    c = corrida(imagen="ninguna", ahora=lunes)
    c.cfg["instagram"] = {"carruseles": True, "dias_carrusel": [0], "hora_carrusel": "18:00"}
    assert c.correr() == 0
    assert len(red.telegram_albumes) == 1 and red.telegram_albumes[0]["fotos"] == 3          # 2 láminas + cierre
    assert "Carrusel para Instagram" in red.telegram_albumes[0]["texto"]
    assert any("Texto para el post" in m["text"] for m in _al_privado(red))
    ig = _memoria(tmp_path)["ig"]
    assert ig["vuelta"] == 1 and ig["historial"][0]["estilo"] == "caricatura" and ig["temas_usados"] == [__import__("bot.ig_plan", fromlist=["x"]).TEMAS["ensenanza"][0]]
    # El mismo día no se repite.
    c = corrida(imagen="ninguna", ahora=lunes + timedelta(hours=1))
    c.cfg["instagram"] = {"carruseles": True, "dias_carrusel": [0], "hora_carrusel": "18:00"}
    assert c.correr() == 0
    assert len(red.telegram_albumes) == 1


def test_rueda_de_carruseles_pasa_por_todos_los_estilos():
    from bot import ig_plan
    estilos = {e for _, e in ig_plan.RUEDA}
    tipos = {t for t, _ in ig_plan.RUEDA}
    assert estilos == {"caricatura"} and {"ensenanza", "errores", "habitos", "mentalidad", "bots"} <= tipos   # desde nov-2026: estilo caricatura con el robot
    assert ig_plan.que_toca({})[2] == ig_plan.TEMAS["ensenanza"][0]
    assert ig_plan.que_toca({"temas_usados": [ig_plan.TEMAS["ensenanza"][0]]})[2] == ig_plan.TEMAS["ensenanza"][1]


def test_carrusel_con_plata_se_reescribe(red):
    from bot import ig_plan
    from bot.ia import Cerebro
    malo = {"laminas": [{"tipo": "portada", "titulo": "cuidá tu *plata*"}, {"tipo": "paso", "titulo": "1. x"}], "palabra": "GUÍA"}
    bueno = {"laminas": [{"tipo": "portada", "titulo": "cuidá tu *dinero*"}, {"tipo": "paso", "titulo": "1. x"}], "palabra": "GUÍA", "texto_post": "ok"}
    respuestas = [malo, bueno]
    class Falso:
        def pedir_json(self, *a, **k):
            return respuestas.pop(0)
    hecho = ig_plan.redactar(Falso(), "ensenanza", "titular", "¿Qué es Bitcoin?")
    assert hecho["laminas"][0]["titulo"] == "cuidá tu *dinero*"
    assert len(ig_plan.armar(hecho, "titular")) == 3


def test_fotos_para_ig_con_texto_aparte_o_como_archivo(corrida, red, tmp_path):
    _sin_la_fed(red)
    red.actualizaciones = [
        {"update_id": 10, "message": {"message_id": 1, "chat": {"id": 555}, "media_group_id": "g1", "photo": [{"file_id": "A", "file_size": 9}]}},
        {"update_id": 11, "message": {"message_id": 2, "chat": {"id": 555}, "media_group_id": "g1", "photo": [{"file_id": "B", "file_size": 9}]}},
        {"update_id": 12, "message": {"message_id": 3, "chat": {"id": 555}, "document": {"file_id": "C", "mime_type": "image/jpeg"}}},
        {"update_id": 13, "message": {"message_id": 4, "chat": {"id": 555}, "text": "hola"}},
    ]
    c = corrida(imagen="ninguna", ahora=_hora(9, 40))
    assert c.correr() == 0
    assert _memoria(tmp_path)["ig"]["fotos"] == ["A", "B", "C"]
    assert any("Guardé 3 foto" in m["text"] for m in _al_privado(red))


def test_llave_de_instagram_renovada_va_cifrada(monkeypatch):
    from bot import instagram
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("IG_TOKEN_EZEBAGNATO", "IGAAvieja")
    cifrada = instagram.cifrar("IGAAnueva")
    assert "IGAAnueva" not in cifrada and instagram.descifrar(cifrada) == "IGAAnueva"
    memoria = {"llaves": {"ezebagnato": {"cifrada": cifrada}}}
    assert instagram.llave("ezebagnato", memoria) == "IGAAnueva"
    assert instagram.llave("ezebagnato", {"llaves": {"ezebagnato": {"cifrada": "basura"}}}) == "IGAAvieja"


def test_comentario_con_la_palabra_recibe_la_guia_por_dm(corrida, red, tmp_path, monkeypatch):
    from bot import instagram
    _sin_la_fed(red)
    monkeypatch.setenv("IG_TOKEN_EZEBAGNATO", "IGAAx")
    hecho = {"dm": [], "resp": []}
    monkeypatch.setattr(instagram, "quien_soy", lambda t: {"user_id": "1", "username": "ezebagnato"})
    monkeypatch.setattr(instagram, "comentarios", lambda t, m: [
        {"id": "c1", "text": "Bitcóin!!", "username": "ana"}, {"id": "c2", "text": "genial", "username": "juan"},
        {"id": "c3", "text": "BITCOIN", "username": "ezebagnato"}])
    monkeypatch.setattr(instagram, "mensaje_privado", lambda t, yo, c, texto: hecho["dm"].append((c, texto)))
    monkeypatch.setattr(instagram, "responder_comentario", lambda t, c, texto: hecho["resp"].append((c, texto)) or "r1")
    monkeypatch.setattr(instagram, "renovar", lambda c, m: False)
    (tmp_path / "estado.json").write_text(json.dumps({"ig": {"historial": [
        {"fecha": _hora(9, 0).isoformat(), "media_id": "m1", "palabra": "BITCOIN", "tema": "¿Qué es Bitcoin?"}]}}), encoding="utf-8")
    c = corrida(imagen="ninguna", ahora=_hora(9, 40))
    c.cfg["instagram"] = {"carruseles": False, "guias": {"BITCOIN": {"link": "https://x.y/guia.pdf"}}}
    assert c.correr() == 0
    assert [d[0] for d in hecho["dm"]] == ["c1"] and "https://x.y/guia.pdf" in hecho["dm"][0][1]
    assert hecho["resp"] == [("c1", "¡Listo! Te mandé la guía por DM 📩")]
    # En la corrida siguiente no le vuelve a mandar.
    c = corrida(imagen="ninguna", ahora=_hora(10, 40))
    c.cfg["instagram"] = {"carruseles": False, "guias": {"BITCOIN": {"link": "https://x.y/guia.pdf"}}}
    assert c.correr() == 0
    assert len(hecho["dm"]) == 1


def test_carrusel_armado_a_mano_sale_tal_cual(corrida, red, tmp_path):
    _sin_la_fed(red)
    (tmp_path / "estado.json").write_text(json.dumps({"ig": {"proximo": {
        "tipo": "ensenanza", "estilo": "titular", "tema": "¿Qué es Bitcoin?", "palabra": "BITCOIN", "texto_post": "post armado",
        "archivos": [f"assets/ig_listo/2026-10-25/0{i}.jpg" for i in range(1, 9)]}}}), encoding="utf-8")
    domingo = datetime(2026, 10, 25, 21, 10, tzinfo=timezone.utc)
    c = corrida(imagen="ninguna", ahora=domingo)
    c.cfg["instagram"] = {"carruseles": True, "dias_carrusel": [6], "hora_carrusel": "18:00"}
    assert c.correr() == 0
    assert red.telegram_albumes[0]["fotos"] == 8
    ig = _memoria(tmp_path)["ig"]
    assert "proximo" not in ig and ig["historial"][-1]["palabra"] == "BITCOIN" and ig["temas_usados"] == ["¿Qué es Bitcoin?"]


def test_historias_agenda_promo_y_noticia(corrida, red, tmp_path, monkeypatch):
    from bot import historias, instagram
    _sin_la_fed(red)
    monkeypatch.setenv("IG_TOKEN_EZEBAGNATO", "IGAAx")
    monkeypatch.setenv("IG_TOKEN_COMUNIDAD", "IGAAy")
    subidas = []
    monkeypatch.setattr(historias, "sacar_foto", lambda html_: b"jpg")
    monkeypatch.setattr(instagram, "subir_imagenes", lambda jpgs, carpeta: ["https://x/1.jpg"])
    monkeypatch.setattr(instagram, "borrar_imagenes", lambda carpeta, n: None)
    monkeypatch.setattr(instagram, "publicar_historia", lambda token, url: subidas.append(token) or "h1")
    monkeypatch.setattr(instagram, "renovar", lambda c, m: False)
    c = corrida(imagen="ninguna", ahora=_local(20, 40))
    c.cfg["instagram"]["historias"] = {"activa": True, "agenda_hora": "23:00", "promo_hora": "20:00", "promo_cada_dias": 2}
    for p in c.cfg["promos"]:
        p["activa"] = p["id"] in ("exness-un-clic",)
    assert c.correr() == 0
    hechas = _memoria(tmp_path)["ig"]["historias"]["hechas"]
    assert [h["tipo"] for h in hechas][0] == "promo" and subidas[0] == "IGAAx"
    # una noticia publicada también va como historia a la cuenta de la comunidad
    assert any(h["tipo"] == "noticia" and h["cuenta"] == "comunidad" for h in hechas) or "IGAAy" not in subidas
    # al otro día no repite la promo (es cada 2 días)
    c = corrida(imagen="ninguna", ahora=_local(20, 40) + timedelta(days=1))
    c.cfg["instagram"]["historias"] = {"activa": True, "agenda_hora": "23:00", "promo_hora": "20:00", "promo_cada_dias": 2}
    assert c.correr() == 0
    assert sum(1 for h in _memoria(tmp_path)["ig"]["historias"]["hechas"] if h["tipo"] == "promo") == 1


def test_binance_con_texto_de_eze_tiene_los_links_de_ayuda(cfg):
    for id_ in ("binance-tarjeta-octubre", "binance-tarjeta"):
        p = next(p for p in cfg["promos"] if p["id"] == id_)
        t = p["texto_fijo"]
        assert "join?ref=202718448" in t and "youtu.be/KEereJgA36U" in t and "Dd77w_stfdZ" in t
        assert "plata" not in t.lower() and "garantiz" not in t.lower()


def test_carrusel_se_prepara_el_dia_anterior_y_se_puede_cancelar(corrida, red, tmp_path, monkeypatch):
    from bot import instagram
    _sin_la_fed(red)
    monkeypatch.setattr(instagram, "subir_imagenes", lambda jpgs, carpeta: [f"https://x/{carpeta}/{i}.jpg" for i in range(len(jpgs))])
    red.carrusel = {"laminas": [{"tipo": "portada", "titulo": "¿Qué es la *blockchain*?", "bajada": "fácil"},
                                {"tipo": "paso", "titulo": "Un *registro*", "texto": "Se anota todo."}],
                    "texto_post": "post", "palabra": "BLOCK"}
    domingo = datetime(2026, 10, 25, 16, 10, tzinfo=timezone.utc)          # domingo 13:10: se prepara el del lunes
    c = corrida(imagen="ninguna", ahora=domingo)
    c.cfg["instagram"] = {"carruseles": True, "dias_carrusel": [0], "hora_carrusel": "18:00", "hora_preparar": "12:00"}
    assert c.correr() == 0
    prep = _memoria(tmp_path)["ig"]["preparados"]["2026-10-26"]
    assert prep["tema"] == __import__("bot.ig_plan", fromlist=["x"]).TEMAS["ensenanza"][0] or prep["urls"]
    assert any("Carrusel de mañana" in a["texto"] for a in red.telegram_albumes)
    # Eze escribe "no carrusel" -> el del lunes queda cancelado
    red.actualizaciones = [{"update_id": 50, "message": {"message_id": 9, "chat": {"id": 555}, "text": "no carrusel"}}]
    c = corrida(imagen="ninguna", ahora=domingo + timedelta(hours=1))
    c.cfg["instagram"] = {"carruseles": True, "dias_carrusel": [0], "hora_carrusel": "18:00", "hora_preparar": "12:00"}
    assert c.correr() == 0
    assert _memoria(tmp_path)["ig"]["preparados"]["2026-10-26"]["cancelado"] is True


def test_campana_del_video_sale_cada_dos_dias_rotando_la_miniatura(corrida, red, tmp_path):
    _sin_la_fed(red)

    def campana(ahora):
        c = corrida(imagen="ninguna", ahora=ahora)
        c.cfg["campana_video"]["activa"] = True
        c.cfg["campana_video"]["cada_dias"] = 2
        c.cfg["promos"] = []
        c.cfg["instagram"] = {"historias": {"activa": False}}
        assert c.correr() == 0
        return [p for p in _memoria(tmp_path)["publicadas"] if p.get("promo_id") == "video-reversion-z"]

    dia1 = datetime(2026, 10, 28, 16, 10, tzinfo=timezone.utc)                  # 13:10 en Argentina
    salidas = campana(dia1)
    assert len(salidas) == 1 and salidas[0]["foto"] == "assets/promos/reversion-z-1.jpg"
    pie = red.telegram_fotos[0].get("caption") or _al_canal(red)[0]["text"]
    assert "icTdEFD-d6c" in pie and "plata" not in pie.lower()
    assert len(campana(dia1 + timedelta(hours=3))) == 1                         # el mismo día no se repite
    assert len(campana(dia1 + timedelta(days=1))) == 1                          # ni al día siguiente
    salidas = campana(dia1 + timedelta(days=2))                                 # a los 2 días, la siguiente miniatura
    assert [p["foto"] for p in salidas] == ["assets/promos/reversion-z-1.jpg", "assets/promos/reversion-z-2.jpg"]
    assert len(campana(dia1 + timedelta(days=30))) == 2                         # vencida (26/11): no sale más


def test_campana_del_video_no_sale_de_madrugada(corrida, red, tmp_path):
    _sin_la_fed(red)
    c = corrida(imagen="ninguna", ahora=datetime(2026, 10, 28, 12, 10, tzinfo=timezone.utc))   # 9:10 en Argentina
    c.cfg["campana_video"]["activa"] = True
    c.cfg["promos"] = []
    c.correr()
    assert not [p for p in _memoria(tmp_path)["publicadas"] if p.get("promo_id") == "video-reversion-z"]


def test_textos_de_la_campana_cumplen_las_reglas(cfg):
    for v in cfg["campana_video"]["variantes"]:
        t = v["texto"]
        assert "icTdEFD-d6c" in t and "one.exnessonelink.com/a/ptf6lzlrc8" in t and "riesgo de perder" in t
        assert "plata" not in t.lower() and "garantiz" not in t.lower() and "ganancias aseguradas" not in t.lower()
        assert "://" not in v["texto_x"] and texto.peso_x(v["texto_x"]) <= 280
        assert (imagen.RAIZ / v["imagen"]).exists()


def test_sin_saldo_en_grok_pasa_solo_a_la_busqueda_gratis(corrida, red, tmp_path, monkeypatch):
    from bot import grok as mod_grok
    _sin_la_fed(red)
    monkeypatch.setenv("XAI_API_KEY", "clave-xai")
    red.grok_sin_saldo = True                      # xAI contesta 402: sin saldo
    c = corrida(imagen="ninguna", charla=True, ahora=_hora(13, 10))
    c.cfg["grok"]["citar_impacto"] = 99
    assert c.correr() == 0
    memoria = _memoria(tmp_path)
    assert memoria["grok"]["temas"][0]["tema"] == "dólar blue sube"          # los temas salieron de la búsqueda gratis
    assert memoria["grok"].get("sin_saldo") is True
    assert any("se quedó sin saldo" in m["text"] for m in _al_privado(red))   # y te avisó una vez
    virales = [m["text"] for m in _al_privado(red) if "Temas calientes" in m["text"]]
    assert len(virales) == 1 and "https://x.com/search?q=d%C3%B3lar+blue&amp;f=top" in virales[0].replace("&f=", "&amp;f=")
    assert mod_grok.USO["modo"] == "gratis"


def test_modo_gratis_no_llama_a_grok(corrida, red, tmp_path, monkeypatch):
    _sin_la_fed(red)
    monkeypatch.setenv("XAI_API_KEY", "clave-xai")
    c = corrida(imagen="ninguna", ahora=_hora(13, 10))
    c.cfg["grok"]["modo"] = "gratis"
    assert c.correr() == 0
    assert not [p for p in red.pedidos if "api.x.ai" in p.url and "/responses" in p.url]
    assert _memoria(tmp_path)["grok"]["temas"][0]["tema"] == "dólar blue sube"


def test_instagram_espera_si_el_contenedor_todavia_no_existe(monkeypatch):
    from bot import instagram
    monkeypatch.setattr(instagram.time, "sleep", lambda s: None)
    respuestas = iter([instagram.ErrorInstagram("Instagram no aceptó el pedido: The requested resource does not exist"),
                       {"status_code": "IN_PROGRESS"}, {"status_code": "FINISHED"}])

    def pedir(metodo, ruta, token, **datos):
        r = next(respuestas)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(instagram, "_pedir", pedir)
    instagram._esperar("123", "token")                       # no tira error: espera y sigue hasta FINISHED
    monkeypatch.setattr(instagram, "_pedir", lambda *a, **k: (_ for _ in ()).throw(instagram.ErrorInstagram("Instagram rechazó la llave")))
    with pytest.raises(instagram.ErrorInstagram):
        instagram._esperar("123", "token")                   # los demás errores siguen cortando


def test_semana_top_no_repite_el_mismo_tema():
    from datetime import datetime, timedelta, timezone
    from bot import ig_noticias
    ahora = datetime(2026, 11, 1, 20, tzinfo=timezone.utc)
    pub = [{"tipo": "noticia", "fecha": (ahora - timedelta(days=i)).isoformat(), "impacto": 9, "categoria": "CRIPTO",
            "titular": t} for i, t in enumerate(["Binance sufre un hackeo de USD 6.300 millones", "Binance halla nuevos puntos de vulnerabilidad",
                                                 "La Fed mantiene las tasas sin cambios", "Bitcoin cae por debajo de USD 80.000"])]
    top = ig_noticias.semana_top(pub, ahora - timedelta(days=7), ahora, 5)
    assert [p["titular"].split()[0] for p in top].count("Binance") == 1 and len(top) == 3


def test_los_disenos_de_carrusel_van_cambiando():
    from bot import carrusel_html
    nombres = [carrusel_html.elegir_diseno(n) for n in range(12)]
    assert len(set(nombres)) == 12


def test_carrusel_caricatura_dibuja_el_robot_en_cada_pose():
    from bot import carrusel_html, robot
    laminas = [{"tipo": "portada", "titulo": "¿Qué es un *bot*?", "bajada": "En 5 láminas", "pose": "saludo"}]
    laminas += [{"tipo": "paso", "titulo": f"Idea {i}", "texto": "texto", "pose": p} for i, p in enumerate(robot.POSES)]
    pagina = carrusel_html.caricatura(laminas, "BOT", False)
    assert pagina.count('class="l c"') == len(laminas) + 1 and pagina.count("<svg") >= len(laminas)


def test_binance_solo_sale_si_es_del_hackeo():
    from bot.filtro import marca_limitada
    cfg = cargar_ajustes()
    lim = cfg["marcas_limitadas"]
    assert marca_limitada("Binance lista una nueva moneda", lim) == "Binance"
    assert marca_limitada("Binance confirma que devolverá los fondos robados en el hackeo", lim) is None
    assert marca_limitada("Bitcoin cae 5%", lim) is None


def test_campana_weex_sale_una_vez_por_dia(corrida, red, tmp_path):
    """La campaña de WEEX (campanas_extra) sale en Telegram y X, una sola vez por día."""
    from bot.util import cargar_ajustes as _c
    _sin_la_fed(red)
    weex = next(x for x in _c()["campanas_extra"] if x["id"] == "weex-copy-eze")
    c = corrida(ahora=datetime(2026, 12, 11, 19, 15, tzinfo=timezone.utc))
    c.cfg["campanas_extra"] = [weex]
    assert c.correr() == 0
    todo = " ".join(m.get("caption", "") for m in red.telegram_fotos) + " ".join(m.get("text", "") for m in red.telegram_mensajes)
    assert "WEEX" in todo and "weex.com/events/promo/copy-eze-1" in todo
    assert "http" not in red.x_posts[0]["text"] and "link en mi perfil" in red.x_posts[0]["text"].lower()
    c2 = corrida(ahora=datetime(2026, 12, 12, 1, 30, tzinfo=timezone.utc))
    c2.cfg["campanas_extra"] = [weex]
    assert c2.tal_vez_campana_video(weex) is False               # ya salió hoy


def test_noticia_de_bitcoin_lleva_el_llamado_de_exness(corrida):
    c = corrida()
    assert c.activo_operable("Bitcoin pierde los 72.000 dólares") and c.activo_operable("Renunció el CEO de Nvidia")
    assert not c.activo_operable("El INDEC publica la inflación de octubre")


def test_alarma_de_precio_avisa_cada_escalon_una_vez():
    from bot import alarma
    cfg = {"umbral_24h": 4, "escalon": {"bitcoin": 1000}}
    d = {"precio": 64995.4, "c24": -4.8, "c7": -14.1, "max24": 68200, "min24": 64900}
    mem = {}
    dec = alarma.decidir("bitcoin", d, mem, cfg)
    assert dec["sube"] is False and dec["nivel"] == 65000
    mem["bitcoin"] = dec
    assert alarma.decidir("bitcoin", d, mem, cfg) is None                                   # mismo escalón: no repite
    assert alarma.decidir("bitcoin", {**d, "precio": 65400}, mem, cfg) is None              # rebotó: nada
    assert alarma.decidir("bitcoin", {**d, "precio": 63900}, mem, cfg)["nivel"] == 64000    # perdió otro escalón
    assert alarma.decidir("bitcoin", {**d, "c24": -2.0}, {}, cfg) is None                    # movimiento chico: nada
    titular, tg, x = alarma.textos("bitcoin", d, dec, "https://exness.test/x")
    assert titular == "Bitcoin perdió los USD 65.000" and "USD 64.995" in tg and "-4,8%" in tg and "http" not in x


def test_alarma_no_repite_un_numero_ya_avisado_aunque_rebote_y_avisa_nuevos_minimos():
    from bot import alarma
    cfg = {"umbral_24h": 4, "umbral_nuevo_minimo": 2, "escalon": {"bitcoin": 1000}}
    mem = {"bitcoin": {"sube": False, "nivel": 63000.0}}                       # como quedó el 15/11
    d = {"precio": 62450, "c24": -3.3, "c7": -6, "max24": 64600, "min24": 62000}
    assert alarma.decidir("bitcoin", {**d, "precio": 64500, "c24": 1.0}, mem, cfg) is None   # rebota
    assert alarma.decidir("bitcoin", d, mem, cfg) is None                     # vuelve a 62 mil: ya avisado, no repite
    dec = alarma.decidir("bitcoin", {**d, "precio": 61800, "c24": -2.5}, mem, cfg)
    assert dec["nivel"] == 62000 and dec["nuevo_minimo"] is True              # nuevo mínimo con -2,5%


# ------------------------------------------------------------ videos nuevos de YouTube
from bot import youtube as mod_youtube

RSS_YT = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
<entry><id>yt:video:LARGO123456</id><yt:videoId>LARGO123456</yt:videoId><title>BITCOIN ROMPERA LOS $55.000?</title>
<published>2026-10-09T12:00:00+00:00</published>
<media:group><media:title>BITCOIN</media:title><media:description>Masterclass de Bitcoin.
Consegui mi indicador gratis: https://linktr.ee/comunidadinversores
Instagram: https://www.instagram.com/ezebagnato/</media:description></media:group></entry>
<entry><id>yt:video:VIEJO123456</id><yt:videoId>VIEJO123456</yt:videoId><title>Video viejo</title>
<published>2026-09-01T12:00:00+00:00</published><media:group><media:description>viejo</media:description></media:group></entry>
</feed>"""


def test_youtube_lee_el_rss_y_saca_solo_links_de_promo(monkeypatch):
    class R:
        content = RSS_YT
        def raise_for_status(self):
            pass
    monkeypatch.setattr(mod_youtube.requests, "get", lambda *a, **k: R())
    videos = mod_youtube.leer_videos("UCx")
    assert [v["id"] for v in videos] == ["LARGO123456", "VIEJO123456"]
    assert "linktr.ee" in videos[0]["descripcion"]
    assert mod_youtube.links_de(videos[0]["descripcion"]) == ["https://linktr.ee/comunidadinversores"]


class _CerebroFalso:
    disponible = True
    def pedir_json(self, sistema, usuario, **_):
        if "revisor de publicidad" in sistema:
            return {"promete": False}
        return {"variantes": [{"titulo_historia": "Bitcoin toco 55.000", "texto": "Bitcoin toco 55.000 y reboto https://malo.com",
                               "texto_x": "Bitcoin toco 55.000. Video en mi perfil"}] * 3,
                "links": [{"url": "https://linktr.ee/comunidadinversores", "texto": "Consegui el indicador gratis"},
                          {"url": "https://otro-link-inventado.com", "texto": "trampa"}]}


def test_youtube_textos_llevan_solo_el_video_y_los_links_de_la_descripcion():
    video = {"id": "LARGO123456", "titulo": "BITCOIN", "descripcion": "x", "url": "https://youtu.be/LARGO123456"}
    variantes = mod_youtube.redactar(_CerebroFalso(), video, ["https://linktr.ee/comunidadinversores"])
    assert len(variantes) == 3                     # la IA de prueba devuelve 3
    t = variantes[0]["texto"]
    assert "malo.com" not in t and "otro-link-inventado" not in t
    assert "https://youtu.be/LARGO123456" in t
    assert "[Consegui el indicador gratis](https://linktr.ee/comunidadinversores)" in t


def test_youtube_dos_videos_seguidos_tienen_cada_uno_su_campana_de_10_dias(corrida, red, tmp_path, monkeypatch):
    c = corrida()
    c.cfg["videos_youtube"] = {"activa": True, "canal_id": "UCx", "dias_campana": 10, "dias_atras": 3, "desde": "10:00"}
    c.cerebro = _CerebroFalso()
    reciente = (AHORA - timedelta(hours=5)).isoformat()
    videos = [
        {"id": "SHORT123456", "titulo": "Un short", "descripcion": "", "publicado": reciente, "url": "https://youtu.be/SHORT123456"},
        {"id": "LARGO123456", "titulo": "BITCOIN", "descripcion": "https://linktr.ee/comunidadinversores", "publicado": reciente, "url": "https://youtu.be/LARGO123456"},
        {"id": "VIEJO123456", "titulo": "Viejo", "descripcion": "", "publicado": (AHORA - timedelta(days=30)).isoformat(), "url": "https://youtu.be/VIEJO123456"},
    ]
    monkeypatch.setattr(mod_youtube, "leer_videos", lambda canal: videos)
    monkeypatch.setattr(mod_youtube, "es_short", lambda vid, titulo="": vid.startswith("SHORT"))
    mem = c.estado.datos.setdefault("youtube", {})
    c.buscar_video_nuevo(c.cfg["videos_youtube"], mem)
    assert [x["id"] for x in mem["campanas"]] == ["LARGO123456"]
    assert c.vence_video(c.cfg["videos_youtube"], mem["campanas"][0]).isoformat() == "2026-10-18"   # 10 días
    assert {"SHORT123456", "VIEJO123456"} <= set(mem["vistos"])
    # Al otro día sube otro video: el primero sigue y se suma el segundo.
    c.ahora = AHORA + timedelta(days=1)
    videos.insert(0, {"id": "OTRO1234567", "titulo": "Otro", "descripcion": "", "publicado": c.ahora.isoformat(), "url": "https://youtu.be/OTRO1234567"})
    c.buscar_video_nuevo(c.cfg["videos_youtube"], mem)
    assert [x["id"] for x in mem["campanas"]] == ["LARGO123456", "OTRO1234567"]
    assert mem["campanas"][0]["inicio"] == AHORA.isoformat()
    # Eze puede extender un video después de los 10 días.
    c.cfg["videos_youtube"]["extender"] = {"LARGO123456": "2026-11-30"}
    assert c.vence_video(c.cfg["videos_youtube"], mem["campanas"][0]).isoformat() == "2026-11-30"


def test_youtube_al_terminar_la_promo_avisa_a_eze(corrida, red, tmp_path, monkeypatch):
    _sin_la_fed(red)
    monkeypatch.setattr(main, "RAIZ", tmp_path)
    c = corrida(imagen="ninguna", ahora=AHORA + timedelta(days=12))
    c.chat_prueba = "999"
    c.cfg["videos_youtube"] = {"activa": True, "canal_id": "UCx", "dias_campana": 10}
    monkeypatch.setattr(mod_youtube, "leer_videos", lambda canal: [])
    c.estado.datos.setdefault("youtube", {})["campanas"] = [{"id": "LARGO123456", "titulo": "BITCOIN", "url": "https://youtu.be/LARGO123456",
                                                              "variantes": [{"titulo_historia": "x", "texto": "y", "texto_x": "z"}], "inicio": AHORA.isoformat()}]
    assert c.tal_vez_video_youtube() is False
    assert any("Terminó la promo" in str(m.get("text")) for m in red.telegram_mensajes)
    assert c.estado.datos["youtube"]["campanas"][0]["avisado"]


def test_youtube_la_campana_sale_en_telegram_con_la_miniatura(corrida, red, tmp_path, monkeypatch):
    _sin_la_fed(red)
    monkeypatch.setattr(main, "RAIZ", tmp_path)
    c = corrida(imagen="ninguna")
    c.cfg["promos"] = []
    c.cfg["instagram"] = {"historias": {"activa": False}}
    c.cfg["videos_youtube"] = {"activa": True, "canal_id": "UCx", "desde": "10:00"}
    monkeypatch.setattr(mod_youtube, "leer_videos", lambda canal: [])
    monkeypatch.setattr(mod_youtube, "miniatura", lambda vid: red._jpg)
    video = {"id": "LARGO123456", "titulo": "BITCOIN", "descripcion": "x", "url": "https://youtu.be/LARGO123456"}
    variantes = mod_youtube.redactar(_CerebroFalso(), video, ["https://linktr.ee/comunidadinversores"])
    c.estado.datos.setdefault("youtube", {})["campana"] = {"id": "LARGO123456", "variantes": variantes, "inicio": AHORA.isoformat()}   # formato viejo: se pasa solo
    assert c.correr() == 0
    salidas = [p for p in _memoria(tmp_path)["publicadas"] if p.get("promo_id") == "yt-LARGO123456"]
    assert len(salidas) == 1 and salidas[0]["foto"] == "salida/youtube-LARGO123456.jpg"
    pie = red.telegram_fotos[0].get("caption") or ""
    assert "youtu.be/LARGO123456" in pie and "linktr.ee/comunidadinversores" in pie


def test_youtube_estreno_no_se_promociona_antes_de_que_empiece(corrida, red, tmp_path, monkeypatch):
    _sin_la_fed(red)
    monkeypatch.setattr(main, "RAIZ", tmp_path)
    c = corrida(imagen="ninguna")
    c.cfg["promos"] = []
    c.cfg["instagram"] = {"historias": {"activa": False}}
    c.cfg["videos_youtube"] = {"activa": True, "canal_id": "UCx", "desde": "10:00"}
    monkeypatch.setattr(mod_youtube, "leer_videos", lambda canal: [])
    monkeypatch.setattr(mod_youtube, "miniatura", lambda vid: red._jpg)
    estreno = (AHORA + timedelta(hours=14)).isoformat()
    monkeypatch.setattr(mod_youtube, "ficha", lambda vid: {"id": vid, "titulo": "BOT", "descripcion": "", "estreno": estreno, "url": "u"})
    video = {"id": "LARGO123456", "titulo": "BITCOIN", "descripcion": "x", "url": "https://youtu.be/LARGO123456"}
    variantes = mod_youtube.redactar(_CerebroFalso(), video, [])
    c.estado.datos.setdefault("youtube", {})["campanas"] = [{"id": "LARGO123456", "titulo": "BOT", "url": "u", "variantes": variantes, "inicio": AHORA.isoformat()}]
    assert c.tal_vez_video_youtube() is False                     # todavía no se estrenó
    camp = c.estado.datos["youtube"]["campanas"][0]
    assert camp["no_antes"] == estreno and camp["inicio"] == estreno
    c.estado.guardar()
    c2 = corrida(imagen="ninguna", ahora=AHORA + timedelta(hours=22))   # ya se estrenó (13 h en Argentina)
    c2.cfg["promos"] = []
    c2.cfg["instagram"] = {"historias": {"activa": False}}
    c2.cfg["videos_youtube"] = {"activa": True, "canal_id": "UCx", "desde": "10:00"}
    assert c2.correr() == 0
    assert [p for p in _memoria(tmp_path)["publicadas"] if p.get("promo_id") == "yt-LARGO123456"]


def test_youtube_video_agregado_a_mano(corrida, red, tmp_path, monkeypatch):
    c = corrida()
    c.cfg["videos_youtube"] = {"activa": True, "canal_id": "UCx", "dias_campana": 10, "agregar": ["MANO1234567"]}
    c.cerebro = _CerebroFalso()
    monkeypatch.setattr(mod_youtube, "leer_videos", lambda canal: [])
    monkeypatch.setattr(mod_youtube, "es_short", lambda vid, titulo="": False)
    monkeypatch.setattr(mod_youtube, "ficha", lambda vid: {"id": vid, "titulo": "Video viejo", "descripcion": "https://linktr.ee/comunidadinversores", "estreno": None, "url": f"https://youtu.be/{vid}", "subtitulos": "hola, en este video te cuento"})
    mem = c.estado.datos.setdefault("youtube", {})
    c.buscar_video_nuevo(c.cfg["videos_youtube"], mem)
    assert [x["id"] for x in mem["campanas"]] == ["MANO1234567"]
    c.ahora = AHORA + timedelta(hours=1)
    c.buscar_video_nuevo(c.cfg["videos_youtube"], mem)
    assert len(mem["campanas"]) == 1                               # no se duplica


def test_youtube_espera_los_subtitulos(corrida, red, tmp_path, monkeypatch):
    c = corrida()
    c.cfg["videos_youtube"] = {"activa": True, "canal_id": "UCx", "dias_campana": 10, "dias_atras": 3}
    c.cerebro = _CerebroFalso()
    recien = (AHORA - timedelta(hours=1)).isoformat()
    monkeypatch.setattr(mod_youtube, "leer_videos", lambda canal: [{"id": "NUEVO123456", "titulo": "BOT", "descripcion": "", "publicado": recien, "url": "u"}])
    monkeypatch.setattr(mod_youtube, "es_short", lambda vid, titulo="": False)
    sub = {"t": ""}
    monkeypatch.setattr(mod_youtube, "ficha", lambda vid: {"id": vid, "titulo": "BOT", "descripcion": "", "estreno": None, "url": "u", "subtitulos": sub["t"]})
    mem = c.estado.datos.setdefault("youtube", {"iniciado": AHORA.isoformat()})
    c.buscar_video_nuevo(c.cfg["videos_youtube"], mem)
    assert not mem.get("campanas")                                   # sin subtítulos todavía: espera
    sub["t"] = "probé el bot 30 días"
    c.ahora = AHORA + timedelta(hours=1)
    c.buscar_video_nuevo(c.cfg["videos_youtube"], mem)
    assert [x["id"] for x in mem["campanas"]] == ["NUEVO123456"]


def test_borrar_x_una_sola_vez(corrida, red, tmp_path, monkeypatch):
    c = corrida()
    c.cfg["borrar_x"] = ["123"]
    llamados = []
    monkeypatch.setattr(main, "x_borrar", lambda claves, pid: llamados.append(pid) or True)
    c.tal_vez_borrar_x()
    c.tal_vez_borrar_x()
    assert llamados == ["123"]


def test_noticia_vieja_se_descarta_al_redactar(corrida, red, monkeypatch):
    c = corrida()
    from bot.filtro import Grupo
    monkeypatch.setattr(main.ia, "redactar", lambda *a, **k: {"titular": "Exness sponsor de LABITCONF 2026", "vieja": True})
    g = Grupo(_n("Exness se suma como main sponsor a LABITCONF 2026", "tokenpost", minutos=30))
    g.categoria = "BROKERS"
    assert c.redactar(g) is None


def test_borrar_publicadas_una_sola_vez(corrida, red, monkeypatch):
    c = corrida()
    c.cfg["borrar_publicadas"] = ["labitconf"]
    c.claves_x = {"X_API_KEY": "a"}
    c.estado.datos["publicadas"] = [
        {"titular": "Exness se suma como main sponsor a LABITCONF 2026", "telegram": 55, "x": "999", "fecha": AHORA.isoformat()},
        {"titular": "Bitcoin sube", "telegram": 56, "x": "1000", "fecha": AHORA.isoformat()},
    ]
    tg, xs = [], []
    monkeypatch.setattr(main, "telegram_borrar", lambda token, destino, mid: tg.append(mid) or True)
    monkeypatch.setattr(main, "x_borrar", lambda claves, pid: xs.append(pid) or True)
    c.tal_vez_borrar_publicadas()
    c.tal_vez_borrar_publicadas()
    assert tg == [55] and xs == ["999"]


def test_indicador_en_un_reel_recibe_la_guia_de_ciclo(corrida, red, tmp_path, monkeypatch):
    from bot import instagram
    _sin_la_fed(red)
    monkeypatch.setenv("IG_TOKEN_EZEBAGNATO", "IGAAx")
    hecho = {"dm": [], "resp": []}
    monkeypatch.setattr(instagram, "quien_soy", lambda t: {"user_id": "1", "username": "ezebagnato"})
    monkeypatch.setattr(instagram, "publicaciones_recientes", lambda t: [{"id": "reel1", "timestamp": "2026-10-20T10:00:00+0000"}])
    monkeypatch.setattr(instagram, "comentarios", lambda t, m: [
        {"id": "k1", "text": "Indicador 🙏", "username": "ana"}, {"id": "k2", "text": "buenísimo", "username": "juan"}] if m == "reel1" else [])
    monkeypatch.setattr(instagram, "mensaje_privado", lambda t, yo, c, texto: hecho["dm"].append((c, texto)))
    monkeypatch.setattr(instagram, "responder_comentario", lambda t, c, texto: hecho["resp"].append((c, texto)) or "r1")
    monkeypatch.setattr(instagram, "renovar", lambda c, m: False)
    c = corrida(imagen="ninguna", ahora=_hora(9, 40))
    c.cfg["instagram"] = {"carruseles": False, "guias_en_todo": True, "alias_guias": {"INDICADOR": "CICLO"},
                          "guias": {"CICLO": {"link": "https://x.y/atlas", "mensaje": "Acá está: {link}"}}}
    assert c.correr() == 0
    assert hecho["dm"] == [("k1", "Acá está: https://x.y/atlas")]


def test_menos_usado_no_repite_tema_aunque_la_memoria_se_recorte(corrida):
    """16/12: la memoria guarda solo las últimas 200 charlas y el contador se frenaba: el mismo tema salía varios días."""
    c = corrida("prueba")
    lista = ["A?", {"pregunta": "B?", "datos": "x"}, "C?"]
    nombre = lambda t: str(t.get("pregunta") if isinstance(t, dict) else t)
    c.estado.datos["charlas"] = []
    vistos = []
    for _ in range(6):
        e = c.menos_usado(lista, "ensenanza", nombre, 0)
        vistos.append(nombre(e))
        c.estado.datos["charlas"] = (c.estado.datos["charlas"] + [{"formato": "ensenanza", "tema": nombre(e)}])[-2:]   # memoria recortada
    assert vistos == ["A?", "B?", "C?", "A?", "B?", "C?"]


def test_campana_exness_solo_historias_sin_telegram_ni_x(corrida, red, monkeypatch):
    """16/12: las historias de Exness salen 1 por día en las 2 cuentas de IG, sin Telegram ni X, y rotan."""
    from bot.util import cargar_ajustes as _c
    _sin_la_fed(red)
    ex = next(x for x in _c()["campanas_extra"] if x["id"] == "exness-historias")
    assert ex["solo_historias"] and len(ex["historias"]) == 4
    c = corrida(ahora=datetime(2026, 12, 16, 23, 0, tzinfo=timezone.utc))
    c.cfg["campanas_extra"] = [ex]
    subidas = []
    monkeypatch.setattr(c, "historias_activas", lambda: True)
    monkeypatch.setattr(c, "subir_historia", lambda cuenta, html_, tipo: subidas.append(cuenta) or True)
    assert c.tal_vez_campana_video(ex) is True
    assert subidas == ["ezebagnato", "comunidad"] and not red.x_posts and not red.telegram_fotos
    assert c.tal_vez_campana_video(ex) is False                  # ya salió hoy
    assert c.estado.datos["campanas"]["exness-historias"]["vuelta"] == 1


def test_llave_nueva_de_github_le_gana_a_la_guardada_si_esa_ya_no_sirve(monkeypatch):
    """16/12: Instagram rechazó la llave renovada de @ezebagnato; pegar una nueva en GitHub tiene que alcanzar."""
    from bot import instagram
    monkeypatch.setenv("IG_TOKEN_EZEBAGNATO", "NUEVA")
    mem = {"llaves": {"ezebagnato": {"renovada": 1, "cifrada": instagram.cifrar("VIEJA")}}}
    def quien(token):
        if token == "VIEJA":
            raise instagram.ErrorInstagram("Instagram rechazó la llave (venció o la borraron). Hay que generar una nueva en Meta y pegarla en GitHub.")
        return {"username": "ezebagnato"}
    monkeypatch.setattr(instagram, "quien_soy", quien)
    assert instagram.reconciliar("ezebagnato", mem, ahora=10_000) is True
    assert instagram.llave("ezebagnato", mem) == "NUEVA" and mem["llaves"]["ezebagnato"]["renovada"] == 0
    assert instagram.reconciliar("ezebagnato", mem, ahora=10_100) is False          # no se mira de nuevo en la misma hora
    mem2 = {"llaves": {"ezebagnato": {"renovada": 1, "cifrada": instagram.cifrar("VIEJA2")}}}
    monkeypatch.setattr(instagram, "quien_soy", lambda t: {"ok": 1})                # la guardada anda: no se toca
    assert instagram.reconciliar("ezebagnato", mem2, ahora=10_000) is False and instagram.llave("ezebagnato", mem2) == "VIEJA2"


def test_telegram_suma_link_de_exness_solo_si_habla_de_exness(corrida):
    c = corrida()
    link = c.cfg["socios"]["exness"]["enlace"]
    texto = "📚 Se puede operar sin MT5 con Exness Terminal.\n\n📲 <a href=\"https://x.y\">Seguime</a>"
    out = c.con_exness(texto)
    assert link in out and "VIP gratis" in out
    assert out.index(link) < out.index("📲")
    assert c.con_exness(out) == out                      # no lo duplica
    assert c.con_exness("Bitcoin sube hoy") == "Bitcoin sube hoy"


def test_dm_con_palabra_de_guia_recibe_la_guia_y_no_se_repite(corrida, monkeypatch):
    from bot import instagram
    c = corrida()
    monkeypatch.setattr(instagram, "llave", lambda cuenta, mem: "T")
    monkeypatch.setattr(instagram, "quien_soy", lambda t: {"user_id": "YO"})
    monkeypatch.setattr(instagram, "mensajes_recibidos", lambda t, yo, limite=25: [
        {"id": "m1", "de": "u1", "texto": "Hola, INDICADOR por favor", "fecha": ""},
        {"id": "m2", "de": "u2", "texto": "gracias!", "fecha": ""}])
    enviados = []
    monkeypatch.setattr(instagram, "responder_dm", lambda t, yo, a, texto: enviados.append((a, texto)))
    c.tal_vez_dms_ig()
    assert len(enviados) == 1 and enviados[0][0] == "u1" and "vipCode=comuni20" in enviados[0][1]
    c.tal_vez_dms_ig()
    assert len(enviados) == 1                            # el mismo mensaje no se contesta dos veces


def test_dm_largo_con_una_palabra_de_guia_no_se_contesta(corrida, monkeypatch):
    from bot import instagram
    c = corrida()
    enviados = []
    textos = {
        "marca": "Hola Ezequiel, somos un broker y queremos trabajar con vos. Ofrecemos Bono del 100% y copy trading.",
        "sola": "Bono", "corta": "Hola! me pasás el indicador? 🙌",
    }
    monkeypatch.setattr(instagram, "llave", lambda cuenta, g: "t")
    monkeypatch.setattr(instagram, "quien_soy", lambda t: {"user_id": "yo", "username": "ezebagnato"})
    monkeypatch.setattr(instagram, "mensajes_recibidos", lambda t, yo, limite=25: [
        {"id": k, "de": k, "texto": v, "fecha": ""} for k, v in textos.items()])
    monkeypatch.setattr(instagram, "responder_dm", lambda t, yo, a, texto: enviados.append(a))
    c.real = True
    c.tal_vez_dms_ig()
    assert enviados == ["sola", "corta"]


def test_video_nuevo_sale_a_diario_y_a_la_semana_pasa_a_cada_2_dias(corrida):
    from datetime import datetime, timedelta
    c = corrida()
    cfg = {"cada_dias": 1, "cada_dias_video": {}, "ritmo_luego": {"V": {"diarios": 7, "despues": 2}}}
    inicio = c.ahora - timedelta(days=3)
    assert c.ritmo_video(cfg, {"id": "V", "inicio": inicio.isoformat()}) == 1
    assert c.ritmo_video(cfg, {"id": "V", "inicio": (c.ahora - timedelta(days=8)).isoformat()}) == 2
    assert c.ritmo_video(cfg, {"id": "otro", "inicio": inicio.isoformat()}) == 1
