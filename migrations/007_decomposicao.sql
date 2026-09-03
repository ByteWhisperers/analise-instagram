-- =============================================================================
-- 007 — A decomposição do vídeo deixa de ser descartada
--
-- O ffmpeg não é um editor de vídeo que também mede: ele é um **decompositor**.
-- vídeo → (imagem, áudio) → (quadro, onda) → (pixel, amostra) → número.
--
-- Até aqui o projeto pagava a decomposição inteira e guardava o resumo:
--
--   * `formato.cortes()` calculava o instante de CADA corte e devolvia quatro
--     números — quantos, por minuto, a mediana do intervalo e o primeiro. Os
--     instantes iam para o lixo.
--   * `formato.imagem()` lia luminância e saturação de todo o vídeo, a um
--     quadro por segundo, e devolvia a MEDIANA. A série ia para o lixo.
--   * o `signalstats` emite 29 campos por quadro, entre eles YDIF/UDIF/VDIF,
--     que é literalmente quanto o quadro mudou em relação ao anterior — ou
--     seja, MOVIMENTO. O projeto usava 2 dos 29 e jogava fora 27 já pagos.
--
-- Guardar o resumo respondia "este vídeo corta 10 vezes por minuto". Nunca ia
-- responder "o corte cai em cima da palavra ou no silêncio", porque essa
-- pergunta precisa do INSTANTE, e o instante tinha sido descartado.
-- `transcript_words` guarda o instante da fala desde a 002. Faltava o outro
-- lado do cruzamento.
--
-- TRÊS TABELAS, E POR QUE NÃO UMA
--
-- `video_samples` é densa e tem GRADE: `at_ms` é múltiplo de 1000/fps, e é isso
-- que faz de `(measurement_id, at_ms)` uma chave natural.
-- `video_events` é esparsa e NÃO tem grade: no mesmo instante pode entrar texto
-- na faixa de cima e na de baixo, e um corte não tem duração enquanto um
-- silêncio tem. Chave compartilhada quebraria.
--
-- E o custo se inverte em relação ao resto do banco: JSONB grava o nome da
-- chave em cada linha. Numa série de 900 mil amostras isso é gravar a palavra
-- "saturation" 900 mil vezes. **Na série densa, coluna tipada é mais barata que
-- JSONB**, e não só mais consultável — é o desvio 3 da 001 valendo com força
-- ainda maior.
--
-- `video_measurements` existe por causa da regra que atravessa a 001: métrica
-- indisponível é NULL, nunca 0. Sem o cabeçalho, "medi e não achei corte
-- nenhum" e "nunca medi" são a mesma coisa — zero linhas — e a diferença entre
-- as duas é o projeto inteiro.
--
-- O QUE NÃO ENTRA AQUI, DE PROPÓSITO
--
-- O tensor de quadros reduzidos (1,25 MB por vídeo → 12,5 GB em dez mil) e o
-- histograma de 512 dimensões por quadro (1,8 GB em dez mil). Os dois são
-- **andaime de cálculo**: o histograma existe para produzir a matriz de
-- auto-similaridade, e o que interessa é o RESULTADO dela — quantos planos,
-- qual plano volta. Mesmo raciocínio da 006 sobre não guardar o item cru: o
-- blob só serviria para colher um campo que ainda não sabemos que queremos.
--
-- MEDIÇÃO E LEITURA CONTINUAM SEPARADAS
--
-- `content_analyses` fica **intocada**. Ela deixa de ser o único lugar e passa a
-- ser o ROLLUP versionado por produtor: `model='ffmpeg'` é o que já existe, e um
-- produtor novo entra como `model` diferente sobre a mesma evidência. É o mesmo
-- corte que a 006 fez entre observação (`term_observations`) e julgamento
-- (`niche_terms`) — e é por isso que a evidência daqui **não** pendura no rollup
-- por chave estrangeira: evidência não pode depender de conclusão.
--
-- VOLUME, HONESTO (2 amostras por segundo, vídeo mediano de 45 s)
--
--        15 vídeos →   1.350 amostras,   1.050 eventos, menos de 1 MB
--     1.000 vídeos →  90 mil amostras,  70 mil eventos, ~25 MB
--    10.000 vídeos → 900 mil amostras, 700 mil eventos, ~300 MB
--
-- Disco livre: 340 GB. O que aperta nesta máquina é a RAM de 3,9 GB, e por isso
-- o caminho quente é por `measurement_id` indexado, nunca varredura.
-- =============================================================================

