"""Confere os detectores que olham o pixel.

**Nao decodifica video.** As imagens abaixo sao construidas com numpy, o que
permite saber a resposta certa ANTES de rodar o detector — que e a unica forma
honesta de testar visao computacional. O gabarito de video de verdade existe e
esta descrito no fim deste arquivo, mas ele exige mp4 na maquina.

O que se testa aqui e onde detector de imagem erra de verdade:

- **o limiar absoluto.** Video escuro e video claro tem energia de borda em
  escalas diferentes. Um corte fixo classificaria o claro inteiro como texto,
  e por isso tudo aqui e relativo ao proprio quadro.
- **o falso positivo persistente.** Estrutura fina passageira acende uma faixa
  por alguns quadros. Se isso virar "texto", a evidencia fica envenenada para
  sempre — e foi exatamente o que aconteceu na primeira versao.
- **zero contra nao sei.** Quadro liso nao tem centro de massa. Devolver 0,5
  afirmaria "centrado", que e outra coisa.

    .venv\\Scripts\\python.exe tests\\test_quadros.py
"""

import sys
from pathlib import Path

import numpy as np

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "src"))

import quadros

falhas = []


def conferir(descricao, obtido, esperado):
    if obtido == esperado:
        print("  ok   %s" % descricao)
    else:
        print("  FALHOU  %s\n         esperado: %r\n         obtido:   %r"
              % (descricao, esperado, obtido))
        falhas.append(descricao)


def conferir_que(descricao, condicao):
    if condicao:
        print("  ok   %s" % descricao)
    else:
        print("  FALHOU  %s" % descricao)
        falhas.append(descricao)


ALTURA, LARGURA = 320, 180


def liso(valor=120):
    """Um quadro de cor chapada. Sem borda nenhuma."""
    return np.full((ALTURA, LARGURA, 3), valor, dtype=np.uint8)


def com_listras(faixa, valor=120):
    """Um quadro liso com listras finas numa faixa horizontal.

    Listra alternada de um pixel e o que mais se parece com texto para um
    detector de borda: muita transicao clara-escura num pedaco pequeno.

    A geometria segue a do detector, e nao `ALTURA // FAIXAS`. A diferenca e de
    uma linha — a energia de borda vive num arranjo de `ALTURA - 1` linhas,
    porque o gradiente consome uma —, e a listra da faixa 7 desenhada pela
    conta ingenua vazava para a faixa 8. Isso apareceu como falha aqui, e a
    culpa era da imagem de teste, nao do detector.

    A listra fica no MIOLO da faixa, e nao coladas nas bordas, pelo mesmo
    motivo: texto de verdade tambem tem margem.
    """
    quadro = liso(valor)
    altura_da_faixa = (ALTURA - 1) // quadros.FAIXAS
    inicio = faixa * altura_da_faixa + 5
    fim = (faixa + 1) * altura_da_faixa - 5
    quadro[inicio:fim:2, :, :] = 255 - valor
    return quadro


print("=== a energia de borda ===")

globais, faixas = quadros.energia_de_borda(np.array([liso()]))
conferir("quadro liso nao tem borda", float(globais[0]), 0.0)
conferir("e sai uma medida por faixa", faixas.shape, (1, quadros.FAIXAS))

globais, faixas = quadros.energia_de_borda(np.array([com_listras(0)]))
conferir_que("listra no topo acende a faixa 0", faixas[0][0] > 0)
conferir_que("e so ela", all(faixas[0][i] == 0 for i in range(1, 10)))

globais, faixas = quadros.energia_de_borda(np.array([com_listras(7)]))
conferir_que("listra embaixo acende a faixa 7", faixas[0][7] > 0)
conferir_que("e nao a 0", faixas[0][0] == 0)

conferir("sem quadro nenhum, sai vazio em vez de erro",
         quadros.energia_de_borda(np.zeros((0, 4, 4, 3)))[1].shape,
         (0, quadros.FAIXAS))


print("\n=== o limiar e relativo ao proprio quadro ===")

# O MESMO desenho, em duas exposicoes. Um limiar absoluto acusaria o claro e
# perderia o escuro; o relativo trata os dois igual, que e o certo — a
# construcao e a mesma, so a luz mudou.
escuro = [com_listras(0, valor=30)] * 10
claro = [com_listras(0, valor=200)] * 10
for rotulo, tensor in (("escuro", escuro), ("claro", claro)):
    medidas = quadros.medidas(np.array(tensor),
                              [i * 500 for i in range(len(tensor))])
    achados = quadros.eventos_de_texto(medidas)
    conferir("video %s: acha a faixa 0" % rotulo,
             sorted({e["faixa"] for e in achados}), [0])


print("\n=== a persistencia: o discriminante que so apareceu medindo ===")

# Este e o bloco que existe por causa de um erro real. A primeira versao usava
# so a razao de energia e acusou texto nas faixas 1, 3, 6 e 7 de um video que
# NAO tem texto — porque estrutura fina passageira acende uma faixa por alguns
# quadros e some. Se alguem tirar a peneira do video inteiro, cai aqui.
passageiro = [liso()] * 16 + [com_listras(3)] * 2 + [liso()] * 2
medidas = quadros.medidas(np.array(passageiro),
                          [i * 500 for i in range(len(passageiro))])
