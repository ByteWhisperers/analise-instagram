"""Confere a decomposicao do video contra PostgreSQL real.

Banco descartavel, criado e derrubado aqui. Nao encosta no banco real.

O que se testa e a regra que a migration 007 existe para sustentar: **medir de
novo APAGA a medicao anterior**. Isso parece detalhe e nao e. Medir a 1 quadro
por segundo e depois a 2 deixaria as amostras impares antigas vivas, e a serie
passaria a ter duas grades misturadas — sem erro nenhum, sem linha vermelha,
e com toda media por instante em cima dela silenciosamente errada.

Um UPSERT nao resolveria: ele casa linha a linha e a linha velha que nao tem
par sobrevive. Por isso a unica porta de escrita apaga antes de inserir.

O outro fio e a fronteira de idioma. As chaves que entram sao as que
`formato.serie()` produz (`instante_ms`, `brilho`, `movimento`); as colunas sao
inglesas. Se alguem vazar coluna para fora do repositorio, cai aqui.

    .venv\\Scripts\\python.exe tests\\test_repos_visao.py
"""

from _pg import Placar, abrir_banco_de_teste, fechar_banco_de_teste

from repos import ErroDeRepositorio, contents, media, niches, profiles, visao

p = Placar()
cfg, cx = abrir_banco_de_teste()

MODELO = "ffmpeg"
VERSAO = "decomposicao-v1"


def amostra(instante_ms, brilho, movimento=None, sonoridade=None, faixas=None,
            rostos=None, fracao_do_rosto=None):
    """Uma amostra no formato que `formato.serie()` devolve."""
    return {"instante_ms": instante_ms, "brilho": brilho,
            "brilho_baixo": None, "brilho_alto": None, "saturacao": 20.0,
            "matiz": None, "movimento": movimento, "movimento_u": None,
            "movimento_v": None, "energia_de_borda": None,
            "faixas_de_borda": faixas, "centro_x": None, "centro_y": None,
            "sonoridade": sonoridade, "rostos": rostos,
            "fracao_do_rosto": fracao_do_rosto}