BEGIN;

-- ---------------------------------------------------------------------------
-- O cabeçalho da medição. Uma linha por (conteúdo, produtor, versão).
--
-- `sample_fps` é a grade declarada da série. Sem ela, `video_samples` é um
-- monte de números sem saber de quanto em quanto tempo foram tirados — e duas
-- medições com fps diferente ficariam indistinguíveis dentro da mesma série.
--
-- **REPROCESSAR APAGA, e isso é a decisão.** Medir de novo o mesmo conteúdo com
-- o mesmo produtor derruba esta linha e, por CASCADE, as amostras e os eventos
-- dela. O repositório faz o DELETE antes de inserir.
--
-- Um UPSERT não resolveria: ele casa linha a linha e deixaria viva a amostra
-- velha que não tem par. Medir a 1 fps e depois a 2 fps misturaria duas grades
-- numa série só, calado — e uma média por instante em cima disso estaria errada
-- sem nunca dar erro.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS video_measurements (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    content_id          BIGINT      NOT NULL
                            REFERENCES contents(id) ON DELETE CASCADE,

    -- Quem produziu. Mesmo sentido de `content_analyses.model`: o ffmpeg é um
    -- produtor tão legítimo quanto um modelo de linguagem. O par
    -- (model, measurement_version) é o que amarra esta evidência ao rollup em
    -- `content_analyses` — por igualdade de texto, não por chave estrangeira.
    model               TEXT        NOT NULL,
    measurement_version TEXT        NOT NULL,

    -- A grade da série densa. NULL = este produtor não amostrou série nenhuma,
    -- só eventos. NULL não é 0.
    sample_fps          REAL        CHECK (sample_fps IS NULL OR sample_fps > 0),

    -- A duração MEDIDA, que não é a mesma coisa que `contents.duration_seconds`
    -- (essa é o que a plataforma disse). Fica em coluna tipada, e não dentro do
    -- rollup, porque é o divisor de toda pergunta "por minuto" — buscar um
    -- divisor dentro de JSONB em toda consulta é o que o desvio 3 da 001 já
    -- recusou uma vez.
    measured_seconds    REAL,

    -- Quanto custou medir. Precedente: `transcripts.elapsed_ms`. Está aqui para
    -- a conta de CPU ser medida, e não estimada, quando o acervo crescer.
    elapsed_ms          BIGINT,

    samples_count       INTEGER     NOT NULL DEFAULT 0,
    events_count        INTEGER     NOT NULL DEFAULT 0,

    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT video_measurements_unique
        UNIQUE (content_id, model, measurement_version)
);

-- "O que este produtor já mediu": a fila do `medir` e a faixa do conjunto.
CREATE INDEX IF NOT EXISTS video_measurements_model_idx
    ON video_measurements (model, created_at DESC);

COMMENT ON TABLE video_measurements IS
    'Cabecalho de uma medicao de video. Existe para separar "medi e nao achei '
    'nada" de "nunca medi" — sem ele as duas coisas sao zero linhas.';