achados = quadros.eventos_de_texto(medidas)
conferir("estrutura em 2 de 20 quadros NAO e texto", achados, [])

permanente = [com_listras(0)] * 18 + [liso()] * 2
medidas = quadros.medidas(np.array(permanente),
                          [i * 500 for i in range(len(permanente))])
achados = quadros.eventos_de_texto(medidas)
conferir("mas em 18 de 20 e", sorted({e["faixa"] for e in achados}), [0])
conferir("e o evento comeca no primeiro quadro aceso",
         achados[0]["inicio_ms"], 0)
conferir("e termina quando o texto sai, nao no fim do video",
         achados[0]["fim_ms"], 9000)

# Headline em cima e legenda embaixo sao DUAS construcoes. Somar as faixas
# esconderia justamente a diferenca que interessa.
duas = [np.maximum(com_listras(0), com_listras(7))] * 20
medidas = quadros.medidas(np.array(duas), [i * 500 for i in range(20)])
achados = quadros.eventos_de_texto(medidas)
conferir("headline e legenda saem como dois eventos",
         sorted({e["faixa"] for e in achados}), [0, 7])


print("\n=== o centro de massa ===")

# Quadro liso nao tem onde o assunto esteja. None e "nao sei"; 0,5 seria
# "centrado", que e uma afirmacao diferente.
medidas = quadros.medidas(np.array([liso()]), [0])
conferir("quadro liso nao tem centro: None, nao 0,5",
         (medidas[0]["centro_x"], medidas[0]["centro_y"]), (None, None))

medidas = quadros.medidas(np.array([com_listras(0)]), [0])
conferir_que("com o desenho no topo, o centro sobe",
             medidas[0]["centro_y"] < 0.2)
medidas = quadros.medidas(np.array([com_listras(9)]), [0])
conferir_que("com o desenho embaixo, desce",
             medidas[0]["centro_y"] > 0.8)


print("\n=== planos e plano repetido ===")

# A receita "cabeca falante + b-roll" e o vídeo VOLTANDO ao mesmo
# enquadramento. Sem agrupar plano, isso e invisivel.
cena_a = np.full((ALTURA, LARGURA, 3), 40, dtype=np.uint8)
cena_b = np.full((ALTURA, LARGURA, 3), 210, dtype=np.uint8)
sequencia = np.array([cena_a, cena_a, cena_b, cena_b, cena_a, cena_a])

hs = quadros.histogramas(sequencia)
conferir("um histograma por quadro", hs.shape, (6, 512))
conferir_que("e cada um soma 1", abs(hs[0].sum() - 1.0) < 1e-5)

sim = quadros.similaridade(hs)
conferir_que("quadro e identico a si mesmo", abs(sim[0][0] - 1.0) < 1e-5)
conferir_que("cenas diferentes nao se parecem", sim[0][2] < 0.2)
conferir_que("e o retorno a cena A se parece com o comeco",
             sim[0][4] > 0.99)

grupos = quadros.agrupar_planos(hs)
conferir("tres trechos, dois enquadramentos", grupos, [0, 0, 1, 1, 0, 0])

eventos = quadros.eventos_de_plano(grupos, [0, 500, 1000, 1500, 2000, 2500])
conferir("viram tres eventos de plano", len(eventos), 3)
conferir("e o terceiro VOLTA ao grupo do primeiro",
         (eventos[0]["grupo_de_plano"], eventos[2]["grupo_de_plano"]), (0, 0))
conferir("com o do meio diferente", eventos[1]["grupo_de_plano"], 1)

# Deterministico: a mesma entrada da o mesmo agrupamento em toda rodada. E a
# mesma exigencia que `grafo.py` faz das comunidades.
conferir("o agrupamento e deterministico",
         quadros.agrupar_planos(hs), quadros.agrupar_planos(hs))


print("\n=== a paleta ===")

cores = quadros.paleta(np.array([cena_a] * 3 + [cena_b]))
conferir_que("a cor mais presente vem primeiro", cores[0].startswith("#2"))
conferir_que("e a segunda tambem aparece", len(cores) >= 2)
conferir("sem quadro nenhum, lista vazia", quadros.paleta(np.zeros((0, 4, 4, 3))), [])


# ---------------------------------------------------------------------------
# O GABARITO DE VIDEO REAL, que nao roda aqui porque exige mp4 na maquina:
#
#     dados/gravacoes/abertura.mp4          -> nenhuma faixa com texto
#     saida/editados/desfoque/abertura.mp4  -> faixas 0 e 7, e so elas
#
# E o MESMO video, antes e depois de receber headline no topo e legenda
# queimada. Ter verdade conhecida para um detector de visao e raro; conferido
# em 03/09/2026, e o resultado bate exatamente.
# ---------------------------------------------------------------------------

print("\n" + "=" * 52)
if falhas:
    print("%d TESTE(S) FALHARAM:" % len(falhas))
    for falha in falhas:
        print("  - " + falha)
    sys.exit(1)
print("Todos os testes dos quadros passaram.")
