# -*- coding: utf-8 -*-
import os
import re
import time
import json
from collections import defaultdict

from flask import Flask, request, jsonify
import telebot

# ==================== CONFIGURAÇÃO (variáveis no Render) ====================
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
INTERVALO_RELATORIO = 20  # segundos entre relatórios automáticos
UNIDADE = 1.0            # valor assumido por palpite, para o saldo em unidades
# ============================================================================

if "COLE_SEU" in TOKEN:
    print("AVISO: defina a variável de ambiente TOKEN no Render antes de usar!")

bot = telebot.TeleBot(TOKEN, threaded=False)
app = Flask(__name__)

ARQUIVO_DADOS = "dados_bot.json"


def dado_grupo():
    return {
        "greens": 0,
        "reds": 0,
        "lucro": 0.0,
        "odds": [],
        "jogos": [],
        "ultima_pct": 0.0,
        "entrada": None,
    }


def dado_mercado():
    return {
        "greens": 0,
        "reds": 0,
        "lucro": 0.0,
        "odds": [],
        "gols": [],
        "jogos": [],
    }


estat_grupos = defaultdict(dado_grupo)
estat_mercados = defaultdict(dado_mercado)
ultima_agenda = defaultdict(list)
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
                {
                    "grupos": {k: {**v, "jogos": v.get("jogos", [])[-8:]}
                               for k, v in estat_grupos.items()},
                    "mercados": {k: {**v, "jogos": v.get("jogos", [])[-8:]}
                                 for k, v in estat_mercados.items()},
                },
                f,
                ensure_ascii=False,
            )
    except Exception as e:
        print("Aviso ao salvar os dados:", e)


def media(lista):
    lista = [x for x in lista if isinstance(x, (int, float))]
    return sum(lista) / len(lista) if lista else 0.0


def fmt_pct(p):
    return f"{p:.1f}%"


def fmt_saldo(v):
    s = f"{v:.2f}".replace(".", ",")
    return f"+{s}u" if v >= 0 else f"{s}u"


def calcular_percentual(greens, reds):
    total = greens + reds
    return (greens / total * 100) if total > 0 else 0.0


def extrair_odd(texto):
    m = re.search(r"@\s*(\d+(?:[.,]\d+)?)", texto, re.IGNORECASE)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", "."))
    except ValueError:
        return None


def extrair_hora(texto):
    m = re.search(r"\b([0-2]?\d:[0-5]\d)\b", texto)
    if m:
        return m.group(1)
    m = re.search(r"H:\s*([0-2]?\d(?:h[0-5]\d)?)", texto, re.IGNORECASE)
    return m.group(1) if m else None


def extrair_times(texto):
    pares = []
    for linha in texto.splitlines():
        if "x" not in linha.lower():
            continue
        m = re.search(
            r"([A-Za-zÀ-ú0-9&.]{2,24})\s+[xX]\s+([A-Za-zÀ-ú0-9&.]{2,24})",
            linha,
        )
        if not m:
            continue
        casa, fora = m.groups()
        if casa.isdigit() or fora.isdigit():
            continue
        par = f"{casa.strip()} x {fora.strip()}"
        if par not in pares:
            pares.append(par)
    return pares[-3:]


def identificar_mercado(texto):
    t = texto.lower()
    entrada = re.search(r"entrada[:\- ]{0,4}(.+)", t, re.IGNORECASE)
    alvo = entrada.group(1) if entrada else t

    m = re.search(r"over\s*(\d+(?:[.,]\d+)?)", alvo)
    if m:
        return f"Over {m.group(1).replace(',', '.')}"

    m = re.search(r"under\s*(\d+(?:[.,]\d+)?)", alvo)
    if m:
        return f"Under {m.group(1).replace(',', '.')}"

    if "ambos marcam" in alvo or "btts" in alvo:
        if "não" in alvo or "nao" in alvo or "não" in t:
            return "Ambos Marcam Não"
        return "Ambos Marcam Sim"

    if "empate anula" in alvo:
        return "Empate Anula"
    if "empate" in alvo:
        return "Empate"

    if any(p in alvo for p in ["casa", "mandante", "local"]):
        return "Casa"
    if any(p in alvo for p in ["fora", "visitante"]):
        return "Fora"

    if "handicap" in alvo:
        m = re.search(r"handicap\s*([+-]?\d+(?:[.,]\+)?)", alvo)
        return f"Handicap {m.group(1)}" if m else "Handicap"

    if any(p in alvo for p in ["escanteio", "cantos", "canto"]):
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:escanteio|cantos|canto)", alvo)
        return f"Escanteios {m.group(1)}" if m else "Escanteios"

    if any(p in alvo for p in ["cartao", "cartão", "amarelo", "vermelho"]):
        return "Cartões"

    return "Resultado geral"


