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
import sqlite3
from html import escape
from contextlib import closing

app = Flask(__name__)
bot = telebot.TeleBot(TOKEN, threaded=False)
DB = os.getenv("INGRID_DB", "ingrid.sqlite3")
tags = {v:k for k,v in GRUPOS.items()}
with closing(sqlite3.connect(DB)) as db:
    db.execute("""CREATE TABLE IF NOT EXISTS sinais(
        grupo TEXT, msg INTEGER, titulo TEXT, mercado TEXT, green INTEGER,
        serie INTEGER, data INTEGER, versao INTEGER, evento INTEGER,
        PRIMARY KEY(grupo,msg))""")

    db.execute("CREATE TABLE IF NOT EXISTS lideranca(id INTEGER PRIMARY KEY, grupo TEXT)")

def interpretar(texto):
    texto = texto.replace("\ufe0f","").replace("\u200b","")
    principal = re.split(r"(?i)padr[ãa]o\s+saiu|resultado\s+ft", texto)[0]
    entrada = re.search(r"(?im)\bentrada[ \t]*:[ \t]*([^\n@]+)", principal)
    if not entrada:
        return None
    mercado = " ".join(entrada[1].split()).replace(",",".")[:55].strip()
    if not mercado:
        return None
    bloco = re.split(r"(?im)^\s*(?:SG\s*:|🎯|✅\s*\d+\s*[-—➖])", principal[entrada.end():])[0]
    linhas = ["".join(l.split()) for l in bloco.splitlines()]
    positivo = "✅✅✅✅✅" in linhas
    negativo = any(re.fullmatch("[✖✕❌✘×❎]{5}",l) for l in linhas)
    s = re.search(r"(?i)\b(\d{1,6})\s*greens?\s+seguidos?\b",bloco)
    if negativo and (positivo or s):
        return None
    if negativo:
        return mercado,0,0
    if positivo or s:
        return mercado,1,int(s[1]) if s else None
    return mercado,None,None

from PIL import Image, ImageDraw, ImageFont
from pathlib import Path
from collections import Counter
from io import BytesIO
from functools import lru_cache

with closing(sqlite3.connect(DB)) as db:
    if 'placar' not in [r[1] for r in db.execute('pragma table_info(sinais)')]:
        db.execute('alter table sinais add column placar text')

def placar(texto):
    corpo = re.split(r"(?i)padr[ãa]o\s+saiu|resultado\s+ft|SG\s*:",texto)[0]
    linhas = corpo.replace("\ufe0f","").splitlines()
    achados = set()
    for l in linhas:
        if not re.search(r"@\s*\d+[.,]\d+|\bplacar\b|✅\s*➡",l,re.I):
            continue
        for a,b in re.findall(r"(?<![\d.,])(\d{1,2})\s*[-–xX×]\s*(\d{1,2})(?!\d)",l):
            achados.add(f"{a}-{b}")
    return achados.pop() if len(achados)==1 else None

def mercados(p):
    a,b=map(int,p.split('-'))
    yield 'Casa ganha' if a>b else 'Fora ganha' if b>a else 'Empate'
    if a*b: yield 'Ambas marcam'
    for i in (1,2,3):
        if a+b>i: yield f'Over {i}.5'

NOMES = dict(zip(GRUPOS, ['Kynny','Andresa','Maria','Sakura','Havena','Adnelza','Kamila','Débora','Kesia','Angela']))
def resumo(db):
    grupos={g:dict(grupo=g,nome=f"{NOMES[g]} - {g}",seq=0,data=0,lista=[],total=0,greens=0) for g in GRUPOS}
    for g,n,v,s,d,p in db.execute("SELECT grupo,titulo,green,serie,data,placar FROM sinais ORDER BY data,msg"):
        x=grupos[g]
        if n:
            titulo=re.sub(r'[^\w .–—-]', '', n).strip()
            titulo=re.sub(rf'(?i)\b{g}\b','',titulo).strip(' .–—-')
            if titulo: x['nome']=f'{titulo} - {g}'
        if v is None: continue
        x['total']+=1
        x['greens']+=v
        x['data']=d
        seq=s if s is not None else x['seq']+1
        if not v or seq!=x['seq']+1: x['lista']=[]
        x['seq']=seq if v else 0
        if v and seq: x['lista'].append(p)
    for x in grupos.values():
        x['validos']=sum(bool(p) for p in x['lista'])
        x['conta']=Counter(m for p in x['lista'] if p for m in mercados(p))
    registro=db.execute("SELECT grupo FROM lideranca WHERE id=1").fetchone()
    anterior=registro[0] if registro else None
    return sorted(grupos.values(),key=lambda x:(-x['seq'],not x['total'],x['grupo']!=anterior,-x['data']))

