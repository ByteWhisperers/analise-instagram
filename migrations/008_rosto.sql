-- =============================================================================
-- 008 — Tem gente na tela?
--
-- A 007 guardou o que o pixel diz por conta: luz, cor, movimento, borda, texto
-- numa faixa. Nada disso responde **se ha uma pessoa no quadro**, e essa e uma
-- variavel de construcao de primeira ordem — mostrar a cara e nao mostrar sao
-- duas receitas de video diferentes.
--
-- Medido em 03/09/2026 nos 15 videos, fracao das amostras com rosto:
--
--     receitas ............. 0,95 · 0,70 · 0,50 · 0,45
--     premiere ............. 0,78
--     receitasdepai ........ 0,62 · 0,62 · 0,59 · 0,46 · 0,26
--     receitasaprenda ...... 0,10 · 0,09 · 0,05 · 0,03 · 0,00
--
-- A separacao e limpa, e fecha com o que a 007 ja tinha mostrado: o perfil que
-- nao mostra a cara e o mesmo que corta EM CIMA da propria fala (92%, 82%, 73%
-- dos cortes sobre palavra). Narracao por cima, sem rosto, ritmo imposto.
--
-- DUAS COLUNAS, E NAO UMA TABELA. Rosto e uma medida POR AMOSTRA, na mesma
-- grade que ja existe — nao um evento com comeco e fim, e nao um agregado. Uma
-- tabela nova exigiria um join para responder "tinha rosto no gancho?", que e
-- exatamente a pergunta. E vale a regra que a 007 escreveu: campo que aparece
-- num WHERE vira coluna, e estes dois vao aparecer em todo WHERE.
--
-- POR QUE `face_area` E A DO MAIOR ROSTO, E NAO A SOMA. A pergunta e "o rosto
-- domina o enquadramento". Somar duas pessoas pequenas daria o mesmo numero de
-- uma cara grande, e sao duas construcoes diferentes.
--
-- O QUE ESTAS COLUNAS NAO SAO. Elas dizem que ha rosto e quanto do quadro ele
-- ocupa. **Nao dizem de quem e.** Nao ha reconhecimento, nao ha vetor de
-- identidade, nao ha comparacao entre videos. A restricao do projeto e "so
-- leitura, so perfil publico", e ela nao cobre biometria — detectar presenca de
-- pessoa e medir enquadramento; identificar pessoa seria outra coisa e nao
-- entra. Ver ADR 009.
--
-- NULL CONTINUA SENDO "NAO MEDI". Toda medicao feita antes desta migration, e
-- toda rodada com `--nivel` abaixo de 2, deixa as duas colunas NULL. Zero
-- afirmaria "olhei e nao ha ninguem", que e outra coisa — e a diferenca entre
-- as duas e justamente o que separa `receitasaprenda` (olhei, nao ha) de um
-- video nunca processado.
-- =============================================================================

BEGIN;

ALTER TABLE video_samples
    ADD COLUMN IF NOT EXISTS faces SMALLINT
        CHECK (faces IS NULL OR faces >= 0);

ALTER TABLE video_samples
    ADD COLUMN IF NOT EXISTS face_area REAL
        CHECK (face_area IS NULL OR (face_area >= 0 AND face_area <= 1));

COMMENT ON COLUMN video_samples.faces IS
    'Quantos rostos no quadro. NULL = nao medido (nivel abaixo de 2); '
    '0 = medido e nao ha ninguem. Presenca, nunca identidade.';

COMMENT ON COLUMN video_samples.face_area IS
    'Fracao do quadro ocupada pelo MAIOR rosto, 0..1. Nao e a soma: a pergunta '
    'e se o rosto domina o enquadramento, e duas pessoas pequenas nao sao uma '
    'cara grande.';


-- A construcao de cada video ganha "mostra gente, e quanto". Recriada inteira
-- porque `CREATE OR REPLACE VIEW` nao aceita acrescentar coluna no meio — as
-- de baixo sao novas e vao no fim, como manda o PostgreSQL.
DROP VIEW IF EXISTS v_video_shape;

CREATE VIEW v_video_shape AS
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

    -- Texto no topo e texto embaixo sao construcoes diferentes: um e headline,
    -- o outro e legenda queimada. Somar os dois esconderia isso.
    --
    -- E o `max` por faixa, nao a soma entre faixas: duas faixas vizinhas acesas
    -- ao mesmo tempo contariam o mesmo segundo duas vezes. Isso ja mordeu uma
    -- vez, em 03/09 — a consulta somava e deu 120s de legenda num video de 76s.
    (SELECT max(t.segundos) FROM (
        SELECT sum(coalesce(e.end_ms, e.start_ms) - e.start_ms) / 1000.0 AS segundos
          FROM video_events e
         WHERE e.measurement_id = m.id AND e.kind = 'texto' AND e.band <= 1
         GROUP BY e.band) t)                                         AS headline_seconds,

    (SELECT max(t.segundos) FROM (
        SELECT sum(coalesce(e.end_ms, e.start_ms) - e.start_ms) / 1000.0 AS segundos
          FROM video_events e
         WHERE e.measurement_id = m.id AND e.kind = 'texto' AND e.band >= 6
         GROUP BY e.band) t)                                         AS caption_seconds,

    (SELECT count(DISTINCT e.shot_group) FROM video_events e
      WHERE e.measurement_id = m.id AND e.kind = 'plano')            AS distinct_shots,

    (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY s.luma)
       FROM video_samples s WHERE s.measurement_id = m.id)           AS luma_median,
    (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY s.motion)
       FROM video_samples s WHERE s.measurement_id = m.id)           AS motion_median,

    -- `FILTER (WHERE faces IS NOT NULL)` no denominador tambem, e nao so no
    -- numerador: sem isso um video medido no nivel 1 daria 0,00 de rosto em vez
    -- de NULL, e "nao olhei" viraria "nao tem ninguem" calado.
    (SELECT avg((s.faces > 0)::int)::real
       FROM video_samples s
      WHERE s.measurement_id = m.id AND s.faces IS NOT NULL)         AS face_fraction,
    (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY s.face_area)
       FROM video_samples s
      WHERE s.measurement_id = m.id AND s.faces > 0)                 AS face_area_median

FROM video_measurements m;


INSERT INTO schema_migrations (version) VALUES ('008_rosto')
ON CONFLICT (version) DO NOTHING;

COMMIT;
