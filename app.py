# -*- coding: utf-8 -*-
import os
import re
import time
import json
from collections import defaultdict

from flask import Flask, request, jsonify
import telebot

# ==================== CONFIGURAÇÃO (variáveis no Render) ====================
# No Render: Environment → Environment Variables → adicione TOKEN e ADMIN_ID.
# Se não usar variável, cole o token direto na string abaixo.
TOKEN = os.environ.get("TOKEN", "COLE_SEU_TOKEN_AQUI")
ADMIN_ID = int(os.environ.get("ADMIN_ID", "1209246827"))

GRUPOS = {
    "G1": -1005755216390,
    "G2": -1005891880099,
    "G3": -1003716016217,
    "G4": -1004296572882,
    "G5": -1003900931422,
    "G6": -1004470755648,
    "G7": -1004315551620,
    "G8": -1004321337949,
    "G9": -1003847199157,
    "G10": -1004345118646,
}

MODO_DEBUG = True
SILENCIAR_AUTOMATICO = False
INTERVALO_RELATORIO = 20  # segundos entre relatórios automáticos ao admin
# ============================================================================

if "COLE_SEU" in TOKEN:
    print("AVISO: defina a variável de ambiente TOKEN no Render antes de usar!")

bot = telebot.TeleBot(TOKEN, threaded=False)
app = Flask(__name__)

ARQUIVO_DADOS = "dados_bot.json"
estat_grupos = defaultdict(lambda: {"greens": 0, "reds": 0, "ultima_pct": 0.0})
estat_mercados = defaultdict(lambda: {"greens": 0, "reds": 0, "gols": []})
melhor_grupo_atual = None
ultima_analise = 0
ULTIMO_RELATORIO = 0


def carregar_dados():
    if not os.path.exists(ARQUIVO_DADOS):
        return
    try:
        with open(ARQUIVO_DADOS, "r", encoding="utf-8") as f:
            dados = json.load(f)
        for nome, valor in dados.get("grupos", {}).items():
            estat_grupos[nome].update(valor)
        for nome, valor in dados.get("mercados", {}).items():
            estat_mercados[nome].update(valor)
        print("📁 Dados anteriores carregados.")
    except Exception as e:
        print("Aviso: não foi possível carregar os dados:", e)


def salvar_dados():
    try:
        with open(ARQUIVO_DADOS, "w", encoding="utf-8") as f:
            json.dump(
                {"grupos": dict(estat_grupos), "mercados": dict(estat_mercados)},
                f,
                ensure_ascii=False,
            )
    except Exception as e:
        print("Aviso ao salvar os dados:", e)


def calcular_percentual(greens, reds):
    total = greens + reds
    return (greens / total * 100) if total > 0 else 0.0


def extrair_placar(texto):
    padroes = [
        r"Resultado FT.{0,40}?(\d{1,2})\s*[-xX–-]\s*(\d{1,2})",
        r"[✅❌].{0,40}?(\d{1,2})\s*[-xX–-]\s*(\d{1,2})",
        r"(\d{1,2})\s*[-xX–-]\s*(\d{1,2})",
    ]
    for padrao in padroes:
        m = re.search(padrao, texto, re.IGNORECASE)
        if m:
            try:
                gols_casa = int(m.group(1))
                gols_fora = int(m.group(2))
                if gols_casa <= 15 and gols_fora <= 15:
                    return gols_casa, gols_fora
            except ValueError:
                continue
    return None, None


def identificar_mercado(texto):
    t = texto.lower()
    m = re.search(r"over\s*(\d+(?:\.\d+)?)", t)
    if m:
        return f"Over {m.group(1)}"
    m = re.search(r"under\s*(\d+(?:\.\d+)?)", t)
    if m:
        return f"Under {m.group(1)}"
    if "ambos marcam sim" in t:
        return "Ambos Marcam Sim"
    if "ambos marcam" in t and ("não" in t or "nao" in t):
        return "Ambos Marcam Não"
    if "ambos marcam" in t:
        return "Ambos Marcam"
    if "empate" in t:
        return "Empate"
    if "casa" in t or "mandante" in t:
        return "Casa Ganha"
    if "fora" in t or "visitante" in t:
        return "Fora Ganha"
    return "Resultado final"


def eh_green(texto):
    return "✅" in texto or bool(re.search(r"\bgreen\b", texto, re.IGNORECASE))


def eh_red(texto):
    return "❌" in texto or bool(re.search(r"\bred\b", texto, re.IGNORECASE))


def extrair_percentual(texto):
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*%\s*de\s*acerto", texto, re.IGNORECASE)
    if not m:
        return None
    return float(m.group(1).replace(",", "."))


def determinar_faixa_gols(total_gols):
    if total_gols is None:
        return "sem placar"
    if total_gols <= 2:
        return "0-2 gols"
    if total_gols == 3:
        return "3 gols"
    if total_gols == 4:
        return "4 gols"
    return "5+ gols"


