"""Tem gente na tela? — o unico lugar do projeto que usa modelo treinado.

**Por que existe.** A camada de visao em `quadros.py` responde "ha estrutura",
"ha movimento", "ha texto numa faixa". Nao responde **se ha uma pessoa**, e essa
e uma variavel de construcao de primeira ordem: mostrar a cara e nao mostrar sao
duas receitas diferentes de video, e a diferenca e visivel a olho nu e invisivel
para qualquer conta sobre pixel bruto.

Medido em 03/09/2026 nos 15 videos — fracao das amostras com rosto na tela,
depois do teto de area (ver AREA_MAXIMA):

    receitas ............. 0,95 · 0,70 · 0,50 · 0,45
    premiere ............. 0,78
    receitasdepai ........ 0,62 · 0,62 · 0,59 · 0,46 · 0,26
    receitasaprenda ...... 0,10 · 0,09 · 0,05 · 0,03 · 0,00   <- nao mostra gente

A separacao e limpa, e fecha com o resto: o mesmo perfil que nao mostra a cara e
o que corta EM CIMA da propria fala (92%, 82%, 73% dos cortes sobre palavra).
Narracao por cima, sem rosto, ritmo imposto — e um metodo de edicao inteiro, e
agora ele tem numero.

**O que este modulo NAO faz, e a distincao importa.** Ele detecta que ha um
rosto e onde. Ele **nao identifica de quem e** — nao ha reconhecimento, nao ha
comparacao entre videos, nao ha vetor de identidade. A restricao do projeto e
"so leitura, so perfil publico", e ela nao cobre biometria; detectar presenca de
pessoa e medir enquadramento, identificar pessoa seria outra coisa e nao entra.

**O modelo.** `Ultra-Light-Fast-Generic-Face-Detector` (version-RFB-320), 1,2 MB,
do repositorio oficial `onnx/models`, licenca MIT. Baixado em 03/09/2026 para
`modelos/`, que e ignorada pelo git — o repositorio e publico e binario de
terceiro nao entra nele. O `preparar.py` explica como baixar de novo.

    entrada: (1, 3, 240, 320) RGB, (x - 127) / 128
    saidas:  scores (1, 4420, 2) e boxes (1, 4420, 4), ja em canto normalizado

**Custo medido: 0,016 s por quadro** nesta maquina, sem GPU. A 1 amostra por
segundo, um video de 72 s custa 1,2 s — menos que o `ebur128`.

**Impuro de proposito, e isolado por isso.** Este e o unico modulo que carrega
peso de terceiro. `quadros.py` continua sendo conta que da para ler; o que nao
da para auditar mora aqui, sozinho, e tudo que ele devolve pode ser conferido
contra `quadros.pele()`, que e conta e nao modelo.
"""

from pathlib import Path

import numpy as np

# O tamanho que o modelo espera. 4:3, enquanto os videos sao 9:16 — ver
# `_preparar`, que e onde essa briga e resolvida.
LARGURA_DO_MODELO = 320
ALTURA_DO_MODELO = 240

CONFIANCA_MINIMA = 0.7
# Duas caixas que se sobrepoem tanto assim sao o mesmo rosto.
SOBREPOSICAO_MAXIMA = 0.4

# Caixa maior que esta fracao do quadro nao e rosto — e o teto que existe
# porque CONFIANCA NAO BASTA, e isso foi verificado olhando o quadro.
#
# Em 03/09/2026 desenhei a caixa em cima do quadro e abri a imagem. O modelo
# deu **0,93 de confianca num liquidificador**, e 0,78 em outro. Nenhum limiar
# de confianca resolveria: o modelo esta seguro e errado ao mesmo tempo.
#
# O que separa e o TAMANHO. Verificado nos dois sentidos, com o olho:
#
#     rostos de verdade ....... 0,032 · 0,039 · 0,157 · 0,166
#     liquidificadores ........ 0,291 · 0,319 · 0,324 · 0,485
#
# Ha um vao limpo entre 0,17 e 0,29. O teto em 0,25 mantem os quatro
# verdadeiros — inclusive o close de 0,157, que um teto em 0,15 mataria — e
# descarta os quatro falsos. Nos 15 videos ele derruba 7,7% das deteccoes.
#
# **O preco:** um close-up extremo de verdade, de rosto ocupando mais de um
# quarto do quadro, seria descartado. Em video de receita isso praticamente nao
# acontece; num nicho de "talking head" aconteceria, e ai este numero precisa
# ser recalibrado olhando quadro do nicho novo — nao chutando outro valor.
AREA_MAXIMA = 0.25

ARQUIVO_PADRAO = "version-RFB-320.onnx"


class ErroDeModelo(Exception):
    """O modelo nao esta na maquina, ou nao carrega."""