def extrair_placar(texto):
    padroes = [
        r"resultado ft.{0,80}?(\d{1,2})\s*[-xX–]\s*(\d{1,2})",
        r"resultado.{0,60}?(\d{1,2})\s*[-xX–]\s*(\d{1,2})",
        r"@\s*\d+(?:[.,]\d+)?[^\n]{0,50}?(\d{1,2})\s*[-xX–]\s*(\d{1,2})",
    ]
    for padrao in padroes:
        m = re.search(padrao, texto, re.IGNORECASE)
        if m:
            try:
                c, f = int(m.group(1)), int(m.group(2))
                if 0 <= c <= 15 and 0 <= f <= 15:
                    return c, f
            except ValueError:
                continue
    return None, None


def classificar_resultado(texto):
    """Retorna ('green'|'red'|None, placar). Ignora agenda, sequência e estatística."""
    low = texto.lower()
    tem_ft = "resultado ft" in low
    verde = "✅" in texto or "✔️" in texto or "✔" in texto
    vermelho = "❌" in texto or "✖️" in texto or "✘" in texto
    palavra_green = bool(re.search(r"\bgreen\b|verde|ganhamos|acerto final", low))
    palavra_red = bool(re.search(r"\bred\b|vermelho|perdeu|perdida", low))
    placar = extrair_placar(texto)

    if tem_ft:
        if verde or palavra_green:
            return "green", placar
        if vermelho or palavra_red:
            return "red", placar

    # Resultado explícito com palavra técnica e placar, mesmo sem "Resultado FT".
    if palavra_green and placar[0] is not None:
        return "green", placar
    if palavra_red and placar[0] is not None:
        return "red", placar

    return None, None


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


def montar_entrada(texto):
    return {
        "mercado": identificar_mercado(texto),
        "odd": extrair_odd(texto),
        "hora": extrair_hora(texto),
        "times": extrair_times(texto),
        "texto": texto.strip().replace("\n", " | ")[:180],
    }


def eh_entrada(texto):
    low = texto.lower()
    if "entrada" in low:
        return True
    return extrair_odd(texto) is not None


def analisar_mensagem(mensagem, grupo_nome):
    texto = mensagem.text or ""
    low = texto.lower()

    # Guardar a agenda com times antes da entrada/resultado.
    times_agenda = extrair_times(texto)
    if times_agenda:
        ultima_agenda[grupo_nome] = times_agenda

    # Guardar a entrada/palpite antes do resultado oficial.
    if eh_entrada(texto) and "resultado ft" not in low:
        entrada = montar_entrada(texto)
        anterior = estat_grupos[grupo_nome].get("entrada") or {}
        if entrada.get("mercado") == "Resultado geral" and anterior.get("mercado"):
            entrada["mercado"] = anterior["mercado"]
        if not entrada.get("times"):
            entrada["times"] = anterior.get("times") or ultima_agenda.get(grupo_nome, [])
        estat_grupos[grupo_nome]["entrada"] = entrada
        salvar_dados()
        return {"tipo": "entrada", **entrada}

    resultado = classificar_resultado(texto)
    if not resultado or resultado[0] is None:
        return None
    tipo, placar = resultado
    gols_casa, gols_fora = placar if placar else (None, None)

    total_gols = (gols_casa + gols_fora) if gols_casa is not None else None
    faixa = determinar_faixa_gols(total_gols)
    pct = extrair_percentual(texto)

    entrada_salva = estat_grupos[grupo_nome].get("entrada") or {}
    if entrada_salva.get("mercado") and "entrada" not in low:
        mercado = entrada_salva["mercado"]
    else:
        mercado = identificar_mercado(texto)
    odd = extrair_odd(texto) or entrada_salva.get("odd")
    hora = extrair_hora(texto) or entrada_salva.get("hora")
    times = extrair_times(texto) or entrada_salva.get("times") or ultima_agenda.get(grupo_nome, [])

    if pct is not None:
        estat_grupos[grupo_nome]["ultima_pct"] = pct

    jogo = {
        "hora": hora or "—",
        "times": ", ".join(times) if times else "—",
        "mercado": mercado,
        "odd": odd,
        "placar": f"{gols_casa}-{gols_fora}" if gols_casa is not None else "sem placar",
        "resultado": "GREEN ✅" if tipo == "green" else "RED ❌",
    }

    chave_mercado = f"{mercado} ({faixa})"
    if tipo == "green":
        estat_grupos[grupo_nome]["greens"] += 1
        estat_mercados[chave_mercado]["greens"] += 1
        if odd:
            estat_grupos[grupo_nome]["lucro"] += (odd - 1) * UNIDADE
            estat_mercados[chave_mercado]["lucro"] += (odd - 1) * UNIDADE
            estat_grupos[grupo_nome]["odds"].append(odd)
            estat_mercados[chave_mercado]["odds"].append(odd)
        if total_gols is not None:
            estat_mercados[chave_mercado]["gols"].append(total_gols)
    else:
        estat_grupos[grupo_nome]["reds"] += 1
        estat_mercados[chave_mercado]["reds"] += 1
        estat_grupos[grupo_nome]["lucro"] -= UNIDADE
        estat_mercados[chave_mercado]["lucro"] -= UNIDADE
        if odd:
            estat_grupos[grupo_nome]["odds"].append(odd)
            estat_mercados[chave_mercado]["odds"].append(odd)
        if total_gols is not None:
            estat_mercados[chave_mercado]["gols"].append(total_gols)

    for alvo in (estat_grupos[grupo_nome], estat_mercados[chave_mercado]):
        alvo["jogos"].append(jogo)
        alvo["jogos"] = alvo["jogos"][-8:]

    estat_grupos[grupo_nome]["entrada"] = None
    salvar_dados()
    return {"tipo": tipo, "jogo": jogo, "mercado": mercado, "faixa": faixa}


