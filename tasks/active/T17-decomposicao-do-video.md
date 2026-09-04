# T17 — A decomposição do vídeo vira dado

**Aberta em:** 03/09/2026
**Tipo:** DESIGN + DATABASE
**Estado:** Fases 0 a 5 feitas e verificadas. O que sobrou está no fim.

## Objetivo

Guardar o que o ffmpeg já decompõe e o projeto jogava fora, e acrescentar uma
camada de visão que reconheça padrão — informação que o número cru não mostra.

## O achado que sustenta tudo

O projeto **já decompunha e já jogava a decomposição fora**:

| Onde | Calculava | Guardava |
|---|---|---|
| `formato.cortes()` | o instante de cada corte | 4 números |
| `formato.imagem()` | luz e cor do vídeo inteiro | a mediana |
| `signalstats` | 29 campos por quadro | 2 campos |

A CPU já estava paga. Faltava onde guardar.

## O que foi feito

**Fase 0 — a T8 fechada.** `saida/editados/<nome-do-template>/`. Verificado
renderizando o mesmo material duas vezes: as duas pastas coexistem, cada
relatório nomeia o seu template, e `abertura.mp4` saiu com 19,0 MB em desfoque
contra 24,5 MB em receitas.

**Fase 1 — a passada fundida.** `midia.ler_fundido` e `midia.ler_som`;
`formato.serie()` e `formato.eventos()`, puras. 9,6 s contra os ~14,5 s das três
passadas antigas. Conferido nos 15: o brilho bate com a medição de 02/09
(108,6 vs 108,3 · 115,3 vs 115,8 · 117,2 vs 117,5).

**Fase 2 — o banco.** `migrations/007_decomposicao.sql` com
`video_measurements`, `video_samples` e `video_events`. 22 tabelas viraram 25.
`src/repos/visao.py` com `substituir` como única porta de escrita.

**Fase 3 — o `medir` reescrito.** Evidência e leitura no mesmo commit.
`--fps`, `--nivel {0,1}`, `--comparar CODIGO`. Nos 15, com o Nível 1 ligado: **2.226 amostras e 1.716
eventos**, onde havia 15 linhas de resumo. Só com ffmpeg (`--nivel 0`) são 849.

**Fase 3.5 — a T11 fechada.** `transcrever.py` voltou a escrever no banco.
15 transcrições, 2.831 palavras com marca de tempo, a 0,7× a duração.

**Fase 4 — a visão em numpy.** `src/quadros.py`. `numpy` e `av` promovidos a
dependência direta (nada baixado). O detector de texto acerta o gabarito.

**Fase 5 — os sinais no score, com peso ZERO**, mais
`desempenho.correlacao_de_construcao()`.

**Fase 6 — o Nível 2, autorizado por ele em 03/09.** `src/rosto.py` com o
`Ultra-Light-Fast-Generic-Face-Detector` (1,2 MB, MIT), `migrations/008_rosto.sql`
e `medir --nivel 2`. Custo medido: 0,016 s por quadro. Ver ADR 009.

## O que a medição disse, e que só existe a partir de hoje

**Os 3 primeiros segundos contra o resto do próprio vídeo** (razão de
movimento):

| perfil | vídeos | razão |
|---|---|---|
| `receitas` | 3 | **1,30 · 1,19 · 0,97** — abre quente |
| `receitasaprenda` | 5 | 0,92 · 0,91 · 0,65 · 0,46 · 0,42 — abre calmo |
| `receitasdepai` | 5 | 0,91 · 0,67 · 0,64 · 0,64 · 0,45 — abre calmo |

**O corte cai na palavra ou na pausa** (% dos cortes sobre fala):

| perfil | % |
|---|---|
| `receitasaprenda` | **92 · 82 · 73 · 59 · 57** — ritmo imposto sobre a fala |
| `receitasdepai` | 55 · 45 · 43 · 42 · **19** — corta na respiração |
| `receitas` | 69 · 59 · 57 · **9** |

São dois jeitos opostos de construir, no mesmo nicho. **A amostra é de 15
vídeos e 4 perfis** — é padrão observado, não lei.

**Quanto do vídeo tem legenda queimada** (faixa de maior cobertura):

| perfil | resultado |
|---|---|
| `receitas` | 0,94 · 0,54 · 0,00 · 0,00 |
| `receitasaprenda` | 0,46 · 0,00 · 0,00 · 0,00 · 0,00 |
| `premiere` | 0,41 |
| `receitasdepai` | **0,00 nos cinco** |