-- ---------------------------------------------------------------------------
-- A série densa: uma linha por instante amostrado.
--
-- SEM COLUNA `id`, e isto é a convenção e não descuido: chave primária composta
-- natural em tabela de detalhe que ninguém referencia. Precedente real:
-- `transcript_words (transcript_id, idx)`. O id custaria 8 bytes em 900 mil
-- linhas para não responder pergunta nenhuma.
--
-- TODAS as medidas são NULL-áveis. Um produtor que não calcula borda deixa
-- `edge_energy` NULL, e NULL diz "não medi". Zero diria "medi e não tem borda",
-- que é outra afirmação.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS video_samples (
    measurement_id  BIGINT  NOT NULL
                        REFERENCES video_measurements(id) ON DELETE CASCADE,

    -- Milissegundo desde o início. INTEGER e não REAL: a grade é discreta, e
    -- igualdade de ponto flutuante dentro de chave primária é armadilha.
    at_ms           INTEGER NOT NULL CHECK (at_ms >= 0),

    -- ---------------------------------------------- o que o ffmpeg já dá
    -- O `signalstats` emite 29 campos por quadro. Estes 8 têm pergunta atrás;
    -- os outros 21 continuam sem coluna porque ninguém precisa deles ainda. O
    -- ponto não é acumular: é que estes 6 a mais do que antes saem da MESMA
    -- decodificação, de graça.
    luma            REAL,   -- YAVG   0..255, o brilho
    luma_low        REAL,   -- YLOW   o preto real da cena
    luma_high       REAL,   -- YHIGH  o branco real. Com YLOW, dá o contraste
    saturation      REAL,   -- SATAVG quão lavada ou saturada é a imagem
    hue             REAL,   -- HUEMED o matiz dominante

    -- YDIF/UDIF/VDIF: quanto este quadro difere do ANTERIOR. É movimento, e sai
    -- de graça do mesmo filtro.
    --
    -- ATENÇÃO, e isto precisa estar escrito: como o `fps` vem ANTES do
    -- `signalstats` na corrente, o "quadro anterior" é a AMOSTRA anterior, não
    -- o quadro anterior do vídeo. A 2 por segundo, `motion` é a mudança em
    -- 500 ms. Comparar medições com `sample_fps` diferente é comparar coisas
    -- diferentes — e é por isso que `sample_fps` mora no cabeçalho.
    motion          REAL,   -- YDIF: mudou a luz
    motion_u        REAL,   -- UDIF: mudou a cor no eixo azul-amarelo
    motion_v        REAL,   -- VDIF: mudou a cor no eixo vermelho-verde

    -- ------------------------------------- o que só a visão em numpy dá
    -- NULL enquanto essa camada não existir, e NULL é a resposta certa até lá.

    -- Energia de borda global: quanta estrutura fina tem a imagem.
    edge_energy     REAL,

    -- A MESMA energia, em 10 faixas horizontais, de cima para baixo. É o
    -- detector de texto na tela, e ele foi comprovado contra gabarito real em
    -- 03/09/2026: o mesmo vídeo antes e depois de receber headline e legenda
    -- queimada mudou a faixa 0 de 5,7 para 22,7 e a faixa 7 de 14,4 para 24,1,
    -- enquanto as outras oito ficaram paradas.
    --
    -- REAL[] e não dez colunas nem JSONB: dez colunas seriam dez nomes para uma
    -- coisa só, e JSONB gravaria os dez nomes em cada uma das 900 mil linhas.
    -- `edge_bands[1]` é a faixa do topo.
    edge_bands      REAL[],

    -- Centro de massa da energia visual, 0..1 em cada eixo. Responde "o assunto
    -- está centrado, no terço de cima, ou o rodapé está vazio" — que é
    -- exatamente a pergunta que decide onde a legenda cabe.
    center_x        REAL    CHECK (center_x IS NULL OR (center_x BETWEEN 0 AND 1)),
    center_y        REAL    CHECK (center_y IS NULL OR (center_y BETWEEN 0 AND 1)),

    -- Sonoridade momentânea do `ebur128`, na mesma grade da imagem.
    --
    -- O volume MÉDIO do vídeo é artefato do Instagram — medido em 02/09, variou
    -- 1,6 dB em 15 vídeos de 4 perfis, o que nenhum grupo de gente faz por
    -- escolha. Isso continua valendo. Mas a normalização da plataforma é um
    -- ganho GLOBAL, e ganho global não muda a forma da curva: onde está o pico,
    -- onde está a pausa, se o áudio sobe antes ou depois do corte. Isso é de
    -- quem editou.
    loudness        REAL,

    PRIMARY KEY (measurement_id, at_ms)
);

