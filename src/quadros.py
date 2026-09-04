"""O que se ve nos quadros, e que nenhum numero do ffmpeg mostra sozinho.

O `signalstats` responde "quanto brilho tem este quadro". Nao responde "tem
texto escrito na tela", "este plano ja apareceu antes" nem "o assunto esta
centrado" — e essas sao perguntas sobre CONSTRUCAO, que e a promessa do
projeto. Elas precisam do pixel, nao do resumo do pixel.

**So funcao pura.** Entra um tensor de quadros ja reduzidos, sai dicionario.
Quem decodifica e `midia.ler_quadros`. Isso permite conferir os detectores com
imagem sintetica, sem ter mp4 na maquina — que e como `test_quadros.py`
funciona.

**Sem dependencia nova.** `numpy` ja estava no `.venv` como transitiva do
faster-whisper; em 03/09/2026 foi promovido a dependencia direta no
`requirements.txt`, junto com o `av`. Nada foi baixado. Nao ha opencv, nao ha
pillow, nao ha scipy, e nao ha modelo treinado: a maquina nao tem GPU, e o
custo medido da derivacao inteira sobre 102 quadros foi de 0,27 segundos.

O QUE ISTO NAO E. Nao e OCR: o detector abaixo acha *estrutura de alta
frequencia numa faixa horizontal*, e nao le o que esta escrito. Grade, teclado
e multidao tambem acendem. O que separa texto do resto e o comportamento no
tempo, e e por isso que o detector olha a faixa ao longo do video em vez de
quadro a quadro.
"""

import numpy as np

# Em quantas faixas horizontais o quadro e dividido. Dez porque a headline
# costuma viver na primeira e a legenda queimada na oitava — medido: o
# `templates/desfoque.json` poe a legenda em y=1400 de 1920, que e 72,9% da
# altura, ou seja a faixa 7.
FAIXAS = 10

# Uma faixa esta "acesa" quando tem esta razao a mais de estrutura que a
# mediana das faixas DO MESMO QUADRO.
#
# Relativo ao proprio quadro, nunca absoluto: um video escuro e um video claro
# tem energia de borda em escalas diferentes, e um limiar fixo classificaria o
# claro inteiro como texto. Foi assim que o experimento de 03/09 funcionou.
#
# O valor sai do gabarito real. Comparando `dados/gravacoes/abertura.mp4` com
# `saida/editados/abertura.mp4` — o mesmo video depois de receber headline e
# legenda queimada:
#
#     fonte:    5,7  9,1 11,1 13,9 10,3  8,7 12,7 14,4 11,5 10,5  (mediana 10,8)
#     editado: 22,7  5,3  8,8 11,8 10,9  8,5 13,6 24,1  8,4  5,0  (mediana  9,9)
#
# A 1,7 o teto da fonte (14,4) fica abaixo do corte (18,4) e nada acende; no
# editado as faixas 0 e 7 passam do corte (16,8) e as outras oito nao.
RAZAO_DE_TEXTO = 1.7

# Menos que isto e cintilacao, nao texto. Ninguem poe uma headline no ar por
# meio segundo.
AMOSTRAS_MINIMAS_DE_TEXTO = 2

# E a faixa so conta como tendo texto se ficar acesa nesta fracao do video.
#
# ESTE E O DISCRIMINANTE, e ele so apareceu medindo. A razao de energia sozinha
# nao separa: rodada em 03/09 contra o gabarito, ela acusou texto nas faixas 1,
# 3, 6 e 7 do video FONTE, que nao tem texto nenhum. Estrutura fina passageira
# — um objeto detalhado entrando no quadro — acende uma faixa por alguns
# quadros e some.
#
# O que separa e a PERSISTENCIA, e a distancia entre os dois casos e enorme:
#
#     fonte   (sem texto): faixas acesas em 4, 4, 6 e 11 de 58 quadros (7%-19%)
#     editado (com texto): faixa 0 em 57 de 58 (98%), faixa 7 em 51 (88%)
#
# A 0,35 os dois lados ficam separados por uma margem larga, e a faixa 6 do
# editado (9 de 58, 16%) tambem sai — ela e vazamento da legenda vizinha, nao
# uma segunda legenda.
#
# O PRECO, declarado: texto que aparece em menos de um terco do video nao e
# acusado. E a troca escolhida de proposito — dizer "tem texto" onde nao ha
# envenena a evidencia para sempre, enquanto nao acusar um cartaz de tres
# segundos deixa a coluna em NULL, que e "nao sei", e nao uma afirmacao falsa.
FRACAO_MINIMA_DE_TEXTO = 0.35

