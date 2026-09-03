"""Como o video e construido: ritmo de corte, enquadramento, luz e volume.

**Por que existe.** Ate 02/09/2026 o banco sabia muito sobre a LINGUAGEM do
nicho — 27.054 observacoes de termos, tribos com assinatura — e absolutamente
nada sobre o VIDEO. `transcripts` vazia, `content_analyses` vazia. O sistema
conseguia dizer que palavra a tribo usa, e nao conseguia dizer se ela corta a
cada 3 segundos ou a cada 15.

Isso impedia a promessa do projeto inteiro, que e "descobrir **como** os posts
que funcionam sao construidos". Construcao nao esta na legenda.

O ffmpeg le video, nao so escreve. Este modulo pega o texto cru que os
leitores de `midia.py` devolvem e transforma em numero comparavel.

**So funcao pura.** Entra texto, sai dicionario. Nao chama ffmpeg, nao abre
arquivo, nao consulta banco — o que permite conferir o parsing dos casos
chatos (saida vazia, truncada, video mudo) sem ter um mp4 na maquina.

**O que ele NAO faz:** julgar. Ele nao diz que 10 cortes por minuto e bom.
Diz que este video corta 10 vezes por minuto e que a faixa dos medidos vai de
tanto a tanto. Julgamento e de quem le.
"""

import re

# O que o produtor desta analise se chama, para `content_analyses.model`. A
# tabela ja guarda quem produziu — ver o cabecalho de `repos/analyses.py`.
PRODUTOR = "ffmpeg"
VERSAO = "formato-v1"

# A versao da decomposicao. Separada da de cima de proposito: os 15 videos
# medidos em 02/09 com `formato-v1` continuam no banco, e as contagens de corte
# das duas NAO sao comparaveis — o `select=scene` usa escala 0..1 e o `scdet`
# usa 0..100 (razao medida nos 15: de 1,00 a 1,55, mediana 1,06). Sobrescrever
# a versao antiga apagaria a unica prova de que a mudanca aconteceu.
VERSAO_DA_DECOMPOSICAO = "decomposicao-v1"

_CENA = re.compile(r"pts_time:([0-9.]+)")
_YAVG = re.compile(r"lavfi\.signalstats\.YAVG=([0-9.]+)")
_SATAVG = re.compile(r"lavfi\.signalstats\.SATAVG=([0-9.]+)")
_CROP = re.compile(r"crop=(\d+):(\d+):(\d+):(\d+)")
# A mesma medida pela metadata, que e por onde ela chega na passada fundida.
# O `=` logo depois da letra e o que separa `x=4` de `x1=0` e `x2=1079`, que o
# mesmo filtro tambem emite.
_CROP_W = re.compile(r"lavfi\.cropdetect\.w=(\d+)")
_CROP_H = re.compile(r"lavfi\.cropdetect\.h=(\d+)")
_CROP_X = re.compile(r"lavfi\.cropdetect\.x=(\d+)")
_CROP_Y = re.compile(r"lavfi\.cropdetect\.y=(\d+)")
_VOLUME_MEDIO = re.compile(r"mean_volume:\s*(-?[0-9.]+) dB")
_VOLUME_PICO = re.compile(r"max_volume:\s*(-?[0-9.]+) dB")
_LARGURA = re.compile(r"^width=(\d+)", re.M)
_ALTURA = re.compile(r"^height=(\d+)", re.M)
_FPS = re.compile(r"^r_frame_rate=(\d+)/(\d+)", re.M)
_DURACAO = re.compile(r"^duration=([0-9.]+)", re.M)


# --------------------------------------------------------------- utilidades


def _numeros(padrao, texto):
    return [float(m) for m in padrao.findall(texto or "")]


def mediana(valores):
    if not valores:
        return None
    ordenados = sorted(valores)
    meio = len(ordenados) // 2
    if len(ordenados) % 2:
        return ordenados[meio]
    return (ordenados[meio - 1] + ordenados[meio]) / 2.0