COMMENT ON COLUMN video_samples.motion IS
    'YDIF do signalstats: diferenca de luminancia para a AMOSTRA anterior, nao '
    'para o quadro anterior do video. A 2 amostras por segundo isso e a '
    'mudanca em 500ms.';

COMMENT ON COLUMN video_samples.edge_bands IS
    'Energia de borda em 10 faixas horizontais, de cima para baixo. '
    'edge_bands[1] e o topo (headline); edge_bands[8] e onde a legenda '
    'queimada costuma ficar. Comprovado contra gabarito em 03/09/2026.';


-- ---------------------------------------------------------------------------
-- Os eventos esparsos: o que ACONTECEU, e quando.
--
-- `kind` em português, com a lista fechada no CHECK. Precedente:
-- `term_observations.kind`. O repositório repete a lista numa constante KINDS
-- de propósito, para dar erro nomeado antes de bater no CHECK cru.
--
-- `end_ms` NULL é evento instantâneo — um corte não tem duração. NULL, nunca 0:
-- zero afirmaria que começou e terminou no milissegundo zero.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS video_events (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    measurement_id  BIGINT  NOT NULL
                        REFERENCES video_measurements(id) ON DELETE CASCADE,

    kind            TEXT    NOT NULL CHECK (kind IN (
                        'corte',       -- mudança de cena, instantânea
                        'transicao',   -- fade ou dissolve: mudança espalhada
                        'preto',       -- tela preta: cartela, fade, corte a preto
                        'congelado',   -- quadro parado: foto, texto em tela cheia
                        'silencio',    -- pausa no áudio
                        'pico',        -- pico de sonoridade
                        'texto',       -- texto entrou ou saiu numa faixa
                        'plano')),     -- um plano: começo, fim, e a quem se parece

    start_ms        INTEGER NOT NULL CHECK (start_ms >= 0),
    end_ms          INTEGER CHECK (end_ms IS NULL OR end_ms >= start_ms),

    -- A intensidade, no que fizer sentido para o tipo: o score do `scdet` para
    -- 'corte', o dB para 'silencio' e 'pico', a energia da faixa para 'texto'.
    --
    -- Uma coluna com sentido por tipo é feia; ter oito colunas quase sempre
    -- NULL é pior, e pôr isto em `details` tiraria "os cortes mais fortes" do
    -- alcance de um WHERE. E é justamente isso que se quer poder fazer: o
    -- limiar de captura é baixo de propósito, e apertar o critério depois é
    -- `WHERE strength >= 14` em vez de decodificar os vídeos outra vez.
    strength        REAL,

    -- Em que faixa horizontal, 0 = topo. Só para 'texto'. É coluna tipada e não
    -- detalhe porque "headline em cima" e "legenda embaixo" são duas construções
    -- diferentes, e distinguir as duas é a pergunta.
    band            SMALLINT CHECK (band IS NULL OR (band BETWEEN 0 AND 9)),

    -- Só para 'plano': o número do agrupamento de planos parecidos. Dois planos
    -- com o mesmo `shot_group` são o mesmo enquadramento — é assim que se vê o
    -- vídeo VOLTANDO para a pessoa falando entre um b-roll e outro.
    shot_group      SMALLINT,

    -- O resto, específico de cada tipo.
    -- REGRA: campo daqui que aparecer num WHERE ganha migration e vira coluna.
    -- JSONB é onde o dado espera provar que alguém pergunta por ele.
    details         JSONB,

    -- A chave natural, ao lado do id sintético, como manda a convenção. Ela é
    -- uma GUARDA, não o mecanismo de reprocessamento: quem reprocessa apaga a
    -- medição inteira. Se um dia o código perder o DELETE, o banco recusa a
    -- duplicata em vez de somar cortes calado.
    --
    -- `NULLS NOT DISTINCT` é PostgreSQL 15+ (aqui é 17) e é obrigatório: com o
    -- padrão, dois cortes no mesmo instante — que têm `band` NULL — seriam
    -- considerados diferentes e a constraint não protegeria nada. Com `band` no
    -- meio, dois textos entrando no mesmo instante em faixas diferentes
    -- continuam sendo dois eventos legítimos.
    CONSTRAINT video_events_unique
        UNIQUE NULLS NOT DISTINCT (measurement_id, kind, start_ms, band)
);