def lider_isolado(rows):
    if rows[0]['seq'] > rows[1]['seq']:
        return rows[0]['grupo']
    return None

def lideres(rows):
    return [x for x in rows if x['seq']][:2]

def pct(a,b):
    return (f'{100*a/b:.1f}'.replace('.0','').replace('.',',')+'%') if b else '—'

def detalhes(rows):
    linhas=['📊 <b>Mercados da sequência atual</b>']
    for x in rows:
        n=x['validos']
        if not x['total']:
            linhas.append(f"\n<b>{escape(x['nome'])}</b> · Aguardando resultado")
            continue
        linhas.append(f"\n<b>{escape(x['nome'])}</b> · {x['seq']} seguidos · {n} placares")
        linhas.append(f"Coleta local  🟢 {x['greens']}  🔴 {x['total']-x['greens']}")
        if n:
            linhas.extend(f"{k}  {v}/{n} · {pct(v,n)}" for k,v in escala(x))
    return '\n'.join(linhas)

@lru_cache(None)
def fonte(t):
    return ImageFont.truetype(str(Path(__file__).with_name('DejaVuSans-Bold.ttf')),t)

MERCADOS=('Casa ganha','Ambas marcam','Over 2.5','Over 3.5')

def escala(x):
    return sorted(((k,x['conta'][k]) for k in MERCADOS), key=lambda item:-item[1])

def grafico(rows,demo=False):
    im=Image.new('RGB',(1200,870+74*(len(rows)-len(lideres(rows)))),'#09182b')
    d=ImageDraw.Draw(im)
    branco,cinza='#f3f8ff','#b4c9df'
    def txt(x,y,s,t=28,c=branco,w=1100,right=False):
        while t>21 and d.textlength(s,font=fonte(t))>w: t-=1
        while d.textlength(s,font=fonte(t))>w: s=s[:-2]+'…'
        d.text((x,y),s,font=fonte(t),fill=c,anchor='rt' if right else 'lt')
    def nome(x):
        return ' '.join(re.sub(r'[^\w .–—-]','',x['nome']).split())
    total=sum(x['seq'] for x in rows)
    top=lideres(rows)
    txt(48,42,'INGRID   /   '+('EXEMPLO SIMULADO' if demo else 'SUPERVISORA'),26,'#59dabe')
    txt(46,100,'Greens seguidos',58)
    conhecidos=sum(bool(x['total']) for x in rows)
    txt(48,182,f'{conhecidos} de 10 grupos com resultado   •   {total} greens nas sequências',28,cinza)
    for i,cor in enumerate(('#56e6b7','#83c5ff')):
        a=40+570*i
        d.rounded_rectangle((a,248,a+550,655),28,'#142c46')
        txt(a+28,281,f'{i+1}º  DESTAQUE',24,cor)
        if i>=len(top):
            txt(a+28,344,'Aguardando sequência',32,cinza)
            continue
        x=top[i]
        txt(a+28,329,nome(x),40,branco,488)
        seq=x['seq']
        txt(a+28,402,f'{seq} '+('green' if seq==1 else 'greens'),38,cor,304)
        txt(a+520,402,pct(seq,total),38,cor,185,True)
        n=x['validos']
        if n and n<seq: txt(a+28,452,f'{n} de {seq} com placar',19,cinza,490)
        if not n:
            txt(a+28,574,'Aguardando placares',29,cinza)
            continue
        for j,(k,v) in enumerate(escala(x)):
            y=480+j*42
            txt(a+28,y,k,26,branco,226)
            d.rounded_rectangle((a+262,y+5,a+396,y+18),6,'#2b4965')
            if v: d.rounded_rectangle((a+262,y+5,a+262+max(3,round(134*v/n)),y+18),6,cor)
            txt(a+522,y,pct(v,n),26,cor,116,True)
    txt(48,702,'Demais grupos',35)
    for x1,label in [(48,'POS.'),(135,'GREENS SEGUIDOS'),(490,'GRUPO'),(1150,'PARTICIPAÇÃO')]:
        txt(x1,774,label,24,cinza,300,x1==1150)
    for j,x in enumerate(rows[len(top):]):
        y=823+j*74
        if j%2==0: d.rounded_rectangle((39,y-15,1161,y+45),12,'#10243b')
        registrado=bool(x['total'])
        txt(51,y,str(j+len(top)+1)+'º' if registrado else '·',29,cinza)
        txt(490,y,nome(x),30,branco,440)
        seq=x['seq']
        if registrado:
            txt(135,y,f'{seq} '+('green' if seq==1 else 'greens'),30,'#56e6b7' if seq else cinza,300)
            txt(1128,y,pct(seq,total),30,'#aed5ff',180,True)
        else:
            txt(135,y,'Aguardando resultado',26,cinza,325)
    txt(48,im.height-51,'A classificação considera apenas os grupos com resultado registrado.',23,cinza)
    arq=BytesIO()
    im.save(arq,'PNG')
    arq.seek(0)
    arq.name='ingrid.png'
    return arq