def quartis(valores):
    """`(q1, mediana, q3)`. Faixa, nao media.

    Media de 15 videos esconde que dois sao fora da curva. A faixa mostra onde
    a maioria vive e deixa o fora da curva visivel em vez de diluido.
    """
    if not valores:
        return (None, None, None)
    ordenados = sorted(valores)
    meio = len(ordenados) // 2
    baixo = ordenados[:meio]
    alto = ordenados[meio + 1:] if len(ordenados) % 2 else ordenados[meio:]
    return (mediana(baixo) if baixo else ordenados[0],
            mediana(ordenados),
            mediana(alto) if alto else ordenados[-1])


def _proporcao(largura, altura):
    """'9:16', '16:9', '1:1' ou a razao crua quando nao bate com as conhecidas."""
    if not largura or not altura:
        return None
    razao = largura / float(altura)
    for nome, valor in (("9:16", 0.5625), ("1:1", 1.0), ("4:5", 0.8),
                        ("16:9", 1.7778), ("4:3", 1.3333)):
        if abs(razao - valor) < 0.02:
            return nome
    return "%.3f" % razao


# ------------------------------------------------------------------ leitura


def ficha(texto):
    """Saida do ffprobe -> dimensoes, fps, duracao e proporcao."""
    largura = int(_LARGURA.search(texto).group(1)) if _LARGURA.search(texto) else None
    altura = int(_ALTURA.search(texto).group(1)) if _ALTURA.search(texto) else None
    duracao = float(_DURACAO.search(texto).group(1)) if _DURACAO.search(texto) else None

    fps = None
    achado = _FPS.search(texto or "")
    if achado:
        numerador, denominador = int(achado.group(1)), int(achado.group(2))
        fps = round(numerador / float(denominador), 2) if denominador else None

    return {
        "largura": largura,
        "altura": altura,
        "proporcao": _proporcao(largura, altura),
        "fps": fps,
        "duracao_s": round(duracao, 2) if duracao else None,
    }


def cortes(texto, duracao_s=None):
    """Saida do `select=scene` -> quantos cortes, com que frequencia.

    `segundos_por_corte` e a **mediana do intervalo** entre cortes, nao a
    duracao dividida pelo numero. A divisao mente quando o video tem uma
    rajada de cortes no comeco e depois fica parado — e isso e comum em
    receita, justamente onde a rajada e o gancho.
    """
    tempos = _numeros(_CENA, texto)
    intervalos = [b - a for a, b in zip(tempos, tempos[1:])]

    por_minuto = None
    if duracao_s and duracao_s > 0:
        por_minuto = round(len(tempos) * 60.0 / duracao_s, 1)

    return {
        "quantos": len(tempos),
        "por_minuto": por_minuto,
        "segundos_por_corte": round(mediana(intervalos), 2) if intervalos else None,
        "primeiro_em_s": round(tempos[0], 2) if tempos else None,
    }


def imagem(texto):
    """Saida do `signalstats`+`cropdetect` -> luz, cor e tarja.

    `YAVG` vai de 0 a 255 e e a luminancia media; `SATAVG` e a saturacao. Os
    dois sao devolvidos crus **e** em porcentagem, porque 117 nao diz nada a
    quem le e 46% diz.
    """
    luz = _numeros(_YAVG, texto)
    cor = _numeros(_SATAVG, texto)

    tarja = _recorte(texto)

    return {
        "brilho": round(mediana(luz), 1) if luz else None,
        "brilho_pct": round(100 * mediana(luz) / 255.0, 1) if luz else None,
        "saturacao": round(mediana(cor), 1) if cor else None,
        "quadros_lidos": len(luz),
        "recorte_util": tarja,
    }


