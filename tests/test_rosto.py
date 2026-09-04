"""Confere a deteccao de rosto — o unico modulo com modelo treinado.

**Nao carrega o modelo.** As conferencias abaixo usam um dublê que devolve
saidas fabricadas no formato real do `version-RFB-320` — `scores (1, N, 2)` e
`boxes (1, N, 4)`. O que se testa e o que E do projeto: a tarja, o desfazer da
tarja, a supressao de sobrepostas e o teto de area.

**Por que testar isso e nao a deteccao.** A deteccao quem faz e o modelo, e ele
nao e meu. O que erra e o que esta em volta: uma tarja calculada errado poe a
caixa no lugar errado sem dar erro nenhum, e um teto de area mal posto ou
descarta rosto de verdade ou deixa passar liquidificador.

**O gabarito de video real esta no fim do arquivo** — ele exige mp4 e modelo na
maquina, entao nao roda aqui, mas os numeros dele foram conferidos OLHANDO o
quadro com a caixa desenhada, e e neles que `AREA_MAXIMA` se apoia.

    .venv\\Scripts\\python.exe tests\\test_rosto.py
"""

import sys
from pathlib import Path

import numpy as np

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "src"))

import rosto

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


class SessaoFalsa:
    """Devolve caixas fabricadas, no formato exato do modelo real."""

    def __init__(self, caixas, confiancas):
        self.caixas = np.array([caixas], dtype=np.float32)
        pontos = np.zeros((1, len(confiancas), 2), dtype=np.float32)
        pontos[0, :, 1] = confiancas
        pontos[0, :, 0] = 1.0 - np.array(confiancas)
        self.pontos = pontos
        self.entradas_vistas = []

    def get_inputs(self):
        class Entrada:
            name = "input"
        return [Entrada()]

    def run(self, _saidas, alimentacao):
        self.entradas_vistas.append(alimentacao["input"])
        return [self.pontos, self.caixas]


QUADRO = np.full((320, 180, 3), 100, dtype=np.uint8)


print("=== a tarja: o modelo quer 4:3 e o Reels e 9:16 ===")

entrada, tarja = rosto._preparar(QUADRO)
conferir("a entrada sai no formato do modelo", entrada.shape,
         (1, 3, rosto.ALTURA_DO_MODELO, rosto.LARGURA_DO_MODELO))
conferir("em float32, normalizado", entrada.dtype, np.dtype("float32"))
# A proporcao do video tem de sobreviver. Esmagar 9:16 em 4:3 comprime a cara
# quase pela metade — medido nos 15 videos, esmagar achava 478 quadros com
# rosto contra 527 com tarja, e a perda se concentrava no rosto pequeno.
conferir_que("a proporcao do video e preservada",
             abs((tarja["largura"] / tarja["altura"]) - (180 / 320)) < 0.02)
conferir_que("e sobra tarja nas laterais",
             tarja["x"] > 0 and tarja["largura"] < rosto.LARGURA_DO_MODELO)

# A tarja e cinza 127 porque 127 e o zero da normalizacao `(x-127)/128`: ela
# entra na rede como zero em vez de como uma borda forte.
canto = entrada[0, :, 0, 0]
conferir_que("a tarja entra na rede como zero", float(np.abs(canto).max()) < 0.01)


print("\n=== desfazer a tarja: a caixa volta para o quadro, nao para a tela ===")

# Uma caixa que cobre exatamente a area util da tela do modelo tem de virar o
# quadro inteiro. Se o desfazer estiver errado, `fracao_do_rosto` mede a cara
# contra a tela e o numero parece certo estando errado.
x1 = tarja["x"] / rosto.LARGURA_DO_MODELO
x2 = (tarja["x"] + tarja["largura"]) / rosto.LARGURA_DO_MODELO
y1 = tarja["y"] / rosto.ALTURA_DO_MODELO
y2 = (tarja["y"] + tarja["altura"]) / rosto.ALTURA_DO_MODELO
voltou = rosto._sem_tarja([x1, y1, x2, y2], tarja)
conferir_que("a area util vira o quadro inteiro",
             all(abs(a - b) < 0.02 for a, b in zip(voltou, [0.0, 0.0, 1.0, 1.0])))
conferir_que("e nada escapa de 0..1", all(0.0 <= v <= 1.0 for v in voltou))


print("\n=== a supressao de sobrepostas ===")

# Tres caixas: duas quase iguais (o mesmo rosto visto duas vezes) e uma longe.
sessao = SessaoFalsa(
    caixas=[[0.10, 0.10, 0.30, 0.30], [0.11, 0.11, 0.31, 0.31],
            [0.60, 0.60, 0.75, 0.75]],
    confiancas=[0.95, 0.90, 0.85])
achados = rosto.detectar_no_quadro(sessao, QUADRO)
conferir("duas caixas iguais viram um rosto so", len(achados), 2)
conferir("e a mais confiante e a que fica", achados[0]["confianca"], 0.95)

sessao = SessaoFalsa(caixas=[[0.1, 0.1, 0.3, 0.3]], confiancas=[0.5])
conferir("abaixo da confianca minima, nada passa",
         rosto.detectar_no_quadro(sessao, QUADRO), [])


print("\n=== o teto de area: confianca NAO basta ===")

# Este bloco existe por causa de um erro real, verificado OLHANDO o quadro: o
# modelo deu 0,93 de confianca num liquidificador. Nenhum limiar de confianca
# resolveria — o modelo estava seguro e errado ao mesmo tempo.
sessao = SessaoFalsa(caixas=[[0.05, 0.05, 0.95, 0.95]], confiancas=[0.93])
conferir("caixa gigante com confianca altissima e recusada",
         rosto.detectar_no_quadro(sessao, QUADRO), [])