def processar(m,evento):
    chat=m['chat']
    texto=m.get('text') or m.get('caption') or ''
    with closing(sqlite3.connect(DB,timeout=8)) as db:
        if chat['id']==ADMIN_ID and chat['type']=='private':
            cmd=texto.partition(' ')[0].partition('@')[0]
            if cmd=='/estatisticas': return detalhes(resumo(db))
            if cmd in ('/start','/grafico','/destaque'): return resumo(db)
            return
        g=tags.get(chat['id'])
        if not g or not m.get('from',{}).get('is_bot') or str(m['from']['id'])==TOKEN.split(':')[0]: return
        sinal=interpretar(texto)
        if not sinal: return
        nome=chat.get('title',g)[:48]
        if not re.search(rf'(?i)\b{g}\b',nome): nome=g+' · '+nome
        mid=m['message_id']
        versao=m.get('edit_date',m['date'])
        p=placar(texto) if sinal[1] else None
        with db:
            db.execute("BEGIN IMMEDIATE")
            antigo=db.execute("SELECT versao,evento FROM sinais WHERE grupo=? AND msg=?",(g,mid)).fetchone()
            if antigo and (versao,evento)<=antigo: return
            registro=db.execute("SELECT grupo FROM lideranca WHERE id=1").fetchone()
            anterior=registro[0] if registro else lider_isolado(resumo(db))
            db.execute("INSERT OR REPLACE INTO sinais VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (g,mid,nome,*sinal,m['date'],versao,evento,p))
            rows=resumo(db)
            atual=lider_isolado(rows)
            # Em empate, guardar a última líder isolada. Sem histórico, só iniciar.
            referencia=atual or anterior
            if referencia and (not registro or registro[0]!=referencia):
                db.execute("INSERT OR REPLACE INTO lideranca VALUES(1,?)",(referencia,))
            if atual and anterior and atual!=anterior:
                return rows

@app.get('/')
def saude():
    return jsonify(ok=True,versao='nomes-grupos-3')

@app.post('/'+TOKEN)
def webhook():
    dados=request.get_json()
    m=dados.get('edited_message') or dados.get('message')
    if m:
        r=processar(m,dados['update_id'])
        if isinstance(r,list):
            try:
                bot.send_photo(ADMIN_ID,grafico(r))
            except Exception as exc:
                print('Falha no gráfico',type(exc).__name__,flush=True)
                r=detalhes(r[:2])
        if isinstance(r,str): return jsonify(method='sendMessage',chat_id=ADMIN_ID,text=r,parse_mode='HTML')
    return jsonify(ok=True)

if __name__=='__main__':
    app.run(port=int(os.getenv('PORT','8080')),host='0.0.0.0')