def _recorte(texto):
    """O recorte util do `cropdetect`, nas DUAS formas que ele escreve.

    O filtro fala por dois canais, e qual deles chega depende de quem chamou:

    - a linha de log `crop=1072:1920:4:0`, que vai para o **stderr**. E a forma
      que `ler_imagem` sempre devolveu, porque ela concatena stdout e stderr;
    - a metadata `lavfi.cropdetect.w/h/x/y`, que vai para o **stdout** com o
      `metadata=print`. E a unica que chega na passada fundida, onde cada ramo
      escreve no seu proprio arquivo e o stderr fica com os eventos.

    Ler so a primeira fez a tarja sumir de 15 videos medidos em 03/09 — o
    relatorio dizia "0 com, 0 sem" onde antes dizia "0 com, 15 sem", que e
    exatamente a confusao entre zero e nao sei que este arquivo inteiro combate.

    Em ambos os casos vale o ULTIMO: o cropdetect vai apertando o recorte
    conforme ve mais quadros.
    """
    achados = _CROP.findall(texto or "")
    if achados:
        largura, altura, x, y = (int(n) for n in achados[-1])
        return {"largura": largura, "altura": altura, "x": x, "y": y}

    larguras = _numeros(_CROP_W, texto)
    alturas = _numeros(_CROP_H, texto)
    if not larguras or not alturas:
        return None
    xs = _numeros(_CROP_X, texto)
    ys = _numeros(_CROP_Y, texto)
    return {"largura": int(larguras[-1]), "altura": int(alturas[-1]),
            "x": int(xs[-1]) if xs else 0, "y": int(ys[-1]) if ys else 0}


def audio(texto):
    """Saida do `volumedetect` -> volume medio e de pico, em dB.

    Texto vazio significa video mudo, e mudo nao e erro: e informacao.
    """
    medio = _numeros(_VOLUME_MEDIO, texto)
    pico = _numeros(_VOLUME_PICO, texto)
    return {
        "tem_audio": bool(medio or pico),
        "volume_medio_db": medio[0] if medio else None,
        "volume_pico_db": pico[0] if pico else None,
    }


def montar(texto_da_ficha, texto_dos_cortes, texto_da_imagem, texto_do_audio):
    """As quatro leituras cruas viram um perfil so, pronto para o JSONB."""
    dados = ficha(texto_da_ficha)
    perfil = {
        "versao": VERSAO,
        "ficha": dados,
        "cortes": cortes(texto_dos_cortes, dados.get("duracao_s")),
        "imagem": imagem(texto_da_imagem),
        "audio": audio(texto_do_audio),
    }
    perfil["tem_tarja"] = _tem_tarja(dados, perfil["imagem"].get("recorte_util"))
    return perfil


# ------------------------------------------------ a serie e os eventos
#
# Tudo acima devolve o RESUMO de um video: quantos cortes, o brilho mediano, o
# volume medio. Foi assim ate 03/09/2026, e escondia o desperdicio: os
# instantes de cada corte eram calculados e jogados fora, a serie de brilho era
# lida inteira e reduzida a mediana, e dos 29 campos que o `signalstats` emite
# por quadro o modulo usava 2.
#
# Resumo responde "este video corta 10 vezes por minuto". Nunca vai responder
# "o corte cai em cima da palavra ou no silencio", porque essa pergunta precisa
# do INSTANTE — e `transcript_words` guarda o instante da fala desde a
# migration 002. Faltava o outro lado.
#
# Daqui saem duas listas, e elas sao coisas diferentes de proposito:
#
#   `serie`   e DENSA e tem GRADE: uma linha a cada 1/fps segundos, sempre.
#   `eventos` e ESPARSO e nao tem grade: dois eventos podem cair no mesmo
#             instante (texto entrando em cima e embaixo), e um corte nao tem
#             duracao enquanto um silencio tem.


_CABECALHO = re.compile(r"^frame:\d+\s+pts:\S+\s+pts_time:(-?[0-9.]+)", re.M)