try:
    nicho = niches.obter_ou_criar(cx, "receitas")
    perfil = profiles.salvar(cx, {"usuario": "casa_verde", "seguidores": 84000})
    profiles.ligar_ao_nicho(cx, perfil, nicho)

    alvo = contents.salvar(
        cx, {"id": "MEDIDO", "tipo": "reel", "e_video": True,
             "link": "https://www.instagram.com/reel/MEDIDO/"}, perfil)
    outro = contents.salvar(
        cx, {"id": "NAO_MEDIDO", "tipo": "reel", "e_video": True,
             "link": "https://www.instagram.com/reel/NAO_MEDIDO/"}, perfil)
    for conteudo, codigo in ((alvo, "MEDIDO"), (outro, "NAO_MEDIDO")):
        media.registrar(cx, conteudo, "video",
                        r"C:\dados\perfis\casa_verde\%s\midia.mp4" % codigo)

    # O arranjo e commitado aqui de proposito. Mais abaixo ha erros ESPERADOS,
    # e o `rollback` que os limpa volta ate o ultimo commit — sem este, ele
    # levaria o perfil e os conteudos junto, e o teste quebraria por causa do
    # proprio teste.
    cx.commit()

    # ---------------------------------------------------- gravar e reler
    p.secao("a serie densa sobrevive a ida e volta")

    escrito = visao.substituir(
        cx, alvo, MODELO, VERSAO, fps=2, duracao_s=1.5, gasto_ms=9600,
        amostras=[amostra(0, 124.2, 0.0, -11.82),
                  amostra(500, 19.5, 104.6, -31.0),
                  amostra(1000, 90.1, 12.3, None)],
        eventos=[{"tipo": "corte", "inicio_ms": 33, "fim_ms": None,
                  "forca": 42.4},
                 {"tipo": "corte", "inicio_ms": 900, "fim_ms": None,
                  "forca": 11.2},
                 {"tipo": "preto", "inicio_ms": 1334, "fim_ms": 2334,
                  "forca": None}])

    p.conferir("tres amostras entraram", escrito["amostras"], 3)
    p.conferir("tres eventos entraram", escrito["eventos"], 3)

    lida = visao.serie(cx, alvo)
    p.conferir("e tres voltam", len(lida), 3)
    p.conferir("em ordem de tempo",
               [a["instante_ms"] for a in lida], [0, 500, 1000])
    p.conferir("o brilho volta igual", lida[0]["brilho"], 124.2)
    p.conferir("as chaves voltam em portugues, nao em coluna",
               sorted(lida[0])[:4],
               ["brilho", "brilho_alto", "brilho_baixo", "centro_x"])
    # A regra da 001 atravessando: nao medido continua nao medido.
    p.conferir("o que nao foi medido volta None, nunca 0",
               lida[2]["sonoridade"], None)
    p.conferir("e o que foi medido como zero volta zero",
               lida[0]["movimento"], 0.0)

    p.secao("o cabecalho guarda a grade")

    cabecalho = visao.medicao(cx, alvo)
    # Sem isto a serie e um monte de numeros sem saber de quanto em quanto
    # tempo foram tirados — e `movimento` a 1 fps e a 2 fps sao grandezas
    # diferentes com o mesmo nome.
    p.conferir("o fps da amostragem fica registrado", cabecalho["sample_fps"], 2.0)
    p.conferir("com a duracao medida", cabecalho["measured_seconds"], 1.5)
    p.conferir("e o custo em ms, para a conta de CPU ser medida",
               cabecalho["elapsed_ms"], 9600)
    p.conferir("as contagens batem com o que entrou",
               (cabecalho["samples_count"], cabecalho["events_count"]), (3, 3))

    # ------------------------------------------------------ os eventos
    p.secao("os eventos: esparsos, e filtraveis pela forca")

    todos = visao.eventos(cx, alvo)
    p.conferir("os tres voltam em ordem",
               [(e["tipo"], e["inicio_ms"]) for e in todos],
               [("corte", 33), ("corte", 900), ("preto", 1334)])
    p.conferir("corte nao tem duracao: fim_ms None, nunca 0",
               todos[0]["fim_ms"], None)
    p.conferir("o preto tem", todos[2]["fim_ms"], 2334)

    # O limiar de captura e baixo de proposito (ver midia.LIMIAR_DO_SCDET):
    # medido em 03/09, de 10 para 14 a contagem de cortes cai pela metade.
    # Como a forca fica guardada, apertar o criterio e um WHERE — e nao
    # decodificar os 15 videos outra vez.
    p.conferir("apertar o criterio e um filtro, nao uma medicao nova",
               len(visao.eventos(cx, alvo, kind="corte", forca_minima=14.0)), 1)
    p.conferir("e com o piso baixo os dois aparecem",
               len(visao.eventos(cx, alvo, kind="corte")), 2)

    p.secao("o repositorio recusa tipo que o CHECK recusaria")

    # Erro nomeado antes de ir ao banco, em vez de violacao de CHECK crua.
    # Mesmo motivo de `observacoes.KINDS`.
    try:
        visao.substituir(cx, outro, MODELO, VERSAO,
                         eventos=[{"tipo": "zoom", "inicio_ms": 0}])
        p.conferir_que("tipo invalido devia ter sido recusado", False)
    except ValueError as erro:
        p.conferir_que("tipo invalido da erro nomeado", "zoom" in str(erro))
        p.conferir_que("e o erro lista os aceitos", "corte" in str(erro))
    cx.rollback()
    p.conferir_que("e nada do evento invalido entrou",
                   visao.medicao(cx, outro) is None)

    try:
        visao.substituir(cx, None, MODELO, VERSAO)
        p.conferir_que("sem conteudo devia ter sido recusado", False)
    except ErroDeRepositorio as erro:
        p.conferir_que("sem conteudo, erro de repositorio",
                       "conteudo_id" in str(erro))
    cx.rollback()

    # ------------------------------------------ A CONFERENCIA QUE IMPORTA
    p.secao("medir de novo com outra grade nao mistura as duas")

    visao.substituir(
        cx, alvo, MODELO, VERSAO, fps=2, duracao_s=2.0,
        amostras=[amostra(0, 100.0), amostra(500, 101.0),
                  amostra(1000, 102.0), amostra(1500, 103.0)],
        eventos=[{"tipo": "corte", "inicio_ms": 33, "forca": 42.4}])
    p.conferir("a 2 por segundo, quatro amostras", len(visao.serie(cx, alvo)), 4)

    # Agora a 1 por segundo: os instantes 500 e 1500 NAO existem mais nesta
    # grade. Se a medicao anterior nao for apagada, eles sobrevivem e a serie
    # passa a ter dois passos misturados.
    visao.substituir(
        cx, alvo, MODELO, VERSAO, fps=1, duracao_s=2.0,
        amostras=[amostra(0, 50.0), amostra(1000, 51.0)],
        eventos=[{"tipo": "corte", "inicio_ms": 33, "forca": 42.4}])

    depois = visao.serie(cx, alvo)
    p.conferir("a 1 por segundo, sobram DUAS amostras", len(depois), 2)
    p.conferir("e nenhum instante da grade velha sobreviveu",
               [a["instante_ms"] for a in depois], [0, 1000])
    p.conferir("o brilho e o novo, nao o antigo", depois[0]["brilho"], 50.0)
    p.conferir("o cabecalho diz a grade nova",
               visao.medicao(cx, alvo)["sample_fps"], 1.0)

    # O evento repetido em duas rodadas nao pode virar dois cortes no mesmo
    # instante: seria somar cortes calado, que e o defeito que a constraint
    # `video_events_unique` guarda como rede.
    p.conferir("nem os eventos duplicaram",
               len(visao.eventos(cx, alvo, kind="corte")), 1)

    p.conferir_que("e nao sobrou cabecalho orfao",
                   cx.execute("SELECT count(*) FROM video_measurements "
                              "WHERE content_id = %s", (alvo,)).fetchone()[0] == 1)
    p.conferir_que(
        "nem amostra orfa: o CASCADE levou tudo",
        cx.execute("SELECT count(*) FROM video_samples s "
                   "LEFT JOIN video_measurements m ON m.id = s.measurement_id "
                   "WHERE m.id IS NULL").fetchone()[0] == 0)

    # ---------------------------------------------------------- a fila
    p.secao("a fila olha a evidencia, nao o resumo")

    fila = visao.sem_medicao(cx, MODELO, VERSAO)
    codigos = [item["codigo"] for item in fila]
    p.conferir_que("o ja medido saiu da fila", "MEDIDO" not in codigos)
    p.conferir_que("o nao medido continua nela", "NAO_MEDIDO" in codigos)
    p.conferir_que("e a fila traz o caminho do arquivo",
                   fila[0]["caminho"].endswith("midia.mp4"))
    # Outro produtor nao herda o trabalho deste: e o que permite comparar dois
    # produtores no mesmo video, que e a razao de `model` existir.
    p.conferir("produtor diferente ve os dois por medir",
               len(visao.sem_medicao(cx, "ffmpeg+numpy", VERSAO)), 2)

    # ------------------------------------------------------- a view
    p.secao("v_video_shape: a construcao em uma linha")

    visao.substituir(
        cx, alvo, MODELO, VERSAO, fps=2, duracao_s=60.0,
        amostras=[amostra(0, 100.0, 5.0), amostra(500, 120.0, 25.0),
                  amostra(1000, 110.0, 15.0)],
        eventos=[{"tipo": "corte", "inicio_ms": 500, "forca": 30.0},
                 {"tipo": "corte", "inicio_ms": 3000, "forca": 20.0},
                 {"tipo": "silencio", "inicio_ms": 4000, "fim_ms": 5500},
                 {"tipo": "texto", "inicio_ms": 0, "fim_ms": 8000,
                  "faixa": 0},
                 {"tipo": "texto", "inicio_ms": 0, "fim_ms": 6000,
                  "faixa": 7}])

    forma = visao.forma(cx, alvo)
    p.conferir("conta os cortes", forma["cuts"], 2)
    p.conferir("e por minuto, usando a duracao MEDIDA",
               round(float(forma["cuts_per_minute"]), 1), 2.0)
    p.conferir("o primeiro corte em segundos",
               float(forma["first_cut_seconds"]), 0.5)
    p.conferir("o silencio somado", float(forma["silence_seconds"]), 1.5)
    # Headline em cima e legenda embaixo sao construcoes diferentes. Somar as
    # duas esconderia justamente a diferenca que interessa.
    p.conferir("headline e legenda contam separado",
               (float(forma["headline_seconds"]), float(forma["caption_seconds"])),
               (8.0, 6.0))
    p.conferir("a mediana do brilho sai da serie",
               float(forma["luma_median"]), 110.0)

    p.secao("rosto: medido-e-nao-ha e nunca-olhei sao coisas diferentes")

    # A distincao inteira da migration 008 esta nestas quatro linhas. Um video
    # medido no nivel 1 tem `faces` NULL — ninguem olhou. Um medido no nivel 2
    # onde nao ha ninguem tem `faces` = 0 — olhou e nao ha. Confundir os dois
    # faria `receitasaprenda`, que de fato nao mostra gente, ficar igual a um
    # video que nunca passou pelo detector.
    visao.substituir(
        cx, alvo, MODELO, VERSAO, fps=2, duracao_s=2.0,
        amostras=[amostra(0, 100.0, rostos=1, fracao_do_rosto=0.0561),
                  amostra(500, 100.0, rostos=0, fracao_do_rosto=0.0),
                  amostra(1000, 100.0),
                  amostra(1500, 100.0, rostos=2, fracao_do_rosto=0.09)])

    lida = visao.serie(cx, alvo)
    p.conferir("o rosto detectado volta", lida[0]["rostos"], 1)
    p.conferir("com a fracao do quadro", round(lida[0]["fracao_do_rosto"], 4),
               0.0561)
    p.conferir("olhou e nao ha ninguem: ZERO", lida[1]["rostos"], 0)
    p.conferir("ninguem olhou: NULL", lida[2]["rostos"], None)
    p.conferir_que("e os dois nao se confundem",
                   lida[1]["rostos"] is not None and lida[2]["rostos"] is None)

    forma = visao.forma(cx, alvo)
    # A fracao sai sobre as amostras OLHADAS (3), nao sobre todas (4): incluir a
    # nao-olhada no denominador diluiria a medida com um "nao sei".
    p.conferir("a view conta a fracao so sobre o que foi olhado",
               round(float(forma["face_fraction"]), 3), 0.667)

    p.secao("apagar")

    p.conferir("apagar devolve quantos cabecalhos sairam",
               visao.apagar_do_conteudo(cx, alvo, MODELO), 1)
    p.conferir("e depois nao ha serie", visao.serie(cx, alvo), [])
    p.conferir("nem evento", visao.eventos(cx, alvo), [])
    p.conferir_que("o video volta para a fila",
                   "MEDIDO" in [i["codigo"]
                                for i in visao.sem_medicao(cx, MODELO, VERSAO)])

    cx.commit()

finally:
    fechar_banco_de_teste(cfg, cx)

p.encerrar("decomposicao do video")
