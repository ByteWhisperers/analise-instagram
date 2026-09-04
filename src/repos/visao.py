"""A decomposição do vídeo: a série densa e os eventos esparsos.

`content_analyses` (migration 001) guarda o **resumo** de um vídeo: uma linha,
um JSONB, quatro números. Aqui é a evidência de onde o resumo saiu — o brilho de
cada instante e o instante de cada corte.

As duas perguntas que só estas tabelas respondem:

- **"O corte cai na palavra ou no silêncio?"** — precisa do INSTANTE do corte, e
  o resumo guardava só a contagem. `transcript_words` guarda o instante da fala
  desde a 002; faltava o outro lado do cruzamento.
- **"Os três primeiros segundos são diferentes do resto do próprio vídeo?"** —
  precisa da série, e o resumo guardava só a mediana dela.

**Série e evento são coisas diferentes, e por isso são tabelas diferentes.** A
série tem grade (uma linha a cada 1/fps, sempre); o evento não tem, e dois
eventos podem cair no mesmo instante — texto entrando em cima e embaixo.

**Uma porta de escrita só: `substituir`.** Reprocessar apaga a medição inteira
antes de inserir. Um UPSERT casaria linha a linha e deixaria viva a amostra
velha sem par, misturando duas grades numa série só — calado, e é o pior tipo
de erro: aquele que não dá erro.

**A fronteira de idioma mora aqui**, como em todo repositório: as chaves em
português (`instante_ms`, `brilho`, `tipo`, `inicio_ms`) são as que
`formato.serie()` e `formato.eventos()` produzem; as colunas em inglês são as da
tabela. A tradução não vaza para fora deste módulo.
"""

import json

from ._comum import dicts, exigir, id_de

COLUNAS_DA_MEDICAO = ("id", "content_id", "model", "measurement_version",
                      "sample_fps", "measured_seconds", "elapsed_ms",
                      "samples_count", "events_count", "created_at")

COLUNAS_DA_AMOSTRA = ("at_ms", "luma", "luma_low", "luma_high", "saturation",
                      "hue", "motion", "motion_u", "motion_v", "edge_energy",
                      "edge_bands", "center_x", "center_y", "loudness",
                      "faces", "face_area")

COLUNAS_DO_EVENTO = ("id", "kind", "start_ms", "end_ms", "strength", "band",
                     "shot_group", "details")

# A mesma lista fechada do CHECK da tabela. Repetida aqui porque o repositório é
# a fronteira: rejeitar antes de ir ao banco dá erro nomeado em vez de violação
# de CHECK crua. Mesmo motivo de `observacoes.KINDS`.
KINDS = ("corte", "transicao", "preto", "congelado", "silencio", "pico",
         "texto", "plano")

# Cada coluna da amostra e a chave em português de onde ela vem. A ordem é a de
# COLUNAS_DA_AMOSTRA, porque é ela que monta o INSERT.
_DE_PORTUGUES = {
    "at_ms": "instante_ms",
    "luma": "brilho",
    "luma_low": "brilho_baixo",
    "luma_high": "brilho_alto",
    "saturation": "saturacao",
    "hue": "matiz",
    "motion": "movimento",
    "motion_u": "movimento_u",
    "motion_v": "movimento_v",
    "edge_energy": "energia_de_borda",
    "edge_bands": "faixas_de_borda",
    "center_x": "centro_x",
    "center_y": "centro_y",
    "loudness": "sonoridade",
    "faces": "rostos",
    "face_area": "fracao_do_rosto",
}