def linha_grupo(nome, d):
    g, r = d["greens"], d["reds"]
    total = g + r
    pct = d.get("ultima_pct", 0.0) if d.get("ultima_pct", 0.0) > 0 else calcular_percentual(g, r)
    odd_media = media(d.get("odds", []))
    odd_texto = f" | odd {odd_media:.2f}".replace(".", ",") if odd_media else ""
    return (
        f"• {nome}: {fmt_saldo(d.get('lucro', 0.0))} | {fmt_pct(pct)} "
        f"(G{g} R{r}){odd_texto}"
    )


def ranking_grupos():
    linhas = []
    for nome, d in estat_grupos.items():
        g, r = d["greens"], d["reds"]
        if g + r == 0:
            continue
        pct = d.get("ultima_pct", 0.0) if d.get("ultima_pct", 0.0) > 0 else calcular_percentual(g, r)
        linhas.append((d.get("lucro", 0.0), pct, nome, g, r, d.get("odds", [])))
    linhas.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return linhas


def ranking_mercados():
    linhas = []
    for nome, d in estat_mercados.items():
        g, r = d["greens"], d["reds"]
        if g + r == 0:
            continue
        pct = calcular_percentual(g, r)
        linhas.append((d.get("lucro", 0.0), pct, nome, g, r, g + r, d.get("odds", [])))
    linhas.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return linhas


def encontrar_melhor_grupo():
    ranking = ranking_grupos()
    if not ranking:
        return None, 0.0
    _, pct, nome, g, r, _ = ranking[0]
    return nome, pct


def encontrar_melhor_mercado():
    melhor_nome, melhor_pct, melhor_lucro = None, 0.0, None
    for lucro, pct, nome, g, r, total, odds in ranking_mercados():
        if total >= 3 and pct > melhor_pct:
            melhor_nome, melhor_pct, melhor_lucro = nome, pct, lucro
    return melhor_nome, melhor_pct