def analisar_mensagem(mensagem, grupo_nome):
    texto = mensagem.text or ""
    deu_green = eh_green(texto)
    deu_red = eh_red(texto)

    if not deu_green and not deu_red:
        return None

    gols_casa, gols_fora = extrair_placar(texto)
    tem_placar = gols_casa is not None
    total_gols = (gols_casa + gols_fora) if tem_placar else None
    faixa = determinar_faixa_gols(total_gols)
    mercado = identificar_mercado(texto)
    pct = extrair_percentual(texto)

    if pct is not None:
        estat_grupos[grupo_nome]["ultima_pct"] = pct

    chave = f"{mercado} ({faixa})"
    if deu_green:
        estat_grupos[grupo_nome]["greens"] += 1
        estat_mercados[chave]["greens"] += 1
        if total_gols is not None:
            estat_mercados[chave]["gols"].append(total_gols)
    elif deu_red:
        estat_grupos[grupo_nome]["reds"] += 1
        estat_mercados[chave]["reds"] += 1
        if total_gols is not None:
            estat_mercados[chave]["gols"].append(total_gols)

    salvar_dados()
    return {
        "grupo": grupo_nome,
        "mercado": mercado,
        "total_gols": total_gols,
        "faixa": faixa,
        "resultado": "GREEN ✅" if deu_green else "RED ❌",
    }


def encontrar_melhor_grupo():
    melhor_nome, melhor_pct = None, 0.0
    for nome, dados in estat_grupos.items():
        total = dados["greens"] + dados["reds"]
        if total == 0:
            continue
        pct = dados["ultima_pct"] if dados["ultima_pct"] > 0 else calcular_percentual(
            dados["greens"], dados["reds"]
        )
        if pct > melhor_pct:
            melhor_pct, melhor_nome = pct, nome
    return melhor_nome, melhor_pct


def encontrar_melhor_mercado():
    melhor_nome, melhor_pct = None, 0.0
    for nome, dados in estat_mercados.items():
        total = dados["greens"] + dados["reds"]
        pct = calcular_percentual(dados["greens"], dados["reds"])
        if total >= 3 and pct > melhor_pct:
            melhor_pct, melhor_nome = pct, nome
    return melhor_nome, melhor_pct


def ranking_grupos():
    lista = []
    for nome, dados in estat_grupos.items():
        total = dados["greens"] + dados["reds"]
        if total == 0:
            continue
        pct = (
            dados["ultima_pct"]
            if dados["ultima_pct"] > 0
            else calcular_percentual(dados["greens"], dados["reds"])
        )
        lista.append((pct, nome, dados["greens"], dados["reds"]))
    lista.sort(reverse=True)
    return lista


def ranking_mercados():
    lista = []
    for nome, dados in estat_mercados.items():
        total = dados["greens"] + dados["reds"]
        pct = calcular_percentual(dados["greens"], dados["reds"])
        lista.append((pct, nome, dados["greens"], dados["reds"], total))
    lista.sort(reverse=True)
    return lista


def relatorio_admin():
    ranking = ranking_grupos()
    if not ranking:
        return "📊 Ainda sem resultados. Aguardando greens/reds nos grupos..."

    linhas = ["📊 === RELATÓRIO AUTOMÁTICO ==="]
    melhor_pct, melhor_nome, g, r = ranking[0]
    linhas.append(f"\n🏆 MELHOR GRUPO AGORA: {melhor_nome}")
    linhas.append(f"📈 Assertividade: {melhor_pct:.2f}%  (G:{g} R:{r})")

    if len(ranking) > 1:
        linhas.append("\n📋 OUTROS GRUPOS:")
        for pct, nome, g, r in ranking[1:]:
            linhas.append(f"• {nome}: {pct:.2f}%  (G:{g} R:{r})")

    mercados = ranking_mercados()
    if mercados:
        linhas.append("\n🎯 MELHORES MERCADOS:")
        for pct, nome, g, r, total in mercados[:3]:
            linhas.append(f"🔥 {nome} — {pct:.2f}%  (G:{g} R:{r} | {total} jogos)")

    total_g = sum(d["greens"] for d in estat_grupos.values())
    total_r = sum(d["reds"] for d in estat_grupos.values())
    linhas.append(f"\n⚽ TOTAL GERAL: G:{total_g}  R:{total_r}")
    return "\n".join(linhas)


def enviar_relatorio_automatico():
    global ULTIMO_RELATORIO
    agora = time.time()
    if agora - ULTIMO_RELATORIO < INTERVALO_RELATORIO:
        return
    ULTIMO_RELATORIO = agora
    try:
        bot.send_message(ADMIN_ID, relatorio_admin())
    except Exception as e:
        print("Erro ao enviar relatório automático:", e)


