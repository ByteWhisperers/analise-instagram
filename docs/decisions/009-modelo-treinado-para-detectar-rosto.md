# ADR 009 — Um modelo treinado entra no projeto, para detectar rosto

**Data:** 03/09/2026
**Estado:** aceita
**Complementa:** a [008](008-decomposicao-do-video-como-dado.md), que deixou o
Nível 2 registrado como opção do dono. Ele autorizou.

## Contexto

A camada de visão da 008 responde "há estrutura", "há movimento", "há texto numa
faixa". Não responde **se há uma pessoa no quadro** — e mostrar a cara ou não
mostrar são duas receitas de vídeo diferentes, visíveis a olho nu e invisíveis
para qualquer conta sobre pixel bruto.

Até aqui, todo número do projeto vinha de conta que dá para ler: mediana,
gradiente, histograma, distância L1. Um modelo treinado é outra coisa — é um
binário que ninguém abre e que se acredita ou não.

## Decisão

**Entra um modelo, e um só, isolado num módulo só dele.**

`Ultra-Light-Fast-Generic-Face-Detector` (version-RFB-320), 1,2 MB, do
repositório oficial `onnx/models`, licença MIT. Fica em `modelos/`, que já era
ignorada pelo git — o repositório é público e binário de terceiro não entra
nele. `rosto.carregar_modelo` traz o comando de download na mensagem de erro.

Todo o resto de `quadros.py` continua sendo conta legível. **O que não dá para
auditar mora em `src/rosto.py`, sozinho.**

## O que ele mede, e o que ele não mede

Ele diz que **há um rosto** e **quanto do quadro ele ocupa**. Não diz de quem é.

Não há reconhecimento, não há vetor de identidade, não há comparação entre
vídeos. A restrição do projeto é "só leitura, só perfil público", e ela não cobre
biometria: detectar presença de pessoa é medir enquadramento; identificar pessoa
seria outra coisa, e não entra — nem agora nem depois, sem uma ADR nova.

## O custo, medido

**0,016 s por quadro**, CPU, sem GPU. A 1 amostra por segundo, um vídeo de 72 s
custa 1,2 s — menos que o `ebur128`. Foi dez vezes melhor que a minha estimativa
prévia, e é o motivo de a decisão ter ficado fácil.

## As duas coisas que só apareceram medindo

### 1. Tarja, não esmagamento

O modelo quer 4:3 e o Reels é 9:16. Rodando os dois nos 15 vídeos, quadro a
quadro:

```
esmagado ....... 478 quadros com rosto
com tarja ...... 527 quadros com rosto
```

E a diferença não está espalhada: concentra-se onde o rosto é pequeno. No
`DccWVIXpdeo` foram **2 contra 15** — esmagar perdia sete em cada oito. Um
detector que só acha rosto grande responde a pergunta errada.

### 2. Confiança não basta — o teto de área

**O modelo deu 0,93 de confiança num liquidificador.** E 0,78 em outro. Isso não
foi deduzido: eu desenhei a caixa em cima do quadro, gravei o PNG e **olhei**.

Nenhum limiar de confiança resolveria — o modelo estava seguro e errado ao mesmo
tempo. O que separa é o **tamanho**, e os dois lados foram verificados com o
olho:

```
rostos de verdade ....... área 0,032 · 0,039 · 0,157 · 0,166
liquidificadores ........ área 0,291 · 0,319 · 0,324 · 0,485
```

Há um vão limpo entre 0,17 e 0,29. O teto ficou em **0,25**: mantém os quatro
verdadeiros — inclusive o close de 0,157, que um teto em 0,15 mataria — e
descarta os quatro falsos. Nos 15 vídeos ele derruba 7,7% das detecções.

**O preço, declarado:** um close-up extremo de verdade, de rosto ocupando mais de
um quarto do quadro, seria descartado. Em vídeo de receita isso praticamente não
acontece; num nicho de *talking head* aconteceria, e aí o número precisa ser
**recalibrado olhando quadro do nicho novo** — não chutando outro valor.

## O controle grátis

`quadros.pele()` mede a fração do quadro em tom de pele, por desigualdade em
YCbCr. É conta que qualquer um lê em trinta segundos, e existe para o modelo ter
com o que ser confrontado.

**Correlação de posto entre os dois, nos 15 vídeos: 0,518.** Ou seja: eles
concordam frouxamente, e a heurística sozinha **não** separaria o perfil que não
mostra gente (pele de 0,206 a 0,452, sobreposta com todo mundo). O modelo se
paga; a heurística fica como piso e como sanidade.

## O que a decisão entregou

Fração das amostras com rosto na tela, nos 15 vídeos:

| perfil | |
|---|---|
| `receitas` | 0,95 · 0,70 · 0,50 · 0,45 |
| `premiere` | 0,78 |
| `receitasdepai` | 0,62 · 0,62 · 0,59 · 0,46 · 0,26 |
| **`receitasaprenda`** | **0,10 · 0,09 · 0,05 · 0,03 · 0,00** |

A separação é limpa, e **fecha com o que a 008 já tinha mostrado**: o mesmo
perfil que não mostra a cara é o que corta *em cima* da própria fala (92%, 82%,
73% dos cortes sobre palavra) e o que abre calmo. Narração por cima, sem rosto,
ritmo imposto — é um método de edição inteiro, e agora ele tem número.

## O que continua fora

- **OCR.** Ler o que a legenda queimada diz — o que ligaria o texto do vídeo à
  máquina de linguagem do projeto. É o próximo candidato, e é caro em CPU.
- **Embeddings visuais.** Encheriam a tabela `embeddings`, vazia desde a 001.
  Sem escala não servem: 15 vídeos não formam vizinhança.
- **Qualquer identificação de pessoa.** Ver acima.

## Como conferir se um dia der ruim

O gabarito está em `tests/test_rosto.py`, no fim do arquivo, com as áreas dos
quatro verdadeiros e dos quatro falsos. Se alguém mexer em `AREA_MAXIMA` ou na
tarja, é contra esses números que a mudança tem de ser defendida — e a forma de
defender é a mesma que a criou: desenhar a caixa no quadro e **olhar**.