# Duas amostras sao o mesmo plano quando os histogramas se parecem tanto assim.
# Medido em 03/09: num video de 50s, a similaridade entre amostras distantes
# ficou em 0,46 na media e chegou a 0,965 quando o video voltava ao mesmo
# enquadramento.
SIMILARIDADE_DE_PLANO = 0.80

_BINS = 8  # 8x8x8 = 512 dimensoes por quadro. Andaime: nao vai para o banco.


def _cinza(quadros):
    """(N, A, L, 3) uint8 -> (N, A, L) float32. Media dos canais, sem peso.

    Sem peso de luminancia de proposito: aqui a pergunta e "ha estrutura", nao
    "quao claro e". Ponderar acharia menos borda em texto azul que em amarelo.
    """
    return np.asarray(quadros, dtype=np.float32).mean(axis=3)


def energia_de_borda(quadros):
    """Quanta estrutura fina tem cada quadro, no todo e por faixa.

    Devolve `(globais, faixas)`: um numero por quadro, e uma matriz
    (N, FAIXAS) de cima para baixo.

    A conta e a soma dos gradientes absolutos em x e y — texto tem borda em
    todas as direcoes, e por isso salta contra fundo liso ou desfocado.
    """
    cinza = _cinza(quadros)
    if cinza.size == 0:
        return np.zeros(0), np.zeros((0, FAIXAS))

    dx = np.abs(np.diff(cinza, axis=2))[:, :-1, :]
    dy = np.abs(np.diff(cinza, axis=1))[:, :, :-1]
    energia = dx.mean(axis=2) + dy.mean(axis=2)   # (N, altura-1)

    altura = energia.shape[1] // FAIXAS
    if altura < 1:
        faixas = np.repeat(energia.mean(axis=1, keepdims=True), FAIXAS, axis=1)
    else:
        faixas = np.stack(
            [energia[:, i * altura:(i + 1) * altura].mean(axis=1)
             for i in range(FAIXAS)], axis=1)
    return energia.mean(axis=1), faixas


def centro_de_massa(quadros):
    """Onde vive o assunto, 0..1 em cada eixo. Devolve (N, 2).

    E o centroide da energia de borda, nao do brilho: uma parede branca tem
    brilho e nao tem assunto. Responde "o rodape esta livre?", que e a pergunta
    que decide onde a legenda cabe sem tapar nada.
    """
    cinza = _cinza(quadros)
    if cinza.size == 0:
        return np.zeros((0, 2))

    dx = np.abs(np.diff(cinza, axis=2))[:, :-1, :]
    dy = np.abs(np.diff(cinza, axis=1))[:, :, :-1]
    peso = dx + dy                                   # (N, A-1, L-1)

    total = peso.sum(axis=(1, 2))
    altura, largura = peso.shape[1], peso.shape[2]
    eixo_y = np.arange(altura, dtype=np.float32).reshape(1, -1)
    eixo_x = np.arange(largura, dtype=np.float32).reshape(1, -1)

    with np.errstate(invalid="ignore", divide="ignore"):
        y = (peso.sum(axis=2) * eixo_y).sum(axis=1) / total / max(altura - 1, 1)
        x = (peso.sum(axis=1) * eixo_x).sum(axis=1) / total / max(largura - 1, 1)

    # Quadro liso nao tem centro de massa. NaN vira None mais tarde, nunca 0,5:
    # 0,5 afirmaria "centrado", que e outra coisa.
    return np.stack([x, y], axis=1)