# Os 8 do `signalstats` que tem pergunta atras. Ele emite 29; os outros 21
# continuam sem uso porque ninguem precisa deles ainda. O ponto nao e acumular:
# e que estes 6 a mais do que antes saem da MESMA decodificacao, de graca.
_CAMPOS_DA_SERIE = (
    ("brilho", "lavfi.signalstats.YAVG"),        # 0..255
    ("brilho_baixo", "lavfi.signalstats.YLOW"),  # o preto real da cena
    ("brilho_alto", "lavfi.signalstats.YHIGH"),  # com o de baixo, o contraste
    ("saturacao", "lavfi.signalstats.SATAVG"),
    ("matiz", "lavfi.signalstats.HUEMED"),
    # YDIF/UDIF/VDIF: quanto este quadro difere do ANTERIOR. Movimento, de
    # graca. CUIDADO: como o `fps` vem antes do `signalstats` na corrente, o
    # "anterior" e a amostra anterior, nao o quadro anterior do video. A 2 por
    # segundo, `movimento` e a mudanca em 500ms — e por isso a grade tem de
    # ficar registrada junto da serie, senao duas medicoes com fps diferente
    # viram numeros incomparaveis com a mesma cara.
    ("movimento", "lavfi.signalstats.YDIF"),
    ("movimento_u", "lavfi.signalstats.UDIF"),
    ("movimento_v", "lavfi.signalstats.VDIF"),
)

# Abaixo disto o `ebur128` ainda esta se enchendo, ou o trecho e mudo. Entra
# como piso para nao envenenar a mediana: os primeiros quadros saem a -120 dB.
_PISO_DE_SONORIDADE = -70.0
# Um pico e um maximo local pelo menos isto acima da mediana DO PROPRIO VIDEO.
# Relativo, nunca absoluto — o volume absoluto e artefato do Instagram.
_PICO_ACIMA_DA_MEDIANA_DB = 3.0


def _blocos(texto):
    """A saida do `metadata=print` em (instante_s, {chave: valor}).

    O formato e um cabecalho `frame:N pts:X pts_time:T` seguido das linhas
    `lavfi.alguma.coisa=valor` daquele quadro. Ler por bloco, e nao por
    `findall` no texto inteiro, e o que mantem cada medida presa ao seu
    instante — que e o unico motivo de tudo isto existir.
    """
    blocos = []
    instante = None
    campos = {}
    for linha in (texto or "").splitlines():
        achado = _CABECALHO.match(linha)
        if achado:
            if instante is not None:
                blocos.append((instante, campos))
            instante = float(achado.group(1))
            campos = {}
        elif instante is not None:
            limpa = linha.strip()
            if limpa.startswith("lavfi.") and "=" in limpa:
                chave, _, valor = limpa.partition("=")
                campos[chave] = valor
    if instante is not None:
        blocos.append((instante, campos))
    return blocos


def _decimal(campos, chave):
    """O campo como numero, ou None. Ausente e None, nunca 0."""
    try:
        return float(campos[chave])
    except (KeyError, TypeError, ValueError):
        return None


def _ms(segundos):
    return int(round(segundos * 1000))


def curva_de_som(texto):
    """A sonoridade momentanea do `ebur128`, em (instante_s, LUFS).

    E a forma do audio no tempo. O volume MEDIO continua sendo artefato do
    Instagram — variou 1,6 dB em 15 videos de 4 perfis, medido em 02/09 —, mas
    normalizacao de plataforma e ganho global, e ganho global nao mexe na forma.
    """
    curva = []
    for instante, campos in _blocos(texto):
        momentanea = _decimal(campos, "lavfi.r128.M")
        if momentanea is not None:
            curva.append((instante, momentanea))
    return curva


