# ReplayToMP4

App separado que converte um replay do Chromia (`.sspre`) ou do Rhythia (`.rhr`) em MP4 com a interface do jogo.
Mapas em `.rhm` (Rhythia) e `.sspm` tambem sao aceitos.

    ReplayToMP4.bat                 # abre a janela (ou: python app.py)
    python replay2mp4.py replay.sspre -o video.mp4 --resolution 1920x1080 --fps 60
    python replay2mp4.py a.sspre b.rhr --encoder h264_nvenc      # varios, encode na GPU NVIDIA
    python replay2mp4.py replay.rhr --map mapa.rhm               # replay cujo mapa nao esta instalado no jogo

Instalar: `pip install -r requirements.txt` (customtkinter, numpy, pillow). Godot e ffmpeg nao vao no repositorio (passam do limite do GitHub): coloque em `bin/` o
`Godot_v3.5.3-stable_win64.exe` (https://github.com/godotengine/godot/releases/tag/3.5.3-stable) e o `ffmpeg.exe` (https://www.gyan.dev/ffmpeg/builds/).

## Como funciona
Um replay guarda so o cursor, acertos/erros, pausas e as configuracoes do jogador; quem desenha tudo
e o jogo. Para o video ficar identico, o app embute o proprio motor do jogo (`engine/`, copia do projeto
Chromia + Godot 3.5.3). Ele toca o replay com passo de tempo fixo, captura cada quadro (TCP local) e
manda para o ffmpeg. O audio vem do mapa, cortado conforme o tempo que o jogo tocou (speed mods, pausas,
skips) mais o som de hit. O volume e normalizado (as configs costumam deixar a musica em -28 dB);
"Use my in-game volumes" mantem os seus.

Os mapas sao lidos da pasta de dados do jogo (`%APPDATA%\SoundSpacePlus`): o mapa do replay precisa estar instalado.
A renderizacao precisa de uma janela do jogo, mas ela e criada fora de todos os monitores: voce nao a ve (so um icone na barra de tarefas). Nao a feche pelo gerenciador de tarefas. 1080p60 ~ 0.5-0.9x do tempo real.

## Atualizar para uma nova versao do jogo
    python sync_engine.py ..\Chromia     # recopia o projeto, reaplica engine-hooks/ e reimporta (~1 min)
`engine-hooks/render-hooks.patch` sao as poucas linhas que o motor precisa (tempo fixo por quadro, sem barra
de replay, sem rede) e `ReplayRender.gd` e o captador. Todas so agem com `--render-replay` na linha de
comando; o jogo original (`../Chromia`) nao e alterado.

## Replays e mapas do Rhythia (.rhr / .rhm)
- `.rhr`: o formato foi decifrado a partir de amostras reais (`formats/rhr.py`): cabecalho (jogador, mapa, mods, velocidade,
  acertos/erros/precisao) e um registro de 17 bytes por quadro (flag de acerto, tempo, x, y, vida). O app converte para
  um `.sspre` temporario (`formats/rhr_to_sspre.py`) e o motor do jogo toca como qualquer replay.
  Os erros sao achados pelas quedas de vida (uma por nota errada) e casados com as notas do mapa; as contagens
  de acertos/erros batem com o cabecalho. O replay nao guarda as configuracoes visuais do jogador (AR, FOV, fundo...):
  sai com as do seu Chromia.
- `.rhm`: zip com JSON das notas + audio. O motor importa pelo importador do proprio jogo; se o mapa ainda nao estava
  na sua biblioteca, ele e adicionado (como arrastar o arquivo para o jogo).
- Onde o mapa de um `.rhr` e procurado, nesta ordem: (1) `%APPDATA%\CapoRhythia` - o cache de mapas dele
  (`cache\maps\*.rhc`, achado pelo LegacyId; o app monta um `.rhm` a partir do `.rhc` + audio de `cacheudio`),
  depois `exports\*.rhm`; (2) a pasta do proprio replay; (3) a biblioteca do jogo, `%APPDATA%\SoundSpacePlus\maps`.
  O campo Map (ou `--map`) tem prioridade sobre tudo. Se nao achar, a janela avisa.
- Um mapa que vem do CapoRhythia e importado pelo motor so durante a conversao: o app apaga da sua biblioteca
  do jogo o que o import adicionou.
- `.rhc` (cache do CapoRhythia): `RHYCACHE`, u32 versao, u32 tamanho do JSON, u32 n. de notas, u32 bytes das notas,
  u32 checksum, JSON de metadados, notas de 12 bytes (ms u32, x f32, y f32). Ver `formats/rhc.py`.

## Configuracoes do Rhythia (visual)
- `--settings auto|chromia|rhythia|<arquivo>` (na janela: cartao "Look"). `auto`: um `.rhr` usa as suas configuracoes do Rhythia
  (`%APPDATA%\CapoRhythia\config.json`), um `.sspre` as do Chromia. Tambem aceita um pacote `.rhs` ou um `config.json`.
- Aplicado: approach rate, spawn distance, FOV, fade length, half ghost, push back, opacidade e escala da nota, escala do
  cursor, trail e cor do cursor. E o mesmo mapeamento do importador de `.rhs` do proprio Chromia (os padroes de AR/spawn,
  40/40, sao iguais nos dois jogos). Conferido: o `gerhard2110.rhs` vira AR 25 / spawn 9 / fade 0.05, os valores do seu Chromia.
- Nao aplicado (unidades nao confirmadas): parallax, camera giratoria, borda, paineis, efeitos de hit/quebra. Um colorset
  interno do Rhythia (ex. "Chroma") nao existe como arquivo: fica o seu; colorsets proprios em `CapoRhythia\skins\colorsets` sao usados.
- Tudo e aplicado so em memoria durante a renderizacao: o jogo fica impedido de gravar o seu `settings.json`
  (conferido por hash antes/depois).

## Sem depender do Chromia
- O cartao "Look" decide de onde vem o visual. **Rhythia** (padrao para `.rhr`) roda o motor numa pasta de dados vazia e
  temporaria: nada do Chromia e lido ou gravado (conferido: nenhum arquivo da pasta do Chromia muda durante a render).
  O visual e: as suas configuracoes do Rhythia (`CapoRhythia\config.json`, ou um `.rhs` / `config.json` escolhido) sobre
  uma base embutida (fundo preto "void", colorset pastel, notas quadradas, sem efeitos de acerto, sem movimento de camera).
  A base esta em `converter.BASE_SETTINGS`. **Chromia** usa as suas configuracoes do Chromia e exige o Chromia instalado.
- O mapa vem do CapoRhythia (cache / exports), de um `.rhm` / `.sspm` escolhido, ou - para um `.sspre` - da biblioteca do
  Chromia, se existir (so leitura). Sem Chromia instalado, um `.sspre` precisa do campo Map.

## Autoplay showcase
- Nao precisa de replay: escolha um mapa (`.rhm` / `.sspm`) e o jogo o toca sozinho. Na janela: modo "Autoplay showcase";
  na linha de comando: `replay2mp4.py --autoplay mapa.rhm [--speed 1.25]`.
- O cursor usa um autoplay proprio, suave (`engine-hooks/Smooth.gd`): uma curva continua (spline de Hermite com tangentes
  Catmull-Rom) que passa por cada nota exatamente no tempo dela, sem parar nas notas (como o autoplay "bouncy"),
  sem atraso de reacao nem tremor (como o "humano"). O motor escolhe esse mover so em renders (`render_mover`, `Replay.gd`).
- Velocidades da janela: 0.75, 0.8, 0.87, 1, 1.15, 1.25, 1.35 e 1.45x (a linha de comando aceita qualquer valor de 0.25x a 3x). O visual segue o cartao "Look" (padrao: suas configuracoes do Rhythia sobre fundo preto).

## Replay viewer
- Assistir o replay em vez de gerar video: botao **Watch** na janela, ou `python replay2mp4.py replay.rhr --view`
  (`--resolution` vira o tamanho da janela, padrao 1280x720; funciona tambem com `--autoplay mapa.rhm`).
  Mesmo mapa / look / configuracoes da conversao (`converter.view`).
- O motor abre numa janela normal, em tempo real, com som, e com os controles de replay do proprio jogo (play/pause,
  barra de busca, velocidade ate 4x). Espaco pausa, setas esquerda/direita pulam 5 s, cima/baixo mudam a velocidade.
  Quando o replay acaba ele recomeca pausado no inicio, mantendo velocidade e opcoes.
- Analyzer (`engine-hooks/ReplayAnalyzer.gd`; Tab esconde). O painel usa a identidade do Rhyclip (grafite, coral):
  as camadas sao uma legenda clicavel, cada uma com a cor que tem no grid. Camadas: Cursor Path (o caminho gravado
  Path Window segundos antes, em azul, e depois, em branco), Cursor (a posicao crua do replay, anel rosa), Note Hitbox
  (hitbox das notas sendo julgadas: verde acerto, vermelho erro, amarelo dentro da janela), Frame Marker (um ponto por
  amostra gravada), Game Cursor (o cursor e o trail do jogo). Delta = intervalo entre as amostras gravadas agora,
  Avg = media do replay (intervalos acima de 200 ms, pausas, ficam de fora), e o histograma conta os intervalos de 1 a 20+ ms.
- O modo viewer e o `--render-view` do `ReplayRender.gd`. Para depurar sem olhar a tela, `--render-shot=arquivo.png`
  (em `converter.view(..., extra_args=[...])`) salva o viewer 12 s depois do inicio e fecha. O motor do app tambem nao mostra o aviso de atualizacao
  do jogo (`render-hooks.patch`, Savia.gd), que travava a abertura.

## Interface
- `app.py` e a janela (titulo: Rhyclip). Identidade propria, de editor de clipes: grafite, uma cor so (coral, do botao REC)
  reservada para a acao principal, e uma faixa no topo com uma linha do tempo, um trecho selecionado e o playhead.
- `ui_art.py` desenha a faixa e o icone com Pillow. Eles ficam prontos em `assets/`; `python ui_art.py` os refaz
  (usa fontes do Windows).

## Importar um look
- Na janela: "Import look" (cartao Look), com um pacote `.rhs` ou um `.json` de configuracoes do Rhythia / perfil do CapoRhythia.
  O look fica guardado em `%LOCALAPPDATA%\Rhyclip\looks` e aparece na lista; "Remove" apaga so essa copia. Na linha de
  comando, `--settings arquivo.rhs` usa o pacote sem guardar.
- Alem das configuracoes, traz o que o pacote tiver: nota (`.obj`), borda, cursor, trail, fundo, colorset, som de hit e de erro
  (`formats/looks.py`). Tudo e aplicado na pasta temporaria do render.
- Fundos: as imagens de fundo do Rhythia (`BackgroundImages`) sao desenhadas planas, atras do jogo, no lugar e tamanho
  que o Rhythia guarda (centro, caixa, ajuste, rotacao, espelho, tinta), como no jogo. Videos de fundo ainda nao sao suportados.
- Limites: Skins internas do Rhythia
  (ex. nota `thin.png`) e colorsets internos nao sao arquivos e nao vem junto. Perfis `.settings.json` do Chromia nao sao aceitos.