def substituir(conexao, conteudo_id, modelo, versao, amostras=None,
               eventos=None, fps=None, duracao_s=None, gasto_ms=None):
    """Grava a medição de um vídeo. Devolve `{"medicao_id", "amostras", "eventos"}`.

    **Apaga a medição anterior deste (conteúdo, modelo, versão) antes.** Ver o
    cabeçalho do módulo: é a única forma de não misturar duas grades.

    `fps` é a grade declarada da série. Sem ela as amostras são números sem
    saber de quanto em quanto tempo foram tirados, e duas medições com passo
    diferente ficam indistinguíveis.
    """
    exigir(conteudo_id, "conteudo_id")
    exigir(modelo, "modelo")
    exigir(versao, "versao")

    amostras = list(amostras or [])
    eventos = list(eventos or [])
    _recusar_kind_desconhecido(eventos)

    # O DELETE leva amostras e eventos junto, por ON DELETE CASCADE.
    conexao.execute(
        """
        DELETE FROM video_measurements
         WHERE content_id = %s AND model = %s AND measurement_version = %s
        """,
        (conteudo_id, modelo, versao))

    cursor = conexao.execute(
        """
        INSERT INTO video_measurements
            (content_id, model, measurement_version, sample_fps,
             measured_seconds, elapsed_ms, samples_count, events_count)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (conteudo_id, modelo, versao, fps, duracao_s, gasto_ms,
         len(amostras), len(eventos)))
    medicao_id = id_de(cursor)

    _gravar_amostras(conexao, medicao_id, amostras)
    _gravar_eventos(conexao, medicao_id, eventos)

    return {"medicao_id": medicao_id, "amostras": len(amostras),
            "eventos": len(eventos)}


def _recusar_kind_desconhecido(eventos):
    for evento in eventos:
        tipo = evento.get("tipo")
        if tipo not in KINDS:
            raise ValueError(
                "Tipo de evento desconhecido: %r. Os aceitos sao: %s."
                % (tipo, ", ".join(KINDS)))


def _gravar_amostras(conexao, medicao_id, amostras):
    if not amostras:
        return
    linhas = [
        tuple([medicao_id]
              + [amostra.get(_DE_PORTUGUES[coluna])
                 for coluna in COLUNAS_DA_AMOSTRA])
        for amostra in amostras
    ]
    with conexao.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO video_samples (measurement_id, %s) VALUES (%s)"
            % (", ".join(COLUNAS_DA_AMOSTRA),
               ", ".join(["%s"] * (len(COLUNAS_DA_AMOSTRA) + 1))),
            linhas)


def _gravar_eventos(conexao, medicao_id, eventos):
    if not eventos:
        return
    linhas = [
        (medicao_id, evento["tipo"], evento["inicio_ms"], evento.get("fim_ms"),
         evento.get("forca"), evento.get("faixa"), evento.get("grupo_de_plano"),
         _json(evento.get("detalhes")))
        for evento in eventos
    ]
    with conexao.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO video_events
                (measurement_id, kind, start_ms, end_ms, strength, band,
                 shot_group, details)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, linhas)


def _json(valor):
    if valor is None:
        return None
    return json.dumps(valor, ensure_ascii=False, default=str)


# ------------------------------------------------------------------ leitura


def medicao(conexao, conteudo_id, modelo=None, versao=None):
    """O cabeçalho da medição, ou None. A mais recente quando há mais de uma."""
    sql = ("SELECT %s FROM video_measurements WHERE content_id = %%s"
           % ", ".join(COLUNAS_DA_MEDICAO))
    parametros = [conteudo_id]
    if modelo:
        sql += " AND model = %s"
        parametros.append(modelo)
    if versao:
        sql += " AND measurement_version = %s"
        parametros.append(versao)
    sql += " ORDER BY created_at DESC LIMIT 1"
    linhas = dicts(conexao.execute(sql, parametros), COLUNAS_DA_MEDICAO)
    return linhas[0] if linhas else None


def serie(conexao, conteudo_id, modelo=None, versao=None):
    """As amostras em ordem de tempo, com as chaves em português."""
    cabecalho = medicao(conexao, conteudo_id, modelo, versao)
    if not cabecalho:
        return []
    linhas = dicts(conexao.execute(
        "SELECT %s FROM video_samples WHERE measurement_id = %%s ORDER BY at_ms"
        % ", ".join(COLUNAS_DA_AMOSTRA), (cabecalho["id"],)),
        COLUNAS_DA_AMOSTRA)
    return [{_DE_PORTUGUES[coluna]: linha[coluna]
             for coluna in COLUNAS_DA_AMOSTRA} for linha in linhas]


def eventos(conexao, conteudo_id, kind=None, forca_minima=None,
            modelo=None, versao=None):
    """Os eventos em ordem de tempo.

    `forca_minima` existe porque o limiar de captura é baixo de propósito: o
    `scdet` guarda cortes fracos com a força ao lado, e apertar o critério é um
    filtro aqui em vez de uma decodificação nova. Ver `midia.LIMIAR_DO_SCDET`.
    """
    cabecalho = medicao(conexao, conteudo_id, modelo, versao)
    if not cabecalho:
        return []
    sql = ("SELECT %s FROM video_events WHERE measurement_id = %%s"
           % ", ".join(COLUNAS_DO_EVENTO))
    parametros = [cabecalho["id"]]
    if kind:
        sql += " AND kind = %s"
        parametros.append(kind)
    if forca_minima is not None:
        sql += " AND strength >= %s"
        parametros.append(forca_minima)
    sql += " ORDER BY start_ms, kind"
    linhas = dicts(conexao.execute(sql, parametros), COLUNAS_DO_EVENTO)
    return [{"id": l["id"], "tipo": l["kind"], "inicio_ms": l["start_ms"],
             "fim_ms": l["end_ms"], "forca": l["strength"], "faixa": l["band"],
             "grupo_de_plano": l["shot_group"], "detalhes": l["details"]}
            for l in linhas]


def sem_medicao(conexao, modelo, versao=None, limite=200):
    """A fila: vídeos com arquivo em disco e sem medição deste produtor.

    Olha `video_measurements`, e não `content_analyses`: o rollup antigo pode
    existir sem a evidência nova, e nesse caso o vídeo precisa ser medido de
    novo, não pulado.
    """
    sql = """
        SELECT c.id, c.platform_content_id, m.storage_key
        FROM   contents c
        JOIN   media_assets m
               ON m.content_id = c.id
              AND m.asset_type = 'video'
              AND m.storage_provider = 'local'
        WHERE  c.content_type IN ('reel', 'video')
          AND  NOT EXISTS (
                   SELECT 1 FROM video_measurements v
                    WHERE v.content_id = c.id
                      AND v.model = %s
    """
    parametros = [modelo]
    if versao:
        sql += " AND v.measurement_version = %s"
        parametros.append(versao)
    sql += """
               )
        ORDER BY c.published_at DESC NULLS LAST
        LIMIT %s
    """
    parametros.append(limite)
    return [{"conteudo_id": l[0], "codigo": l[1], "caminho": l[2]}
            for l in conexao.execute(sql, parametros)]


def forma(conexao, conteudo_id, modelo=None):
    """Uma linha de `v_video_shape`: a construção do vídeo resumida."""
    colunas = ("content_id", "model", "measurement_version", "measured_seconds",
               "sample_fps", "cuts", "cuts_per_minute", "first_cut_seconds",
               "silence_seconds", "headline_seconds", "caption_seconds",
               "distinct_shots", "luma_median", "motion_median",
               "face_fraction", "face_area_median")
    sql = ("SELECT %s FROM v_video_shape WHERE content_id = %%s"
           % ", ".join(colunas))
    parametros = [conteudo_id]
    if modelo:
        sql += " AND model = %s"
        parametros.append(modelo)
    linhas = dicts(conexao.execute(sql, parametros), colunas)
    return linhas[0] if linhas else None


def apagar_do_conteudo(conexao, conteudo_id, modelo=None):
    """Derruba a medição de um vídeo. Devolve quantos cabeçalhos sairam."""
    sql = "DELETE FROM video_measurements WHERE content_id = %s"
    parametros = [conteudo_id]
    if modelo:
        sql += " AND model = %s"
        parametros.append(modelo)
    return conexao.execute(sql, parametros).rowcount