def caminho_do_modelo(raiz):
    return Path(raiz) / "modelos" / ARQUIVO_PADRAO


def carregar_modelo(caminho):
    """Abre a sessao do onnxruntime. Espelha `fala.carregar_modelo`.

    Ausente nao e falha silenciosa: o `medir --nivel 2` para com instrucao, do
    mesmo jeito que `midia.achar_ffmpeg` faz quando o ffmpeg nao esta.
    """
    caminho = Path(caminho)
    if not caminho.is_file():
        raise ErroDeModelo(
            "Nao achei o modelo de rosto em %s.\n"
            "Ele nao vai no git (1,2 MB de binario, e o repositorio e publico).\n"
            "Para baixar:\n"
            "  curl -L -o %s \\\n"
            "    https://media.githubusercontent.com/media/onnx/models/main/"
            "validated/vision/body_analysis/ultraface/models/%s"
            % (caminho, caminho, ARQUIVO_PADRAO))

    try:
        import onnxruntime as ort
    except ImportError:
        raise ErroDeModelo("O onnxruntime nao esta instalado no .venv.")

    # O export e antigo e declara os pesos como entradas do grafo, o que gera
    # centenas de avisos por sessao. Eles nao dizem nada sobre esta maquina.
    ort.set_default_logger_severity(4)
    try:
        return ort.InferenceSession(str(caminho),
                                    providers=["CPUExecutionProvider"])
    except Exception as erro:                      # noqa: BLE001
        raise ErroDeModelo("O modelo em %s nao carregou: %s" % (caminho, erro))


# ------------------------------------------------------------- preparacao