def montar_mensagem_destaque(grupo, pct_grupo, mercado, pct_mercado):
    if mercado:
        linha_mercado = f"🔥 {mercado} — {pct_mercado:.2f}% de acerto!"
    else:
        linha_mercado = "🔥 Aguardando mais resultados para apontar o mercado..."
    status_grupos = (
        "🔒 Os demais grupos estão silenciados temporariamente.\n"
        if SILENCIAR_AUTOMATICO
        else "👀 Os demais grupos estão sendo acompanhados em tempo real.\n"
    )
    return (
        "⚠️ 🔔 — DESTAQUE ATUALIZADO — 🔔 ⚠️\n\n"
        f"🏆 MELHOR GRUPO AGORA: {grupo}\n"
        f"📈 Assertividade: {pct_grupo:.2f}%\n\n"
        f"🎯 MERCADO EM ALTA:\n"
        f"{linha_mercado}\n\n"
        f"{status_grupos}"
        "Fiquem ligados! Sempre monitorando todos os mercados! 🚀🔥"
    )


@bot.message_handler(commands=["start"])
def cmd_start(mensagem):
    bot.send_message(
        mensagem.chat.id,
        "🤖 Supervisor online! Modo automático ligado.\n\n"
        "📊 A cada green/red novo (mensagem nova ou editada), "
        "você recebe aqui o melhor grupo e os melhores mercados.\n\n"
        "/estatisticas — relatório completo agora\n"
        "/destaque — melhor grupo e mercado no momento",
    )


@bot.message_handler(commands=["estatisticas"])
def cmd_estatisticas(mensagem):
    if mensagem.from_user.id != ADMIN_ID:
        return
    bot.send_message(mensagem.chat.id, relatorio_admin())


@bot.message_handler(commands=["destaque"])
def cmd_destaque(mensagem):
    melhor_grupo, pct_grupo = encontrar_melhor_grupo()
    melhor_mercado, pct_mercado = encontrar_melhor_mercado()

    if melhor_grupo:
        bot.send_message(
            mensagem.chat.id,
            montar_mensagem_destaque(
                melhor_grupo, pct_grupo, melhor_mercado, pct_mercado
            ),
        )
    else:
        bot.send_message(
            mensagem.chat.id,
            "Ainda sem dados suficientes. Aguarde os resultados chegarem!",
        )


def processar_mensagem(mensagem):
    global melhor_grupo_atual, ultima_analise

    grupo_nome = next(
        (nome for nome, gid in GRUPOS.items() if mensagem.chat.id == gid), None
    )
    if not grupo_nome:
        return

    eh_edicao = getattr(mensagem, "edit_date", None) is not None
    if MODO_DEBUG:
        texto_bruto = mensagem.text or ""
        origem = "EDIÇÃO" if eh_edicao else "NOVA"
        if texto_bruto:
            print(f"[{grupo_nome}] ({origem}) {texto_bruto[:180]!r}")
        else:
            print(
                f"[{grupo_nome}] ({origem}) sem texto "
                f"(tipo={mensagem.content_type})"
            )

    dados = analisar_mensagem(mensagem, grupo_nome)
    if not dados:
        return

    enviar_relatorio_automatico()

    agora = time.time()
    if agora - ultima_analise > 300:
        ultima_analise = agora
        melhor_grupo, pct_grupo = encontrar_melhor_grupo()
        melhor_mercado, pct_mercado = encontrar_melhor_mercado()

        if melhor_grupo and melhor_grupo != melhor_grupo_atual:
            texto = montar_mensagem_destaque(
                melhor_grupo, pct_grupo, melhor_mercado, pct_mercado
            )
            gid_melhor = GRUPOS[melhor_grupo]
            try:
                bot.send_message(gid_melhor, texto)
            except Exception as e:
                print("Erro ao avisar destaque:", e)
            melhor_grupo_atual = melhor_grupo


@bot.message_handler(func=lambda m: True)
def escutar_mensagens(mensagem):
    processar_mensagem(mensagem)


@bot.edited_message_handler(func=lambda m: True)
def escutar_edicoes(mensagem):
    processar_mensagem(mensagem)


# ==================== WEBHOOK (Render) ====================

@app.route("/", methods=["GET"])
def health():
    return jsonify({"ok": True, "servico": "bot no ar"})


@app.route("/set_webhook", methods=["GET"])
def set_webhook():
    host = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
    if not host or "COLE_SEU" in TOKEN:
        return jsonify({"erro": "HOST ou TOKEN ausente"}), 500
    url = f"https://{host}/{TOKEN}"
    bot.remove_webhook()
    bot.set_webhook(url, drop_pending_updates=True)
    return jsonify({"webhook": url, "ok": True})


@app.route("/remove_webhook", methods=["GET"])
def remove_webhook():
    bot.remove_webhook()
    return jsonify({"removed": True})


@app.route(f"/{TOKEN}", methods=["POST"])
def telegram_webhook():
    dados = request.get_json(force=True, silent=True)
    if dados:
        try:
            update = telebot.types.Update.de_json(dados)
            bot.process_new_updates([update])
        except Exception as e:
            print("Erro ao processar update:", e)
    return jsonify({"ok": True})


carregar_dados()
print("🤖 Bot Supervisor (webhook) iniciando...")
print("📋 Grupos monitorados:", list(GRUPOS.keys()))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