def serie(texto_da_serie, texto_do_som=None):
    """A serie densa: uma linha por instante amostrado.

    A sonoridade entra aqui, e nao numa serie propria, porque imagem e som
    passam a dividir a mesma grade — e sem grade comum nao da para perguntar se
    o audio sobe antes ou depois do corte.

    As duas medidas chegam em passos diferentes (o `ebur128` fala a cada 100ms,
    a imagem a cada 500ms). Cada amostra fica com a **mediana** da sonoridade
    da sua janela: mediana e nao media porque os primeiros quadros do `ebur128`
    saem a -120 dB enquanto ele se enche, e uma media arrastaria a amostra
    inteira para o poco.
    """
    curva = curva_de_som(texto_do_som)
    amostras = []
    for instante, campos in _blocos(texto_da_serie):
        if not any(chave in campos for _, chave in _CAMPOS_DA_SERIE):
            continue
        amostra = {"instante_ms": _ms(instante)}
        for nome, chave in _CAMPOS_DA_SERIE:
            amostra[nome] = _decimal(campos, chave)
        amostras.append(amostra)

    _colar_sonoridade(amostras, curva)
    return amostras


def _colar_sonoridade(amostras, curva):
    """Poe a sonoridade de cada janela na amostra dela. Altera no lugar."""
    if not amostras:
        return
    for indice, amostra in enumerate(amostras):
        inicio = amostra["instante_ms"]
        # A janela vai ate a proxima amostra. Na ultima, usa o passo anterior —
        # assumir um passo fixo seria assumir a grade em vez de a ler.
        if indice + 1 < len(amostras):
            fim = amostras[indice + 1]["instante_ms"]
        elif indice > 0:
            fim = inicio + (inicio - amostras[indice - 1]["instante_ms"])
        else:
            fim = inicio + 1000
        dentro = [valor for instante, valor in curva
                  if inicio <= _ms(instante) < fim and valor > _PISO_DE_SONORIDADE]
        amostra["sonoridade"] = round(mediana(dentro), 2) if dentro else None


def eventos(texto_dos_eventos, texto_do_som=None):
    """Os eventos esparsos: o que aconteceu, e quando.

    `fim_ms` None e evento instantaneo — um corte nao tem duracao. None, nunca
    0: zero afirmaria que comecou e terminou no milissegundo zero.
    """
    achados = []
    achados.extend(_cortes_e_paradas(texto_dos_eventos))
    achados.extend(_silencios(texto_do_som))
    achados.extend(_picos(curva_de_som(texto_do_som)))
    achados.sort(key=lambda evento: (evento["inicio_ms"], evento["tipo"]))
    return achados


def _cortes_e_paradas(texto):
    """Corte, tela preta e quadro congelado — os tres vem do ramo de taxa cheia."""
    achados = []
    abertos = {}
    for instante, campos in _blocos(texto):
        # O `scdet` marca `lavfi.scd.time` SO nos quadros em que detectou corte,
        # mas emite `mafd` e `score` em todos. E o `score` que ele compara com o
        # limiar, entao e ele que vira a forca — o `select='gt(scene,..)'` de
        # antes nao dava forca nenhuma, so o "houve".
        if "lavfi.scd.time" in campos:
            achados.append({
                "tipo": "corte",
                "inicio_ms": _ms(_decimal(campos, "lavfi.scd.time") or instante),
                "fim_ms": None,
                "forca": _decimal(campos, "lavfi.scd.score"),
            })

        for chave_inicio, chave_fim, tipo in (
                ("lavfi.black_start", "lavfi.black_end", "preto"),
                ("lavfi.freezedetect.freeze_start",
                 "lavfi.freezedetect.freeze_end", "congelado")):
            comecou = _decimal(campos, chave_inicio)
            if comecou is not None:
                abertos[tipo] = comecou
            terminou = _decimal(campos, chave_fim)
            if terminou is not None:
                achados.append({
                    "tipo": tipo,
                    "inicio_ms": _ms(abertos.pop(tipo, terminou)),
                    "fim_ms": _ms(terminou),
                    "forca": None,
                })

    # Trecho que comecou e nunca fechou vai ate o fim do video: o ffmpeg nao
    # emite o `end` quando o arquivo acaba dentro dele. Descartar seria perder
    # justamente o congelamento final que segura o loop.
    for tipo, comecou in abertos.items():
        achados.append({"tipo": tipo, "inicio_ms": _ms(comecou),
                        "fim_ms": None, "forca": None})
    return achados