def caixa_na_tela(largura_no_quadro, altura_no_quadro, tarja):
    """Uma caixa do QUADRO, escrita em coordenada da tela do modelo.

    Existe porque montar a caixa direto em coordenada da tela e armadilha: a
    tarja comprime o eixo x, entao uma caixa quadrada na tela vira uma caixa
    2,4x mais larga no quadro. Escrever o teste do jeito ingenuo fez ele falhar
    acusando o codigo, quando o errado era o teste.
    """
    l = largura_no_quadro * tarja["largura"] / rosto.LARGURA_DO_MODELO
    a = altura_no_quadro * tarja["altura"] / rosto.ALTURA_DO_MODELO
    x = tarja["x"] / rosto.LARGURA_DO_MODELO
    y = tarja["y"] / rosto.ALTURA_DO_MODELO
    return [x, y, x + l, y + a]


# E o outro lado: um close de verdade, com area 0,157, tem de passar. Um teto
# em 0,15 mataria ele — foi por isso que o teto ficou em 0,25.
sessao = SessaoFalsa(caixas=[caixa_na_tela(0.35, 0.4486, tarja)],
                     confiancas=[1.0])
achados = rosto.detectar_no_quadro(sessao, QUADRO)
conferir("mas um close de verdade (area 0,157) passa", len(achados), 1)
conferir_que("com a area calculada junto",
             abs(achados[0]["area"] - 0.157) < 0.02)

conferir_que("o teto fica entre o maior rosto real e o menor falso positivo",
             0.166 < rosto.AREA_MAXIMA < 0.291)


print("\n=== as medidas por amostra ===")

sessao = SessaoFalsa(
    caixas=[caixa_na_tela(0.10, 0.15, tarja), caixa_na_tela(0.05, 0.06, tarja)],
    confiancas=[0.99, 0.98])
medidas = rosto.medidas(sessao, np.array([QUADRO, QUADRO]), [0, 1000])
conferir("uma linha por amostra", len(medidas), 2)
conferir("o instante vem junto",
         [m["instante_ms"] for m in medidas], [0, 1000])
conferir("conta os rostos", medidas[0]["rostos"], 2)
# `fracao_do_rosto` e a do MAIOR, nao a soma: a pergunta e se o rosto domina o
# enquadramento, e duas pessoas pequenas nao sao uma cara grande.
conferir_que("e a fracao e a do MAIOR rosto, nao a soma",
             abs(medidas[0]["fracao_do_rosto"] - 0.10 * 0.15) < 0.001)

vazia = SessaoFalsa(caixas=[[0.1, 0.1, 0.2, 0.2]], confiancas=[0.1])
medidas = rosto.medidas(vazia, np.array([QUADRO]), [0])
conferir("sem rosto, a contagem e ZERO — foi medido", medidas[0]["rostos"], 0)
conferir("e a area tambem", medidas[0]["fracao_do_rosto"], 0.0)


print("\n=== o resumo do video ===")

resumo = rosto.resumo([{"instante_ms": 0, "rostos": 1, "fracao_do_rosto": 0.05},
                       {"instante_ms": 500, "rostos": 0, "fracao_do_rosto": 0.0},
                       {"instante_ms": 1000, "rostos": 2, "fracao_do_rosto": 0.09},
                       {"instante_ms": 1500, "rostos": 0, "fracao_do_rosto": 0.0}])
conferir("metade das amostras com rosto", resumo["fracao_com_rosto"], 0.5)
conferir("o pico de rostos", resumo["rostos_no_pico"], 2)
conferir_que("a area mediana sai so das amostras COM rosto",
             resumo["fracao_do_rosto_mediana"] in (0.05, 0.09))

# Video nunca medido nao pode virar "nao tem ninguem". NULL e "nao olhei".
vazio = rosto.resumo([])
conferir("sem amostra, a fracao e None e nao 0",
         vazio["fracao_com_rosto"], None)


print("\n=== a heuristica de pele, que e o controle gratis ===")

import quadros

pele_forte = np.zeros((1, 40, 40, 3), dtype=np.uint8)
pele_forte[..., 0], pele_forte[..., 1], pele_forte[..., 2] = 205, 160, 140
conferir_que("tom de pele e reconhecido",
             float(quadros.pele(pele_forte)[0]) > 0.9)

azul = np.zeros((1, 40, 40, 3), dtype=np.uint8)
azul[..., 2] = 220
conferir("azul nao e pele", float(quadros.pele(azul)[0]), 0.0)
conferir("sem quadro, sai vazio", len(quadros.pele(np.zeros((0, 4, 4, 3)))), 0)


# ---------------------------------------------------------------------------
# O GABARITO DE VIDEO REAL, conferido OLHANDO o quadro com a caixa desenhada
# em 03/09/2026. Nao roda aqui porque exige mp4 e o modelo em `modelos/`.
#
#   rostos de verdade ....... area 0,032 · 0,039 · 0,157 · 0,166
#   liquidificadores ........ area 0,291 · 0,319 · 0,324 · 0,485  (conf. ate 0,93)
#
# Fracao das amostras com rosto, por perfil, nos 15 videos:
#
#   receitas ......... 0,95 · 0,70 · 0,50 · 0,45
#   premiere ......... 0,78
#   receitasdepai .... 0,62 · 0,62 · 0,59 · 0,46 · 0,26
#   receitasaprenda .. 0,10 · 0,09 · 0,05 · 0,03 · 0,00
# ---------------------------------------------------------------------------

print("\n" + "=" * 52)
if falhas:
    print("%d TESTE(S) FALHARAM:" % len(falhas))
    for falha in falhas:
        print("  - " + falha)
    sys.exit(1)
print("Todos os testes de rosto passaram.")
