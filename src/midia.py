"""Encontrar o ffmpeg e extrair audio.

Separado da transcricao porque o problema e outro: aqui e so lidar com o
sistema (achar o executavel, rodar o processo). A transcricao nao precisa
saber nada disso.
"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

TAXA_DE_AMOSTRAGEM = 16000  # o que o Whisper espera; menos que isso ele reamostra

_PASTA_WINGET = (
    Path(os.environ.get("LOCALAPPDATA", ""))
    / "Microsoft" / "WinGet" / "Packages"
)


class ErroDeMidia(Exception):
    """Falha ao achar o ffmpeg ou ao extrair o audio."""


def achar_ffmpeg():
    """Devolve o caminho do ffmpeg.

    Tenta o PATH primeiro. Se o terminal foi aberto antes da instalacao, o PATH
    ainda esta velho - por isso procura tambem na pasta do WinGet.
    """
    no_path = shutil.which("ffmpeg")
    if no_path:
        return no_path

    if _PASTA_WINGET.is_dir():
        for encontrado in _PASTA_WINGET.glob("*FFmpeg*/**/bin/ffmpeg.exe"):
            return str(encontrado)

    raise ErroDeMidia(
        "Nao achei o ffmpeg.\n"
        "Se ele acabou de ser instalado, feche este terminal e abra outro.\n"
        "Para instalar:  winget install Gyan.FFmpeg"
    )


# ------------------------------------------------------------------ medir
#
# O ffmpeg nao serve so para escrever video: ele LE. Os leitores abaixo
# devolvem texto cru, sem interpretar nada — quem interpreta e `formato.py`,
# que e funcao pura e da para conferir sem ter mp4 na maquina.
#
# Sao DUAS passadas por video, nao quatro: a deteccao de cena precisa da taxa
# de quadros cheia, e o resto cabe junto numa passada a 1 quadro por segundo.


LIMIAR_DE_CENA = 0.3  # acima disto, o quadro mudou o bastante para ser corte


def _rodar(comando, timeout=900, cwd=None):
    """Roda o ffmpeg e devolve (stdout, stderr). Nao levanta por codigo de saida.

    O `volumedetect` e o `cropdetect` escrevem no stderr e ainda assim terminam
    bem; tratar stderr como falha perderia justamente a medida.

    `cwd` existe para a passada fundida escrever os arquivos de metadata por
    nome puro — caminho absoluto do Windows quebra o filtro no dois-pontos.
    """
    try:
        resultado = subprocess.run(comando, capture_output=True, text=True,
                                   timeout=timeout, errors="replace", cwd=cwd)
    except subprocess.TimeoutExpired:
        raise ErroDeMidia("O ffmpeg passou de %ds medindo. Arquivo grande "
                          "demais ou travado." % timeout)
    return resultado.stdout or "", resultado.stderr or ""


def ler_cortes(video, ffmpeg=None, limiar=LIMIAR_DE_CENA):
    """Os segundos em que a cena muda. Passada de taxa cheia.

    `scene` compara cada quadro com o anterior e devolve 0 a 1. Acima do
    limiar, houve corte. Nao e perfeito — movimento de camera forte tambem
    pontua — mas e a medida que existe sem modelo nenhum, e serve para
    comparar videos entre si, que e o que interessa.
    """
    executavel = ffmpeg or achar_ffmpeg()
    saida, erro = _rodar([
        executavel, "-hide_banner", "-nostats",
        "-i", str(video),
        "-vf", "select='gt(scene,%s)',metadata=print:file=-" % limiar,
        "-an", "-f", "null", "-",
    ])
    return saida + erro


def ler_imagem(video, ffmpeg=None, por_segundo=1):
    """Brilho, saturacao e tarjas. Passada leve, a 1 quadro por segundo.

    Tres medidas na mesma corrente porque as tres querem os mesmos quadros:
    decodificar o video de novo para cada uma seria pagar tres vezes.
    """
    executavel = ffmpeg or achar_ffmpeg()
    saida, erro = _rodar([
        executavel, "-hide_banner", "-nostats",
        "-i", str(video),
        "-vf", "fps=%d,cropdetect,signalstats,metadata=print:file=-" % por_segundo,
        "-an", "-f", "null", "-",
    ])
    return saida + erro


def ler_audio(video, ffmpeg=None):
    """Volume medio e de pico, em dB. Vazio quando o video e mudo."""
    executavel = ffmpeg or achar_ffmpeg()
    if not tem_audio(video, executavel):
        return ""
    saida, erro = _rodar([
        executavel, "-hide_banner", "-nostats",
        "-i", str(video),
        "-af", "volumedetect", "-vn", "-f", "null", "-",
    ])
    return saida + erro


# ------------------------------------------------- medir, a passada fundida
#
# Os quatro leitores acima sao a primeira geracao: cada um decodifica o video
# de novo, e juntos guardam quatro numeros. Os dois abaixo sao a segunda —
# UMA passada de video e uma de audio, devolvendo a serie inteira no tempo.
#
# Medido nesta maquina em 03/09/2026, num video de 1080x1920 e 50,7s:
#
#     `signalstats` a taxa cheia .................... 47,2s  (0,93x!)
#     `ler_cortes` sozinho, como esta acima .......... 6,5s
#     a passada fundida abaixo ....................... 9,6s
#     `ler_som` abaixo ............................... 0,5s
#
# As tres passadas de hoje somam ~14,5s. A fundida custa 9,6s e devolve cem
# vezes mais dado. Nao e otimizacao: e que decodificar tres vezes o mesmo
# arquivo para olhar coisas diferentes sempre foi o desperdicio.

FPS_DE_AMOSTRA = 2       # a grade da serie densa, em quadros por segundo

# O limiar do `scdet` e um PISO DE CAPTURA, nao um julgamento — e a diferenca
# importa mais do que parece.
#
# Medido em 03/09/2026 no post `Dcb-ryZBmwe` (57,9s), variando so o limiar:
#
#     threshold=10 -> 17 cortes        threshold=24 ->  5
#     threshold=14 ->  9 cortes        threshold=30 ->  1
#     threshold=18 ->  8 cortes        (`select=scene` a 0.3, em 02/09: 11)
#
# A curva e ingreme: entre 10 e 14 a contagem cai pela metade. Ou seja, "cortes
# por minuto" e muito mais sensivel ao limiar do que o numero sozinho deixa
# parecer, e publicar um sem o outro seria esconder isso.
#
# Por isso o piso fica baixo e a FORCA de cada corte e guardada junto: apertar
# o criterio depois vira `WHERE forca >= 14`, sem decodificar nada de novo. O
# contrario — afrouxar depois de ter jogado fora os candidatos fracos — exigiria
# ler os 15 videos outra vez. Guardar o fraco e barato; readquiri-lo, nao.
#
# CUIDADO: a escala do `scdet` e 0..100 e a do `select=scene` e 0..1. As
# contagens de 02/09 NAO sao comparaveis com estas (a razao medida nos 15 foi
# de 1,00 a 1,55, mediana 1,06). E para isso que existe a versao da medicao.
LIMIAR_DO_SCDET = 10.0
SILENCIO_DB = -40.0      # abaixo disto, e pausa
SILENCIO_MINIMO_S = 0.3  # pausa mais curta que isto e respiracao, nao silencio


def ler_fundido(video, ffmpeg=None, fps=FPS_DE_AMOSTRA,
                limiar=LIMIAR_DO_SCDET):
    """Uma passada so, dois ramos. Devolve (texto dos eventos, texto da serie).

    O `split` divide a decodificacao em dois caminhos que querem taxas
    diferentes:

    - **ramo cheio**, todo quadro: `scdet` (corte, com a FORCA dele — coisa que
      o `select='gt(scene,..)'` nao da), `blackdetect` e `freezedetect`. Corte
      so aparece na taxa cheia; a 2 quadros por segundo, metade some.
    - **ramo leve**, a `fps`: `cropdetect` e `signalstats`. O `signalstats` na
      taxa cheia custa 47s por video — cinco vezes a passada inteira — e nao
      responde nada que a 2 por segundo ja nao responda.

    **Cada ramo escreve no seu arquivo, nao os dois no stdout.** Os dois
    `metadata=print` correm em paralelo, e um bloco `frame:` de um ramo pode
    ser partido no meio pelo outro. Ninguem repara enquanto nao repara — e ai o
    brilho de um quadro fica pendurado no instante errado.

    Os arquivos sao citados pelo nome puro, com o ffmpeg rodando de dentro da
    pasta. Caminho absoluto do Windows quebra o filtro no dois-pontos de `C:`,
    **mesmo escapado** — o mesmo problema que `editar._bloco_de_texto` ja
    resolve assim para a fonte.
    """
    executavel = ffmpeg or achar_ffmpeg()
    pasta = Path(tempfile.mkdtemp(prefix="medir-"))
    try:
        corrente = (
            "[0:v]split=2[cheia][leve];"
            "[cheia]scdet=threshold=%s,blackdetect=d=0.1,freezedetect=d=0.5,"
            "metadata=print:file=eventos.txt[a];"
            "[leve]fps=%s,cropdetect,signalstats,"
            "metadata=print:file=serie.txt[b]"
        ) % (limiar, fps)

        _, erro = _rodar([
            executavel, "-hide_banner", "-nostats",
            "-i", str(Path(video).resolve()),
            "-filter_complex", corrente,
            "-map", "[a]", "-f", "null", "-",
            "-map", "[b]", "-f", "null", "-",
        ], cwd=pasta)

        # O stderr vai junto com os eventos: `blackdetect` escreve metadata E
        # log, e alguns builds so dao o log.
        return _ler_texto(pasta / "eventos.txt") + erro, \
            _ler_texto(pasta / "serie.txt")
    finally:
        shutil.rmtree(pasta, ignore_errors=True)


def ler_som(video, ffmpeg=None):
    """A curva do audio no tempo. Vazio quando o video e mudo.

    Tres medidas na mesma corrente, e a ordem importa:

    - `volumedetect` fica na frente e **continua igual ao que sempre foi**, para
      os 15 videos medidos em 02/09 seguirem comparaveis com os proximos.
    - `ebur128=metadata=1` da a sonoridade momentanea a cada 100ms — a CURVA.
    - `silencedetect` acha as pausas.

    Por que a curva importa se o volume medio nao importa: o CLAUDE.md registra
    que o volume medio e artefato do Instagram (variou 1,6 dB em 15 videos de 4
    perfis, o que nenhum grupo de gente faz por escolha). Isso continua valendo.
    Mas normalizacao de plataforma e um ganho GLOBAL, e ganho global nao mexe na
    forma da curva: onde esta o pico, onde esta a pausa, se o audio sobe antes
    ou depois do corte. Isso e de quem editou, e nunca foi medido aqui.
    """
    executavel = ffmpeg or achar_ffmpeg()
    if not tem_audio(video, executavel):
        return ""
    saida, erro = _rodar([
        executavel, "-hide_banner", "-nostats",
        "-i", str(video),
        "-af", "volumedetect,ebur128=metadata=1,"
               "silencedetect=n=%sdB:d=%s,ametadata=print:file=-"
               % (SILENCIO_DB, SILENCIO_MINIMO_S),
        "-vn", "-f", "null", "-",
    ])
    return saida + erro


def ler_quadros(video, fps=FPS_DE_AMOSTRA, largura=180, altura=320):
    """Decodifica o video em quadros reduzidos. Devolve (tensor, instantes_ms).

    O tensor e `(N, altura, largura, 3)` em uint8 — 17 MB para um video de um
    minuto a 2 amostras por segundo, contra 1,25 MB a 64x64. A resolucao nao e
    arbitraria: a 64x64 o detector de texto perde a faixa, porque uma linha de
    legenda vira dois pixels de altura. A 180x320 ela sobrevive, e foi nessa
    escala que o gabarito de 03/09 foi conferido.

    Usa PyAV em vez de mandar o ffmpeg escrever quadros em disco: escrever e
    reler 100 PNGs custa mais que decodificar, e a maquina tem ~900 MB de RAM
    livres na pratica — o tensor cabe, os arquivos temporarios incomodam.

    Medido em 03/09 num video de 50,7s: 6,7s para decodificar, e 0,27s para
    TODA a derivacao em cima. A conta que pesa e a decodificacao, e ela ja e
    inevitavel.
    """
    import av  # local: o caminho so-ffmpeg do `medir` nao precisa dele
    import numpy as np

    passo = 1.0 / float(fps)
    quadros = []
    instantes = []
    try:
        recipiente = av.open(str(video))
    except Exception as erro:                      # noqa: BLE001 - vira ErroDeMidia
        raise ErroDeMidia("Nao consegui abrir %s para ler quadros: %s"
                          % (video, erro))
    try:
        trilha = recipiente.streams.video[0]
        trilha.thread_type = "AUTO"
        proximo = 0.0
        for quadro in recipiente.decode(trilha):
            if quadro.pts is None:
                continue
            instante = float(quadro.pts * trilha.time_base)
            if instante + 1e-6 < proximo:
                continue
            quadros.append(quadro.reformat(width=largura, height=altura,
                                           format="rgb24").to_ndarray())
            instantes.append(int(round(instante * 1000)))
            proximo += passo
    finally:
        recipiente.close()

    return np.array(quadros) if quadros else np.zeros((0, altura, largura, 3),
                                                      dtype="uint8"), instantes


def _ler_texto(arquivo):
    """O que o `metadata=print` deixou no arquivo. Ausente vira vazio.

    Ausente nao e erro: video mudo nao gera evento de audio, e video de um
    quadro so nao gera serie.
    """
    try:
        return arquivo.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def ler_ficha(video, ffmpeg=None):
    """Largura, altura, fps e duracao, do ffprobe. Uma linha de texto."""
    probe = _ffprobe(ffmpeg)
    if not probe:
        raise ErroDeMidia("Nao achei o ffprobe ao lado do ffmpeg.")

    resultado = subprocess.run([
        str(probe), "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate:format=duration",
        "-of", "default=nw=1",
        str(video),
    ], capture_output=True, text=True, errors="replace")
    return resultado.stdout or ""


def extrair_audio(video, destino_wav, ffmpeg=None):
    """Video -> WAV 16 kHz mono.

    O arquivo de audio fica muito menor que o video e e o formato que a
    transcricao consome direto, sem reamostragem.
    """
    executavel = ffmpeg or achar_ffmpeg()
    destino_wav.parent.mkdir(parents=True, exist_ok=True)

    comando = [
        executavel,
        "-y",                    # sobrescreve sem perguntar
        "-loglevel", "error",
        "-i", str(video),
        "-vn",                   # descarta o video
        "-ac", "1",              # mono
        "-ar", str(TAXA_DE_AMOSTRAGEM),
        "-c:a", "pcm_s16le",
        str(destino_wav),
    ]

    resultado = subprocess.run(comando, capture_output=True, text=True)

    if resultado.returncode != 0:
        raise ErroDeMidia(
            "O ffmpeg falhou em %s:\n%s" % (video.name, resultado.stderr.strip())
        )

    if not destino_wav.exists() or destino_wav.stat().st_size == 0:
        raise ErroDeMidia("O ffmpeg terminou sem erro, mas o audio saiu vazio: %s"
                          % video.name)

    return destino_wav


def _ffprobe(ffmpeg=None):
    """O ffprobe que mora ao lado do ffmpeg, ou None se nao houver."""
    executavel = ffmpeg or achar_ffmpeg()
    probe = Path(executavel).with_name("ffprobe.exe")
    return probe if probe.exists() else None


def dimensoes(video, ffmpeg=None):
    """`(largura, altura)` do video, em pixels. Levanta se nao der para ler.

    O enquadramento precisa disto para fazer a conta em inteiro em vez de em
    expressao do ffmpeg — ver `enquadrar.py`. Sem isto nao ha como prender o
    corte dentro da imagem.
    """
    probe = _ffprobe(ffmpeg)
    if not probe:
        raise ErroDeMidia(
            "Nao achei o ffprobe ao lado do ffmpeg. Ele vem junto na "
            "instalacao normal:  winget install Gyan.FFmpeg")

    comando = [
        str(probe),
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height",
        "-of", "csv=p=0:s=x",
        str(video),
    ]
    resultado = subprocess.run(comando, capture_output=True, text=True)
    bruto = (resultado.stdout or "").strip().splitlines()

    if resultado.returncode != 0 or not bruto:
        raise ErroDeMidia(
            "Nao consegui ler as dimensoes de %s.\n%s"
            % (Path(video).name, (resultado.stderr or "").strip()[:300]))

    try:
        largura, altura = bruto[0].split("x")[:2]
        return int(largura), int(altura)
    except ValueError:
        raise ErroDeMidia(
            "O ffprobe devolveu algo que nao sao dimensoes para %s: %r"
            % (Path(video).name, bruto[0]))


def tem_audio(video, ffmpeg=None):
    """Diz se o arquivo tem trilha de audio. Video mudo nao vale transcrever."""
    probe = _ffprobe(ffmpeg)
    if not probe:
        return True  # sem ffprobe, deixa a extracao decidir

    comando = [
        str(probe),
        "-loglevel", "error",
        "-select_streams", "a",
        "-show_entries", "stream=codec_type",
        "-of", "csv=p=0",
        str(video),
    ]
    resultado = subprocess.run(comando, capture_output=True, text=True)
    return "audio" in resultado.stdout