def _silencios(texto):
    """As pausas do `silencedetect`. A forca e o dB do limiar usado."""
    achados = []
    aberto = None
    for instante, campos in _blocos(texto):
        comecou = _decimal(campos, "lavfi.silence_start")
        if comecou is not None:
            aberto = comecou
        terminou = _decimal(campos, "lavfi.silence_end")
        if terminou is not None:
            achados.append({
                "tipo": "silencio",
                "inicio_ms": _ms(aberto if aberto is not None else terminou),
                "fim_ms": _ms(terminou),
                "forca": _decimal(campos, "lavfi.silence_duration"),
            })
            aberto = None
    if aberto is not None:
        achados.append({"tipo": "silencio", "inicio_ms": _ms(aberto),
                        "fim_ms": None, "forca": None})
    return achados


def _picos(curva):
    """Os maximos locais da sonoridade, medidos contra o PROPRIO video.

    O limiar e relativo de proposito. Um alvo absoluto de dB seria lavar a
    normalizacao do Instagram como se fosse escolha de quem editou — o erro que
    o CLAUDE.md ja registra e que `sugerir()` evita.
    """
    uteis = [(instante, valor) for instante, valor in curva
             if valor > _PISO_DE_SONORIDADE]
    if len(uteis) < 3:
        return []

    alvo = mediana([valor for _, valor in uteis]) + _PICO_ACIMA_DA_MEDIANA_DB
    achados = []
    for indice in range(1, len(uteis) - 1):
        instante, valor = uteis[indice]
        anterior = uteis[indice - 1][1]
        seguinte = uteis[indice + 1][1]
        if valor >= alvo and valor >= anterior and valor > seguinte:
            achados.append({"tipo": "pico", "inicio_ms": _ms(instante),
                            "fim_ms": None, "forca": round(valor, 2)})
    return achados


def resumo(texto_da_ficha, texto_da_serie, texto_do_som, amostras, achados):
    """O rollup da decomposicao, para `content_analyses`.

    Mesma forma que `montar()` devolve, de proposito: `sugerir()` e
    `perfil_do_conjunto()` continuam funcionando sem saber que a fonte mudou.
    O que muda e de ONDE cada numero vem — os cortes saem da lista de eventos,
    e nao de um regex sobre `pts_time`, porque na passada fundida todo quadro
    tem `pts_time` e contar isso daria mil cortes num video de dez.

    O resumo continua existindo depois da serie porque sao coisas diferentes:
    a serie e a evidencia, isto e a leitura dela. Uma linha por video responde
    "quanto este perfil corta"; a serie responde "quando".
    """
    dados = ficha(texto_da_ficha)
    duracao = dados.get("duracao_s")

    # `imagem()` e reaproveitada inteira: `cropdetect` e `signalstats` estao no
    # mesmo ramo leve, e o regex de YAVG/SATAVG nao mudou.
    quadro = imagem(texto_da_serie)

    movimentos = [a["movimento"] for a in (amostras or [])
                  if a.get("movimento") is not None]
    sons = [a["sonoridade"] for a in (amostras or [])
            if a.get("sonoridade") is not None]

    perfil = {
        "versao": VERSAO_DA_DECOMPOSICAO,
        "ficha": dados,
        "cortes": _cortes_dos_eventos(achados, duracao),
        "imagem": quadro,
        "audio": audio(texto_do_som),
        "movimento": {
            "mediano": round(mediana(movimentos), 2) if movimentos else None,
            "pico": round(max(movimentos), 2) if movimentos else None,
        },
        # A FORMA do audio, que o volume medio nao da. O volume medio continua
        # sendo artefato do Instagram; a faixa entre o trecho mais baixo e o
        # mais alto e de quem editou.
        "dinamica_db": (round(max(sons) - min(sons), 1)
                        if len(sons) > 1 else None),
        "amostras": len(amostras or []),
        "eventos": _contar_por_tipo(achados),
    }
    perfil["tem_tarja"] = _tem_tarja(dados, quadro.get("recorte_util"))
    return perfil