-- "Todos os cortes que caem nos 3 primeiros segundos, em qualquer vídeo" — a
-- pergunta ENTRE vídeos, que a constraint (que começa por measurement_id) não
-- atende.
CREATE INDEX IF NOT EXISTS video_events_kind_idx
    ON video_events (kind, start_ms);

COMMENT ON TABLE video_events IS
    'O que aconteceu e quando. end_ms NULL e evento instantaneo, nunca 0. '
    'Campo de details que aparecer num WHERE ganha migration e vira coluna.';


-- ---------------------------------------------------------------------------
-- A construção de cada vídeo em uma linha. A view não guarda nada: é a consulta
-- com nome, pelo mesmo motivo da 003.
--
-- Existe porque a conversão de milissegundo para segundo e a divisão por
-- `measured_seconds` vão se repetir no relatório, no desempenho e em toda
-- pergunta de cruzamento — e repetir a regra em seis lugares é seis lugares
-- para errar quando ela mudar.
--
-- NÃO é o caminho quente. O score lê o rollup em `content_analyses`, que é uma
-- linha por vídeo. Esta view varre a série densa, e a dez mil vídeos isso é
-- quase um milhão de linhas: ela é para o relatório e para quem pergunta, nunca
-- para dentro de um laço.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_video_shape AS
SELECT
    m.content_id,
    m.model,
    m.measurement_version,
    m.measured_seconds,
    m.sample_fps,

    (SELECT count(*) FROM video_events e
      WHERE e.measurement_id = m.id AND e.kind = 'corte')            AS cuts,

    CASE WHEN m.measured_seconds > 0 THEN
        (SELECT count(*) FROM video_events e
          WHERE e.measurement_id = m.id AND e.kind = 'corte')
        * 60.0 / m.measured_seconds
    END                                                              AS cuts_per_minute,

    (SELECT min(e.start_ms) FROM video_events e
      WHERE e.measurement_id = m.id AND e.kind = 'corte') / 1000.0   AS first_cut_seconds,

    (SELECT sum(coalesce(e.end_ms, e.start_ms) - e.start_ms) FROM video_events e
      WHERE e.measurement_id = m.id AND e.kind = 'silencio') / 1000.0
                                                                     AS silence_seconds,

    -- Texto no topo e texto embaixo são construções diferentes: um é headline,
    -- o outro é legenda queimada. Somar os dois esconderia justamente isso.
    (SELECT sum(coalesce(e.end_ms, e.start_ms) - e.start_ms) FROM video_events e
      WHERE e.measurement_id = m.id AND e.kind = 'texto' AND e.band <= 1) / 1000.0
                                                                     AS headline_seconds,
    (SELECT sum(coalesce(e.end_ms, e.start_ms) - e.start_ms) FROM video_events e
      WHERE e.measurement_id = m.id AND e.kind = 'texto' AND e.band >= 6) / 1000.0
                                                                     AS caption_seconds,

    (SELECT count(DISTINCT e.shot_group) FROM video_events e
      WHERE e.measurement_id = m.id AND e.kind = 'plano')            AS distinct_shots,

    (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY s.luma)
       FROM video_samples s WHERE s.measurement_id = m.id)           AS luma_median,
    (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY s.motion)
       FROM video_samples s WHERE s.measurement_id = m.id)           AS motion_median

FROM video_measurements m;


INSERT INTO schema_migrations (version) VALUES ('007_decomposicao')
ON CONFLICT (version) DO NOTHING;

COMMIT;