def _redimensionar(quadro, largura, altura):
    """Vizinho mais proximo, so com indexacao. Sem cv2 e sem pillow.

    Interpolacao melhor nao muda o resultado aqui: o destino tem 320x240 e a
    origem e maior, entao a conta e reducao — e para reducao o vizinho mais
    proximo perde detalhe fino, que e justamente o que o detector de rosto nao
    usa (ele procura a forma da cara, nao a textura da pele).
    """
    altura_origem, largura_origem = quadro.shape[:2]
    ys = (np.arange(altura) * altura_origem // altura).clip(0, altura_origem - 1)
    xs = (np.arange(largura) * largura_origem // largura).clip(0, largura_origem - 1)
    return quadro[ys][:, xs]


def _preparar(quadro):
    """Poe o quadro no formato do modelo, com TARJA e nao esmagado.

    O modelo quer 4:3 e o Reels e 9:16. Esmagar comprime a cara na horizontal
    quase pela metade, e o detector foi treinado em rosto de proporcao normal.

    **Medido, nao suposto.** Rodando os dois nos 15 videos, quadro a quadro:

        esmagado ....... 478 quadros com rosto
        com tarja ...... 527 quadros com rosto

    E a diferenca nao esta espalhada: ela se concentra nos videos onde o rosto
    e pequeno. No `DccWVIXpdeo` foram 2 contra 15 — esmagar perdia sete em cada
    oito. Um detector que so acha rosto grande responderia a pergunta errada.
    """
    altura, largura = quadro.shape[:2]
    escala = min(LARGURA_DO_MODELO / largura, ALTURA_DO_MODELO / altura)
    nova_largura = max(int(largura * escala), 1)
    nova_altura = max(int(altura * escala), 1)

    # Cinza medio e nao preto: 127 e o proprio ponto zero da normalizacao
    # `(x - 127) / 128`, entao a tarja entra na rede como zero em vez de como
    # uma borda forte que ela poderia confundir com estrutura.
    tela = np.full((ALTURA_DO_MODELO, LARGURA_DO_MODELO, 3), 127, dtype=np.uint8)
    x = (LARGURA_DO_MODELO - nova_largura) // 2
    y = (ALTURA_DO_MODELO - nova_altura) // 2
    tela[y:y + nova_altura, x:x + nova_largura] = _redimensionar(
        quadro, nova_largura, nova_altura)

    normalizado = (tela.astype(np.float32) - 127.0) / 128.0
    return (np.transpose(normalizado, (2, 0, 1))[None, ...],
            {"escala": escala, "x": x, "y": y,
             "largura": nova_largura, "altura": nova_altura})


def _sem_tarja(caixa, tarja):
    """Desfaz a tarja: a caixa volta para coordenada 0..1 do quadro original.

    Sem isto, `fracao_do_quadro` mediria a cara contra a tela do modelo, e nao
    contra o video — e o numero pareceria certo estando errado.
    """
    x1 = (caixa[0] * LARGURA_DO_MODELO - tarja["x"]) / max(tarja["largura"], 1)
    y1 = (caixa[1] * ALTURA_DO_MODELO - tarja["y"]) / max(tarja["altura"], 1)
    x2 = (caixa[2] * LARGURA_DO_MODELO - tarja["x"]) / max(tarja["largura"], 1)
    y2 = (caixa[3] * ALTURA_DO_MODELO - tarja["y"]) / max(tarja["altura"], 1)
    return [float(np.clip(v, 0.0, 1.0)) for v in (x1, y1, x2, y2)]


def _juntar_sobrepostas(caixas, confiancas, limiar=SOBREPOSICAO_MAXIMA):
    """Supressao de nao-maximos. Mantem a caixa mais confiante de cada grupo."""
    ordem = confiancas.argsort()[::-1]
    guardadas = []
    while len(ordem):
        atual = ordem[0]
        guardadas.append(atual)
        if len(ordem) == 1:
            break
        resto = ordem[1:]
        x1 = np.maximum(caixas[atual, 0], caixas[resto, 0])
        y1 = np.maximum(caixas[atual, 1], caixas[resto, 1])
        x2 = np.minimum(caixas[atual, 2], caixas[resto, 2])
        y2 = np.minimum(caixas[atual, 3], caixas[resto, 3])
        intersecao = np.clip(x2 - x1, 0, None) * np.clip(y2 - y1, 0, None)
        area_atual = ((caixas[atual, 2] - caixas[atual, 0])
                      * (caixas[atual, 3] - caixas[atual, 1]))
        area_resto = ((caixas[resto, 2] - caixas[resto, 0])
                      * (caixas[resto, 3] - caixas[resto, 1]))
        uniao = np.maximum(area_atual + area_resto - intersecao, 1e-9)
        ordem = resto[(intersecao / uniao) < limiar]
    return guardadas


# ---------------------------------------------------------------- deteccao


def detectar_no_quadro(sessao, quadro, confianca=CONFIANCA_MINIMA,
                       area_maxima=AREA_MAXIMA):
    """Os rostos de um quadro. Lista de `{confianca, caixa, area}`, em 0..1."""
    entrada, tarja = _preparar(quadro)
    pontos, caixas = sessao.run(None, {sessao.get_inputs()[0].name: entrada})

    # A coluna 1 e "e rosto"; a 0 e "e fundo".
    confiancas = pontos[0][:, 1]
    passam = confiancas > confianca
    if not passam.any():
        return []

    candidatas = caixas[0][passam]
    notas = confiancas[passam]

    achados = []
    for i in _juntar_sobrepostas(candidatas, notas):
        x1, y1, x2, y2 = _sem_tarja(candidatas[i], tarja)
        area = max(x2 - x1, 0.0) * max(y2 - y1, 0.0)
        # O teto entra DEPOIS da supressao e depois de desfazer a tarja: antes
        # disso a area estaria medida contra a tela do modelo, e nao contra o
        # video. Ver AREA_MAXIMA — nao e defesa teorica, e liquidificador.
        if area > area_maxima:
            continue
        achados.append({"confianca": round(float(notas[i]), 3),
                        "caixa": [x1, y1, x2, y2],
                        "area": round(area, 4)})
    return achados


def medidas(sessao, quadros, instantes_ms, confianca=CONFIANCA_MINIMA):
    """Uma linha por amostra, pronta para `video_samples`.

    `fracao_do_quadro` e a area do MAIOR rosto, nao a soma: a pergunta e "o
    rosto domina o enquadramento", e somar duas pessoas pequenas daria o mesmo
    numero de uma cara grande, que e outra construcao.
    """
    saida = []
    for indice, instante in enumerate(instantes_ms):
        if indice >= len(quadros):
            break
        achados = detectar_no_quadro(sessao, quadros[indice], confianca)
        maior = max((achado["area"] for achado in achados), default=0.0)
        saida.append({
            "instante_ms": int(instante),
            "rostos": len(achados),
            "fracao_do_rosto": round(maior, 4) if achados else 0.0,
        })
    return saida


def resumo(medidas_):
    """A leitura do conjunto: o vídeo mostra gente, e quanto?

    `fracao_com_rosto` e a fracao das AMOSTRAS em que ha rosto — nao a fracao do
    tempo, porque a grade pode nao ser uniforme. Com a grade uniforme (que e o
    caso) as duas coincidem.
    """
    if not medidas_:
        return {"fracao_com_rosto": None, "rostos_no_pico": None,
                "fracao_do_rosto_mediana": None, "amostras": 0}

    com_rosto = [m for m in medidas_ if m["rostos"] > 0]
    areas = sorted(m["fracao_do_rosto"] for m in com_rosto)
    return {
        "fracao_com_rosto": round(len(com_rosto) / len(medidas_), 3),
        "rostos_no_pico": max(m["rostos"] for m in medidas_),
        "fracao_do_rosto_mediana": (round(areas[len(areas) // 2], 4)
                                    if areas else None),
        "amostras": len(medidas_),
    }