Zero aqui significa *o detector não achou texto persistente*, e não
*não há legenda*: com o piso de um terço do vídeo, legenda que só aparece em
trechos curtos não é acusada. Ver o preço declarado na ADR 008.

**ARMADILHA DE SQL, e ela vai morder de novo.** A primeira versão desta consulta
somava `band >= 6` e deu **120 s de legenda num vídeo de 76 s**. Duas faixas
vizinhas acesas ao mesmo tempo contam o mesmo segundo duas vezes. Somar faixas
não dá tempo de tela — ou se pega a faixa de maior cobertura, ou se unem os
intervalos. Vale para toda consulta sobre `video_events` com `band`.

## Os defeitos achados rodando, e como cada um apareceu

1. **A tarja sumiu de 15 vídeos.** O `cropdetect` fala por dois canais e na
   passada fundida só a metadata chega. O relatório disse "0 com, 0 sem" onde
   antes dizia "0 com, 15 sem". Apareceu porque o número foi **conferido contra
   a rodada anterior**.
2. **O detector acusou texto num vídeo sem texto.** Faltava a persistência.
   Apareceu **rodando contra o gabarito**, não lendo o código.
3. **Quadro chapado acendia as dez faixas.** Mediana zero, comparação `>= 0`.
   Apareceu por **imagem sintética** — o vídeo real não podia achar, porque
   vídeo real nunca é perfeitamente liso. Não é hipotético: uma cartela ou um
   fade para preto produz exatamente esse quadro.
4. **O teste é que estava errado, uma vez.** A imagem sintética desenhava
   faixas de 32 linhas e o detector mede faixas de 31 (o gradiente consome
   uma), então a listra da faixa 7 vazava para a 8. Conferir antes de "consertar"
   o código.

## O que ficou de fora, declarado

- **OCR** — ler o que a legenda queimada DIZ, e não só que ela existe. É o que
  ligaria o texto de dentro do vídeo à máquina de linguagem do projeto (27 mil
  observações de termos, alimentadas só pela legenda do post). Caro em CPU.
- **Embeddings visuais** — encheriam a tabela `embeddings`, vazia desde a 001.
  Sem escala não servem: 15 vídeos não formam vizinhança.
- **A seção de construção no relatório HTML** e a faixa de tempo em CSS. O
  dado existe; a tela não foi feita.
- **`--sugerir` com posição de legenda medida.** O `caption_seconds` e a faixa
  já estão no banco; `formato.sugerir()` ainda não os lê.
- **`editar --lote`** continua quebrado contra o SQLite. A T11 fechou só a
  transcrição.
- **Correlação de construção não foi rodada com significado**: 15 vídeos é
  menos que o mínimo de 8 por traço em vários casos, e o resultado seria ruído.
  Precisa de mais coleta.

## Limite achado na Fase 6, e NAO consertado

**O detector de texto perde legenda sobre cena movimentada.** Olhando um quadro
do `DccWVIXpdeo` para conferir outra coisa, vi uma caixa amarela de legenda no
alto do quadro que o detector nao acusou. O motivo e estrutural: a legenda tem
fundo chapado, e a cena embaixo (biscoitos, maos, liquidificador) tem MAIS
energia de borda que ela. O limiar relativo, que e o que faz o detector
funcionar sobre fundo desfocado, trabalha contra ele aqui.

**Consequencia direta:** os "0,00 de legenda" do `receitasdepai` podem ser
limite do detector, e nao ausencia de legenda. O numero nao deve ser lido como
fato ate isso ser resolvido.

A pista para uma v2: legenda de fundo chapado e uma regiao de cor quase
CONSTANTE, com borda retangular, que persiste no tempo — o oposto do que o
detector atual procura.

## O que fazer em seguida

1. **O detector de texto v2** — ver o limite acima. É o número menos confiável
   da camada hoje.
2. **A seção de construção no relatório** — o dado está no banco e ninguém o vê
   ainda fora do SQL.
2. **Coletar mais**, para a correlação ter amostra. Hoje são 15 vídeos de 4
   perfis, todos do mesmo nicho.
3. **`--sugerir` lendo a posição de legenda medida** — é moldura, então respeita
   a regra de o editor não remontar o vídeo.
4. **Texto dinâmico da tribo** (herdado da T8): headline e hashtags saindo da
   assinatura em vez do `roteiro.txt`.
5. **LICENSE** — o repositório é público e continua sem uma.
