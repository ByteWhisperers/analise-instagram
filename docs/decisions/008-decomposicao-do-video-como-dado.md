# ADR 008 — A decomposição do vídeo vira dado

**Data:** 03/09/2026
**Estado:** aceita
**Substitui:** nada. Complementa a [004](004-ffmpeg-em-vez-de-remotion.md), que
escolheu o ffmpeg para *escrever* vídeo.

## Contexto

O projeto existe para responder **como os posts que funcionam são construídos**.
Até aqui o banco sabia muito sobre linguagem — 27.054 observações de termos, 11
tribos com assinatura — e quase nada sobre vídeo.

O ffmpeg não é um editor que também mede: ele é um **decompositor**.
Vídeo → (imagem, áudio) → (quadro, onda) → (pixel, amostra) → número.

E o projeto já pagava essa decomposição inteira, guardando só o resumo:

| Onde | O que calculava | O que guardava |
|---|---|---|
| `formato.cortes()` | o instante de **cada** corte | 4 números |
| `formato.imagem()` | luz e cor de todo o vídeo, a 1 quadro/s | a mediana |
| `signalstats` | **29 campos por quadro**, incluindo YDIF (= movimento) | 2 campos |

Guardar o resumo responde *"este vídeo corta 10 vezes por minuto"*. Nunca vai
responder *"o corte cai em cima da palavra ou no silêncio"*, porque essa
pergunta precisa do **instante** — e o instante era jogado fora em toda rodada.
`transcript_words` guarda o instante da fala desde a migration 002. Faltava o
outro lado do cruzamento.

## Decisão

**Guardar a decomposição, em três tabelas, e separar evidência de leitura.**

1. `video_measurements` — o cabeçalho: quem mediu, com que grade, quanto custou.
2. `video_samples` — a série densa: uma linha por instante amostrado.
3. `video_events` — os instantes esparsos: corte, preto, congelado, silêncio,
   pico, texto, plano.

`content_analyses` fica **intocada** e passa a ser o *rollup* versionado por
produtor. É o mesmo corte que a 006 fez entre observação (`term_observations`) e
julgamento (`niche_terms`) — e por isso a evidência **não** pendura no rollup
por chave estrangeira: evidência não pode depender de conclusão.

A leitura passou a ser feita numa **passada fundida** que substitui três, e a
camada de visão em numpy acrescenta o que o pixel diz e o resumo do pixel não.

## Por que não uma tabela só

**A amostra tem grade; o evento não.** `at_ms` é múltiplo de `1000/fps`, e é
isso que faz de `(measurement_id, at_ms)` uma chave natural. Dois eventos podem
cair no mesmo instante — texto entrando em cima e embaixo —, e uma chave
compartilhada quebraria.

E o custo se inverte em relação ao resto do banco: JSONB grava o nome da chave
em cada linha, e numa série de 900 mil amostras isso é gravar a palavra
`"saturation"` 900 mil vezes. **Na série densa, coluna tipada é mais barata que
JSONB** — não só mais consultável.

## Por que reprocessar apaga

Medir a 1 quadro por segundo e depois a 2 deixaria as amostras ímpares antigas
vivas, e a série passaria a ter **duas grades misturadas**: sem erro, sem linha
vermelha, e com toda média por instante silenciosamente errada. Um `UPSERT` não
resolve — ele casa linha a linha e a linha velha sem par sobrevive.

Por isso `visao.substituir` é a única porta de escrita e derruba a medição
inteira antes de inserir. A constraint `video_events_unique` fica como **guarda**:
se o código perder o `DELETE`, o banco recusa em vez de somar cortes calado.

## Os números que decidiram o desenho

Medidos em 03/09/2026 nesta máquina (i3-6006U, sem GPU), num vídeo 1080×1920 de
50,7 s:

| Passada | Custo |
|---|---|
| `signalstats` a taxa cheia | **47,2 s** (0,93× tempo real) — recusada |
| `select=scene` sozinho (o que existia) | 6,5 s |
| a passada fundida (cortes + preto + congelado + `fps=2,signalstats`) | **9,6 s** |
| `ebur128` + `silencedetect` | **0,49 s** |
| PyAV → numpy a 2/s, 64×64 | 6,7 s |
| toda a derivação numpy sobre 102 quadros | **0,27 s** |

As três passadas antigas somavam ~14,5 s. A fundida custa 9,6 s e devolve cem
vezes mais dado — **mais informação por menos CPU**, porque decodificar três
vezes o mesmo arquivo para olhar coisas diferentes sempre foi o desperdício.

Nos 15 vídeos: 2.226 amostras e 849 eventos, onde havia 15 linhas de resumo.