def _cortes_dos_eventos(achados, duracao_s=None):
    """Os mesmos quatro numeros de `cortes()`, mas vindos da lista de eventos.

    `segundos_por_corte` continua sendo a **mediana do intervalo**, e nao a
    duracao dividida pelo numero: a divisao mente quando o video tem uma rajada
    de cortes no comeco e depois fica parado — comum em receita, e justamente
    onde a rajada e o gancho.
    """
    tempos = sorted(e["inicio_ms"] / 1000.0 for e in (achados or [])
                    if e.get("tipo") == "corte")
    intervalos = [b - a for a, b in zip(tempos, tempos[1:])]

    por_minuto = None
    if duracao_s and duracao_s > 0:
        por_minuto = round(len(tempos) * 60.0 / duracao_s, 1)

    return {
        "quantos": len(tempos),
        "por_minuto": por_minuto,
        "segundos_por_corte": round(mediana(intervalos), 2) if intervalos else None,
        "primeiro_em_s": round(tempos[0], 2) if tempos else None,
    }


def _contar_por_tipo(achados):
    """Quantos eventos de cada tipo. Tipo sem nenhum simplesmente nao aparece."""
    contagem = {}
    for evento in (achados or []):
        tipo = evento.get("tipo")
        contagem[tipo] = contagem.get(tipo, 0) + 1
    return contagem


def _tem_tarja(ficha_, recorte):
    """O video tem barra preta em volta? Tolerancia de 8px para compressao.

    Importa porque diz qual enquadramento o vencedor escolheu: quem posta com
    tarja encaixou; quem posta sem, preencheu ou gravou ja na proporcao.
    """
    if not recorte or not ficha_.get("largura"):
        return None
    perdeu_l = ficha_["largura"] - recorte["largura"]
    perdeu_a = ficha_["altura"] - recorte["altura"]
    return bool(perdeu_l > 8 or perdeu_a > 8)


# ------------------------------------------------------------- o conjunto


def ajuste_de_cor(brilho_atual, saturacao_atual, brilho_alvo, saturacao_alvo,
                  teto_brilho=0.25, faixa_saturacao=(0.6, 1.8)):
    """Quanto mexer na cor para o video parecer com a faixa medida.

    O `eq` do ffmpeg trabalha em duas escalas diferentes, e confundi-las e
    facil: `brightness` e **somado** ao pixel ja normalizado em 0..1, entao a
    diferenca medida em 0..255 precisa ser dividida por 255. `saturation` e
    **multiplicado**, entao vira razao e nao diferenca.

    Os dois vem presos numa faixa de proposito. Uma medicao ruim — video quase
    todo preto, por exemplo — pediria uma correcao gigante e destruiria a
    imagem. Preso, o pior caso e uma correcao insuficiente, que e um erro que
    da para ver e desfazer.
    """
    if brilho_atual is None or brilho_alvo is None:
        brilho = 0.0
    else:
        bruto = (brilho_alvo - brilho_atual) / 255.0
        brilho = max(-teto_brilho, min(teto_brilho, bruto))

    if not saturacao_atual or saturacao_alvo is None:
        saturacao = 1.0
    else:
        bruto = saturacao_alvo / float(saturacao_atual)
        saturacao = max(faixa_saturacao[0], min(faixa_saturacao[1], bruto))

    return {"brilho": round(brilho, 4), "saturacao": round(saturacao, 3)}