def histogramas(quadros):
    """Um histograma 3D normalizado por quadro. (N, 512).

    E **andaime de calculo**: existe para medir semelhanca entre planos e nao
    vai para o banco. Guardar 512 numeros por quadro seriam 1,8 GB em dez mil
    videos para responder uma pergunta que cabe em duas colunas.
    """
    arranjo = np.asarray(quadros, dtype=np.uint8)
    if arranjo.size == 0:
        return np.zeros((0, _BINS ** 3))

    reduzido = (arranjo // (256 // _BINS)).astype(np.int32)
    indices = (reduzido[..., 0] * _BINS * _BINS
               + reduzido[..., 1] * _BINS
               + reduzido[..., 2]).reshape(len(arranjo), -1)

    contagem = np.stack([np.bincount(linha, minlength=_BINS ** 3)
                         for linha in indices]).astype(np.float32)
    soma = contagem.sum(axis=1, keepdims=True)
    return contagem / np.where(soma == 0, 1, soma)


def similaridade(histogramas_):
    """Matriz (N, N) de 0 a 1. 1 e o mesmo enquadramento.

    Intersecao de histogramas: `1 - metade da distancia L1`. Sem scipy, sem
    k-means — a conta inteira e uma subtracao e uma soma.
    """
    if len(histogramas_) == 0:
        return np.zeros((0, 0))
    diferenca = np.abs(histogramas_[:, None, :] - histogramas_[None, :, :])
    return 1.0 - 0.5 * diferenca.sum(axis=2)


def agrupar_planos(histogramas_, limiar=SIMILARIDADE_DE_PLANO):
    """Numera os quadros por enquadramento. Devolve uma lista de inteiros.

    Dois quadros com o mesmo numero sao o mesmo plano — e ver o numero VOLTAR
    depois de outro e o que revela a receita "cabeca falante + b-roll
    intercalado", que hoje e invisivel para o banco.

    Agrupamento guloso e deterministico: cada quadro entra no primeiro grupo
    cujo representante ele reconhece. Guloso porque o resultado precisa ser o
    mesmo em toda rodada — a mesma razao pela qual `grafo.py` recusa
    comunidade com semente aleatoria.
    """
    if len(histogramas_) == 0:
        return []

    representantes = []
    grupos = []
    for histograma in histogramas_:
        achou = None
        for numero, representante in enumerate(representantes):
            if 1.0 - 0.5 * np.abs(histograma - representante).sum() >= limiar:
                achou = numero
                break
        if achou is None:
            achou = len(representantes)
            representantes.append(histograma)
        grupos.append(achou)
    return grupos


# ------------------------------------------------------- o que vira linha


def medidas(quadros, instantes_ms):
    """As colunas do Nivel 1, uma por amostra, prontas para `video_samples`.

    As chaves sao as mesmas que `formato.serie()` usa, para as duas metades se
    juntarem por `instante_ms` sem tradutor no meio.
    """
    globais, faixas = energia_de_borda(quadros)
    centros = centro_de_massa(quadros)

    saida = []
    for indice, instante in enumerate(instantes_ms):
        if indice >= len(globais):
            break
        x, y = centros[indice]
        saida.append({
            "instante_ms": int(instante),
            "energia_de_borda": round(float(globais[indice]), 3),
            "faixas_de_borda": [round(float(v), 3) for v in faixas[indice]],
            "centro_x": None if np.isnan(x) else round(float(x), 4),
            "centro_y": None if np.isnan(y) else round(float(y), 4),
        })
    return saida


def eventos_de_texto(medidas_, razao=RAZAO_DE_TEXTO,
                     minimo=AMOSTRAS_MINIMAS_DE_TEXTO,
                     fracao=FRACAO_MINIMA_DE_TEXTO):
    """Quando entrou e saiu texto, e em que faixa.

    Sao DUAS peneiras, e a segunda e a que faz o detector valer alguma coisa:

    1. **por quadro** — uma faixa esta acesa quando tem `razao` vezes mais
       estrutura que a mediana das faixas do MESMO quadro. Relativo, porque
       video escuro e video claro vivem em escalas diferentes;
    2. **pelo video inteiro** — a faixa so conta como tendo texto se ficar
       acesa em pelo menos `fracao` das amostras. Sem esta, o detector acusou
       texto num video que nao tem, em 03/09 (ver `FRACAO_MINIMA_DE_TEXTO`).

    A faixa aprovada vira um ou mais eventos, um por trecho contiguo, e um
    trecho precisa de `minimo` amostras seguidas — o instante continua sendo
    observado, nao inferido.

    Cada faixa e um evento seu. Somar as faixas esconderia a diferenca que
    interessa: headline em cima e legenda embaixo sao duas construcoes, nao uma.
    """
    if not medidas_:
        return []

    acesas = []
    for medida in medidas_:
        faixas = medida.get("faixas_de_borda") or []
        if not faixas:
            acesas.append(set())
            continue
        corte = float(np.median(faixas)) * razao
        # `valor > 0` nao e detalhe defensivo, e a regra. Num quadro chapado —
        # cartela, fade para preto, tela branca — TODAS as faixas valem zero, a
        # mediana vale zero, e `valor >= 0` acenderia as dez de uma vez. Um
        # video com uma cartela no meio ganharia dez eventos de texto onde nao
        # ha texto nenhum.
        #
        # E preciso ser `> 0` e nao um piso absoluto: uma cartela COM titulo e
        # justamente o caso de mediana zero com uma faixa alta, e ela tem de
        # continuar sendo detectada. Sem estrutura, nada; com estrutura em uma
        # faixa so, essa faixa.
        acesas.append({i for i, valor in enumerate(faixas)
                       if valor > 0 and valor >= corte})

    # A peneira do video inteiro, antes de olhar trecho nenhum.
    minimo_de_quadros = fracao * len(acesas)
    aprovadas = {faixa for faixa in range(FAIXAS)
                 if sum(faixa in ligadas for ligadas in acesas)
                 >= minimo_de_quadros}

    achados = []
    for faixa in sorted(aprovadas):
        inicio = None
        for indice, ligadas in enumerate(acesas):
            if faixa in ligadas and inicio is None:
                inicio = indice
            elif faixa not in ligadas and inicio is not None:
                achados.extend(_fechar_texto(medidas_, faixa, inicio, indice,
                                             minimo))
                inicio = None
        if inicio is not None:
            achados.extend(_fechar_texto(medidas_, faixa, inicio,
                                         len(acesas), minimo))

    achados.sort(key=lambda e: (e["inicio_ms"], e["faixa"]))
    return achados


def _fechar_texto(medidas_, faixa, inicio, fim, minimo):
    """Um trecho aceso vira evento, se durou o bastante."""
    if fim - inicio < minimo:
        return []
    forcas = [medidas_[i]["faixas_de_borda"][faixa] for i in range(inicio, fim)]
    # O fim e o instante da amostra seguinte ao ultimo aceso; na ultima amostra,
    # o proprio instante dela. Nao inventa duracao que nao foi observada.
    fim_ms = (medidas_[fim]["instante_ms"] if fim < len(medidas_)
              else medidas_[fim - 1]["instante_ms"])
    return [{
        "tipo": "texto",
        "inicio_ms": medidas_[inicio]["instante_ms"],
        "fim_ms": fim_ms,
        "forca": round(float(np.median(forcas)), 3),
        "faixa": faixa,
    }]


def eventos_de_plano(grupos, instantes_ms):
    """Cada trecho contiguo do mesmo enquadramento vira um evento `plano`."""
    if not grupos:
        return []

    achados = []
    inicio = 0
    for indice in range(1, len(grupos) + 1):
        if indice == len(grupos) or grupos[indice] != grupos[inicio]:
            fim_ms = (int(instantes_ms[indice]) if indice < len(instantes_ms)
                      else int(instantes_ms[-1]))
            achados.append({
                "tipo": "plano",
                "inicio_ms": int(instantes_ms[inicio]),
                "fim_ms": fim_ms,
                "forca": None,
                "grupo_de_plano": int(grupos[inicio]),
            })
            inicio = indice
    return achados


def pele(quadros):
    """A fracao de cada quadro em tom de pele. Uma medida por quadro.

    E o **controle grátis** do detector de rosto: `rosto.py` carrega um modelo
    de terceiro que ninguem consegue auditar, e isto aqui e uma desigualdade
    aritmetica que qualquer um le em trinta segundos. Se os dois concordarem, o
    numero do modelo ganhou credibilidade; se discordarem, ha o que investigar
    antes de confiar nele.

    A regra e a classica em YCbCr — pele humana ocupa uma faixa estreita de
    crominancia que quase nao muda com o tom da pessoa, porque o que varia entre
    peles claras e escuras e sobretudo a LUMINANCIA, e essa fica de fora da
    conta de proposito.

    **O que ela erra, e erra muito:** madeira, pao, papelao, areia e parede bege
    caem na mesma faixa. Numa cozinha isso e o cenario inteiro. Por isso ela e
    controle e piso — nunca substituta do detector.
    """
    arranjo = np.asarray(quadros, dtype=np.float32)
    if arranjo.size == 0:
        return np.zeros(0)

    r, g, b = arranjo[..., 0], arranjo[..., 1], arranjo[..., 2]
    cb = 128.0 - 0.168736 * r - 0.331264 * g + 0.5 * b
    cr = 128.0 + 0.5 * r - 0.418688 * g - 0.081312 * b

    dentro = ((cb >= 77) & (cb <= 127) & (cr >= 133) & (cr <= 173))
    return dentro.mean(axis=(1, 2))


def paleta(quadros, quantas=3):
    """As cores mais presentes no video inteiro, em #RRGGBB.

    Vai para o resumo, nunca para a serie: paleta por amostra so responderia
    "a paleta mudou", que ja e o sinal de plano.
    """
    arranjo = np.asarray(quadros, dtype=np.uint8)
    if arranjo.size == 0:
        return []

    largura_do_balde = 256 // 4
    reduzido = (arranjo // largura_do_balde).astype(np.int32)
    indices = (reduzido[..., 0] * 16 + reduzido[..., 1] * 4
               + reduzido[..., 2]).ravel()
    contagem = np.bincount(indices, minlength=64)

    cores = []
    for balde in np.argsort(contagem)[::-1][:quantas]:
        if contagem[balde] == 0:
            continue
        r, g, b = balde // 16, (balde // 4) % 4, balde % 4
        meio = largura_do_balde // 2
        cores.append("#%02X%02X%02X" % (r * largura_do_balde + meio,
                                        g * largura_do_balde + meio,
                                        b * largura_do_balde + meio))
    return cores