## O limiar de corte é piso de captura, não julgamento

Variando só o limiar no post `Dcb-ryZBmwe` (57,9 s):

```
threshold=10 -> 17 cortes     threshold=24 ->  5
threshold=14 ->  9 cortes     threshold=30 ->  1
threshold=18 ->  8 cortes     (select=scene a 0.3, em 02/09: 11)
```

A curva é íngreme: entre 10 e 14 a contagem cai pela metade. **"Cortes por
minuto" é muito mais sensível ao limiar do que o número sozinho deixa parecer.**

Por isso o piso fica baixo e a **força de cada corte** é guardada: apertar o
critério depois vira `WHERE strength >= 14`, sem decodificar nada de novo.
Afrouxar depois de ter jogado fora os candidatos fracos exigiria ler tudo outra
vez. Guardar o fraco é barato; readquiri-lo não é.

A escala do `scdet` é 0..100 e a do `select=scene` é 0..1 — as contagens das
duas épocas **não são comparáveis** (razão medida nos 15: de 1,00 a 1,55,
mediana 1,06). É para isso que existe `measurement_version`.

## A visão em numpy, e o que ela não é

Sem opencv, sem pillow, sem scipy, sem modelo treinado. `numpy` e `av` já
estavam no `.venv` como transitivas do faster-whisper e foram **promovidos a
dependência direta** — nada foi baixado; o que mudou foi o status, porque
depender de transitiva quebraria em silêncio se o motor de transcrição mudasse.

**O detector de texto na tela não é OCR.** Ele acha *estrutura de alta
frequência numa faixa horizontal*; grade, teclado e multidão também acendem.

E o discriminante que faz ele valer alguma coisa **só apareceu medindo**. A
primeira versão usava só a razão de energia e acusou texto nas faixas 1, 3, 6 e
7 de um vídeo que **não tem texto nenhum**. O que separa é a **persistência**:

```
fonte   (sem texto): faixas acesas em 4, 4, 6 e 11 de 58 quadros (7%–19%)
editado (com texto): faixa 0 em 57 de 58 (98%), faixa 7 em 51 (88%)
```

**O preço, declarado:** texto que aparece em menos de um terço do vídeo não é
acusado. É a troca escolhida de propósito — dizer "tem texto" onde não há
envenena a evidência para sempre, enquanto não acusar um cartaz de três segundos
deixa a coluna em `NULL`, que é *"não sei"* e não uma afirmação falsa.

## O gabarito

Ter verdade conhecida para um detector de visão é raro, e aqui ela existe de
graça: `dados/gravacoes/abertura.mp4` e `saida/editados/desfoque/abertura.mp4`
são **o mesmo vídeo**, antes e depois de receber headline no topo e legenda
queimada. O detector diz *nenhuma faixa* no primeiro e *faixas 0 e 7* no
segundo — exatamente onde `templates/desfoque.json` põe cada uma.

## O que fica de fora

- **Modelo ONNX** (rosto, OCR de verdade, embeddings visuais). O
  `onnxruntime 1.29.0` está instalado, mas usá-lo exige **baixar pesos** — ponto
  de parada do V1 §14.3. Fica como opção, não como plano.
- `signalstats` a taxa cheia: medido, 0,93× tempo real. Caro demais.
- Qualquer coisa que precise de GPU ou de treinar.
- **Reconhecimento de identidade facial.** A restrição do projeto é "só leitura,
  só perfil público", e ela não cobre biometria.
- Qualquer LLM ou API paga.

## O que a decisão custa

Zero em dinheiro. Dez mil vídeos são ~45 h de CPU ociosa sobre mp4 já baixados;
os mesmos dez mil na Apify custariam US$ 27, e o plano grátis é US$ 5/mês. Como
na 005 e na 006, **a re-análise é grátis para sempre**: mudar a fórmula vira
consulta, não recoleta. É a única linha de inteligência do projeto que não passa
pelo caixa.

O custo real é disco e CPU: ~300 MB e ~45 h para dez mil vídeos. Disco livre
hoje: 340 GB.

## Consequência que já apareceu

O score de oportunidade era **100% métrica de plataforma**. Os sinais de
construção entraram, e entraram com **peso zero** — de propósito. Pesar "corta
muito" seria afirmar que o traço *causa* desempenho, e ninguém verificou. O
caminho é `desempenho.correlacao_de_construcao()`, que mede se o traço anda
junto com o score dentro do grupo, sempre com o tamanho da amostra ao lado.
Quando uma correlação se sustentar, o peso entra com evidência — e é um número,
porque o mecanismo já está de pé e conferido.