def sugerir(perfil, nome, base):
    """Perfil medido -> um template, a partir de `base`.

    **So entra no template o que foi medido e tem variacao.** O volume ficou de
    fora de proposito: nos 15 videos medidos em 02/09/2026 ele variou 1,6 dB no
    total, com os picos dentro de 0,9 dB — isso e a normalizacao de sonoridade
    do proprio Instagram, nao escolha de quem edita. Derivar um alvo de audio
    dali seria lavar um artefato de plataforma como se fosse padrao do nicho.

    O ritmo de corte tambem nao entra: o editor aplica moldura, ele nao remonta
    o video. O numero vai no `_leia`, para ser lido por gente.
    """
    import copy
    novo = copy.deepcopy(base)
    novo["nome"] = nome

    quantos = perfil.get("quantos") or 0
    dominante = perfil.get("proporcao_dominante")
    sem_tarja = perfil.get("sem_tarja") or 0
    com_tarja = perfil.get("com_tarja") or 0

    # Proporcao: se os medidos postam em 9:16 e sem tarja, eles preenchem a
    # tela. O molde e esse.
    video = novo.setdefault("video", {})
    if dominante == "9:16" and sem_tarja > com_tarja:
        video["ajuste"] = PREENCHER_SUGERIDO
        video["topo"] = 0
        video["altura"] = novo["canvas"]["altura"]
        video["margem_lateral"] = 0
    else:
        video["ajuste"] = "desfoque"

    brilho = (perfil.get("brilho") or (None, None, None))[1]
    saturacao = (perfil.get("saturacao") or (None, None, None))[1]
    novo["cor"] = {
        "_leia": "Alvo medido no nicho. O editor mede o SEU video e calcula a "
                 "diferenca sozinho — estes numeros sao o destino, nao o ajuste.",
        "igualar": True,
        "brilho_alvo": brilho,
        "saturacao_alvo": saturacao,
    }

    corte = (perfil.get("cortes_por_minuto") or (None, None, None))
    duracao = (perfil.get("duracao_s") or (None, None, None))
    novo["_leia"] = (
        "Gerado por `pipeline.py medir --sugerir` a partir de %d video(s) "
        "medido(s). O que a maquina NAO faz: cortar. Os medidos cortam %s vezes "
        "por minuto (de %s a %s) e duram %ss na mediana — isso e para voce "
        "gravar diferente, nao para o editor aplicar. O volume ficou de fora "
        "porque nos medidos ele variou so 1,6 dB no total, o que e a "
        "normalizacao do Instagram e nao escolha de quem edita."
        % (quantos, corte[1], corte[0], corte[2], duracao[1]))

    return novo


PREENCHER_SUGERIDO = "preencher"


def perfil_do_conjunto(perfis):
    """Varios videos -> a faixa em que eles vivem.

    Devolve quartis, nao media. E devolve `quantos` junto, sempre: uma faixa
    tirada de 3 videos e uma faixa tirada de 300 se leem de um jeito muito
    diferente, e omitir o tamanho da amostra e o jeito mais facil de fazer
    numero pequeno parecer conclusao.
    """
    validos = [p for p in perfis if p]
    if not validos:
        return {"quantos": 0}

    def colher(caminho):
        valores = []
        for perfil in validos:
            no = perfil
            for chave in caminho:
                no = (no or {}).get(chave)
            if isinstance(no, (int, float)):
                valores.append(float(no))
        return valores

    proporcoes = {}
    for perfil in validos:
        nome = (perfil.get("ficha") or {}).get("proporcao")
        if nome:
            proporcoes[nome] = proporcoes.get(nome, 0) + 1

    com_tarja = [p.get("tem_tarja") for p in validos if p.get("tem_tarja") is not None]

    return {
        "quantos": len(validos),
        "proporcoes": dict(sorted(proporcoes.items(), key=lambda p: -p[1])),
        "proporcao_dominante": max(proporcoes, key=proporcoes.get) if proporcoes else None,
        "com_tarja": sum(1 for t in com_tarja if t),
        "sem_tarja": sum(1 for t in com_tarja if not t),
        "duracao_s": quartis(colher(("ficha", "duracao_s"))),
        "cortes_por_minuto": quartis(colher(("cortes", "por_minuto"))),
        "segundos_por_corte": quartis(colher(("cortes", "segundos_por_corte"))),
        "brilho": quartis(colher(("imagem", "brilho"))),
        "saturacao": quartis(colher(("imagem", "saturacao"))),
        "volume_medio_db": quartis(colher(("audio", "volume_medio_db"))),
    }
