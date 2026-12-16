"""Las 4 historias (9:16) de Exness: cashback 20%, Reversión Z gratis, Terminal sin instalar y activos (BTC, oro, Nvidia, S&P).
Uso: python tools/historias_exness.py   -> escribe assets/promos/exness-h1..h4.jpg"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bot import carrusel_html as ch, historias
from bot.carrusel_html import e, resaltar, _datos
from bot.robot import svg
from bot.util import RAIZ

AVISO = "Operar con apalancamiento implica riesgo de perder tu capital. Resultados pasados no garantizan resultados futuros."
HISTORIAS = [
    {"id": "h1", "chip": "20% DE CASHBACK", "titulo": "Te devuelvo el *20%* de tus comisiones", "pose": "celular", "objeto": "usdt",
     "pasos": ["Abrí tu cuenta de Exness con mi link", "Operá como siempre", "Te devuelvo el 20% de lo que pagás"]},
    {"id": "h2", "chip": "BOT GRATIS", "titulo": "Mi bot *Reversión Z* es gratis", "pose": "festejo", "objeto": "grafico",
     "pasos": ["Abrí tu cuenta de Exness con mi link", "Descargás la licencia gratis", "Opera solo en MetaTrader 5"],
     "nota": "Prueba real en curso: por ahora va 8% abajo (resultado parcial). Lo muestro todo, salga como salga."},
    {"id": "h3", "chip": "SIN INSTALAR NADA", "titulo": "Operá desde el *celu*, sin MetaTrader", "pose": "celular", "objeto": "grafico",
     "pasos": ["Exness Terminal en el navegador o el celu", "Stop loss y take profit desde el gráfico", "Más 20% de cashback con mi link"]},
    {"id": "h4", "chip": "BTC · ORO · NVIDIA · S&P 500", "titulo": "Operá estos activos y recibí *20%* de vuelta", "pose": "lupa", "objeto": "grafico",
     "pasos": ["Abrí tu cuenta de Exness con mi link", "Operá Bitcoin, oro, Nvidia o el S&P 500", "Cashback del 20% en todas tus comisiones"]},
]


def html(h: dict) -> str:
    marca = (RAIZ / "assets" / "marcas" / "exness-texto.png").read_bytes()
    pasos = "".join(f'<div style="display:flex;align-items:center;gap:26px;margin:14px 0"><div style="flex:none;width:78px;height:78px;border-radius:50%;'
                    f'background:#FFE600;border:5px solid #111;font-family:Luck;font-size:50px;display:flex;align-items:center;justify-content:center;padding-top:6px">{i}</div>'
                    f'<div style="font-family:Archivo;font-weight:800;font-size:44px;line-height:1.12">{e(t)}</div></div>' for i, t in enumerate(h["pasos"], 1))
    nota = (f'<div style="font-family:Archivo;font-weight:700;font-size:31px;line-height:1.2;text-align:center;margin-top:22px;max-width:900px">{e(h["nota"])}</div>' if h.get("nota") else "")
    cuerpo = (f'<section class="c" style="height:1920px;justify-content:center;padding:60px 60px">'
              f'<div class="chip" style="background:#FFE600;color:#111;border:5px solid #111;font-weight:800">{e(h["chip"])}</div>'
              f'<h1 style="font-size:104px;margin:6px 0 0">{resaltar(h["titulo"], "v")}</h1>'
              f'<div style="margin:18px 0 8px;height:520px;display:flex;align-items:center;justify-content:center">{svg(h["pose"], 520, h["objeto"])}</div>'
              f'<div class="tarjeta" style="width:940px;padding:26px 36px">{pasos}</div>'
              f'<div class="boton" style="width:880px;font-size:76px;padding:16px 0 8px">👆 LINK EN MI PERFIL</div>'
              f'<div class="sponsor"><span>Sponsor</span><img src="{_datos(marca, "image/png")}"></div>{nota}'
              f'<div style="font-family:Archivo;font-size:25px;color:#555;text-align:center;max-width:900px;margin-top:18px;line-height:1.2">{AVISO}</div></section>')
    return ch._pagina(cuerpo).replace("</style>", ch.CSS_CARICATURA + "</style>", 1)


if __name__ == "__main__":
    for h in HISTORIAS:
        destino = RAIZ / "assets" / "promos" / f"exness-{h['id']}.jpg"
        destino.write_bytes(historias.sacar_foto(html(h), 1080, 1920))
        print("listo", destino)