def relatorio_admin():
    ranking = ranking_grupos()
    if not ranking:
        return "📊 Ainda sem resultados oficiais. Aguardando greens/reds nos grupos..."

    linhas = ["📊 === RELATÓRIO AUTOMÁTICO ==="]
    lucro, pct, nome, g, r, odds = ranking[0]
    linhas.append(f"\n🏆 MELHOR GRUPO: {nome}")
    linhas.append(f"💰 Saldo: {fmt_saldo(lucro)} | 🎯 {fmt_pct(pct)} (G:{g} R:{r})")
    if odds:
        linhas.append(f"📈 Odd média: {media(odds):.2f}".replace(".", ","))

    linhas.append("\n📋 GRUPOS:")
    for _, _, nome, g, r, odds_lista in ranking:
        d = estat_grupos[nome]
        linhas.append(linha_grupo(nome, d))

    mercados = ranking_mercados()
    if mercados:
        linhas.append("\n🎯 MERCADOS:")
        for lucro, pct, nome, g, r, total, odds_lista in mercados[:5]:
            odd_texto = f" | odd {media(odds_lista):.2f}".replace(".", ",") if odds_lista else ""
            linhas.append(
                f"🔥 {nome}: {fmt_saldo(lucro)} | {fmt_pct(pct)} "
                f"(G:{g} R:{r} | {total} jogos){odd_texto}"
            )

    total_g = sum(d["greens"] for d in estat_grupos.values())
    total_r = sum(d["reds"] for d in estat_grupos.values())
    saldo_total = sum(d.get("lucro", 0.0) for d in estat_grupos.values())
    linhas.append(f"\n⚽ TOTAL: G:{total_g}  R:{total_r}")
    linhas.append(f"💰 SALDO GERAL: {fmt_saldo(saldo_total)}")

    ultimos = []
    for nome, d in estat_grupos.items():
        for jogo in d.get("jogos", []):
            ultimos.append((jogo.get("hora") or "", nome, jogo))
    ultimos.sort(key=lambda x: x[0], reverse=True)
    if ultimos:
        linhas.append("\n🕹️ ÚLTIMOS RESULTADOS:")
        for _, nome, jogo in ultimos[:5]:
            odd = f" @ {jogo['odd']:.2f}".replace(".", ",") if jogo.get("odd") else ""
            times = jogo.get("times") or "—"
            linhas.append(
                f"• {nome} | {jogo.get('mercado', '—')}{odd} | "
                f"{times} | {jogo.get('placar', '—')} | {jogo.get('resultado', '—')}"
            )

    # Mostra a última entrada pendente de cada grupo com dados.
    pendentes = []
    for nome, d in estat_grupos.items():
        e = d.get("entrada")
        if e:
            odd = f" @ {e['odd']:.2f}".replace(".", ",") if e.get("odd") else ""
            times = " | ".join(e.get("times", [])) or "—"
            pendentes.append(f"📝 {nome}: {e.get('mercado', '—')}{odd} | {times}")
    if pendentes:
        linhas.append("\n📝 ÚLTIMAS ENTRADAS:")
        linhas.extend(pendentes[:5])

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


def montar_mensagem_destaque(grupo, pct_grupo, mercado, pct_mercado, lucro_grupo):
    if mercado:
        linha_mercado = f"🔥 {mercado} — {fmt_pct(pct_mercado)} de acerto!"
    else:
        linha_mercado = "🔥 Aguardando mais de 3 resultados para apontar o mercado..."
    status_grupos = (
        "🔒 Os demais grupos estão silenciados temporariamente.\n"
        if SILENCIAR_AUTOMATICO
        else "👀 Os demais grupos estão sendo acompanhados em tempo real.\n"
    )
    return (
        "⚠️ 🔔 — DESTAQUE ATUALIZADO — 🔔 ⚠️\n\n"
        f"🏆 MELHOR GRUPO AGORA: {grupo}\n"
        f"💰 Saldo: {fmt_saldo(lucro_grupo)} | 🎯 {fmt_pct(pct_grupo)}\n\n"
        f"🎯 MERCADO EM ALTA:\n{linha_mercado}\n\n"
        f"{status_grupos}"
        "Fiquem ligados! Sempre monitorando entradas e resultados! 🚀🔥"
    )


@bot.message_handler(commands=["start"])
def cmd_start(mensagem):
    bot.send_message(
        mensagem.chat.id,
        "🤖 Supervisor online! Modo automático ligado.\n\n"
        "📊 Ele acompanha as entradas e os resultados oficiais "
        "`Resultado FT`, greens e reds.\n"
        "O relatório com saldo, assertividade e mercados chega no privado.\n\n"
        "/estatisticas — relatório completo agora\n"
        "/destaque — melhor grupo e mercado no momento",
        parse_mode="Markdown",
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
        lucro = estat_grupos[melhor_grupo].get("lucro", 0.0)
        bot.send_message(
            mensagem.chat.id,
            montar_mensagem_destaque(
                melhor_grupo, pct_grupo, melhor_mercado, pct_mercado, lucro
            ),
        )
    else:
        bot.send_message(
            mensagem.chat.id,
            "Ainda sem resultados oficiais. Aguarde os greens/reds!",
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
            print(f"[{grupo_nome}] ({origem}) sem texto tipo={mensagem.content_type}")

    dados = analisar_mensagem(mensagem, grupo_nome)
    if not dados:
        return

    if dados.get("tipo") == "entrada":
        if MODO_DEBUG:
            print(f"[{grupo_nome}] ENTRADA guardada: {dados}")
        return

    enviar_relatorio_automatico()

    agora = time.time()
    if agora - ultima_analise > 300:
        ultima_analise = agora
        melhor_grupo, pct_grupo = encontrar_melhor_grupo()
        melhor_mercado, pct_mercado = encontrar_melhor_mercado()

        if melhor_grupo and melhor_grupo != melhor_grupo_atual:
            lucro = estat_grupos[melhor_grupo].get("lucro", 0.0)
            texto = montar_mensagem_destaque(
                melhor_grupo, pct_grupo, melhor_mercado, pct_mercado, lucro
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
