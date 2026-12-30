# God of War III Remastered no Apple Silicon

[English](README.md) · [Español](README.es.md)

**Este projeto é um fork de [xPXavierx/gow3-macos-arm64](https://github.com/xPXavierx/gow3-macos-arm64).**
Aqui desenvolvemos o **Play**, uma versão nativa para iPhone, iPad e Mac.
O Play compila antecipadamente o código do jogo para ARM64 e traduz os comandos
gráficos do PS4 diretamente para o Metal 4. O aplicativo de teste para Mac
compartilha o renderizador com o iOS para reproduzir cenas e comparar resultados.

O projeto é experimental. Você precisa da sua própria cópia compatível do jogo.
A campanha completa ainda não foi verificada.

## Escolha uma versão

| Plataforma | Jogo e gráficos | Guia |
| --- | --- | --- |
| iPhone e iPad · Play | CUSA01740 v01.00 · Metal 4 | [Instalação e controles](packaging/ios/PLAY.md#run-on-a-registered-device) |
| Mac com Apple Silicon · Play | CUSA01740 v01.00 · Metal 4 | [Testes no Mac e primeira batalha](docs/ios-metal4-migration.md#mac-本地测试包与复测) (em chinês) |
| Mac com Apple Silicon · launcher de desktop | CUSA01623 v1.02 ou cópia compatível de CUSA01740 · Vulkan via MoltenVK | [Configuração do launcher](packaging/macos/launcher/COMMUNITY.md) |

Os [downloads do projeto original](https://github.com/xPXavierx/gow3-macos-arm64/releases)
são do aplicativo de desktop para Mac. Para testar as mudanças deste fork
no Metal 4, compile a partir da branch `main`.

## Usar o Play no iPhone ou iPad

1. Use o iOS ou iPadOS 26 ou posterior em um dispositivo com suporte ao Metal 4
   e a texturas BC. [Assine o IPA do Play](packaging/ios/PLAY.md#sign-locally)
   para o seu dispositivo e instale-o.
2. Salve no dispositivo a imagem do jogo e o pacote gráfico gerado com o IPA.
   Mantenha os dois arquivos fora do IPA. O Play aceita imagens DMROMFS1
   completas, compactas ou apenas com o início do jogo.
3. Selecione os dois arquivos no Play. Se a verificação falhar, confira se
   `shaders-<identificador>.img` veio da mesma compilação. O Play verifica
   os hashes completos mesmo quando o sufixo de seis caracteres coincide.

Na versão CUSA01740, pressione **○** para confirmar o brilho, o novo jogo e a
dificuldade. Pressione **×** para pular a introdução.

## Compilar e contribuir

Clone este repositório pelo menu **Code** do GitHub. Na raiz do projeto, execute

```sh
git switch main
git submodule update --init --recursive
```

O **Play** exige um Mac com Apple Silicon, macOS 26 ou posterior, Xcode completo
com as ferramentas do Metal, Python 3.12 para ARM64, CMake, Ninja e SPIRV-Cross.
O [guia de compilação](packaging/ios/PLAY.md#build-locally) detalha a revisão do
TouchNX, as ferramentas do projeto original, os [recursos do launcher](docs/ios-launcher-preview/README.md)
e os arquivos locais do jogo e dos shaders. Use `--play` para gerar a versão
jogável. Adicione `--host` aos dois comandos de compilação para incluir o
aplicativo de teste para Mac.

Para o **launcher de desktop**, consulte os guias de
[compilação ARM64](packaging/macos/aot/README.md),
[runtime e renderizador](packaging/macos/native/README.md#dependencies-and-builds)
e [empacotamento](packaging/macos/launcher/COMMUNITY.md#packaging-from-source-maintainers-only).

Para investigar problemas gráficos, consulte a [cobertura de shaders](packaging/ios/SHADER_COVERAGE.md)
e as [medições de desempenho](docs/main-fps-ledger.md) (em chinês).
Ao relatar uma falha, informe a plataforma, o commit, o dispositivo, o sistema,
a versão do jogo e os passos para reproduzir o problema. Remova caminhos pessoais
e identificadores do dispositivo dos logs. Não publique arquivos do jogo, saves,
código gerado nem capturas de memória.

## Créditos e licença

- [GOW3rehooked](https://github.com/cuesta4/GOW3rehooked) e [OlympusPort](https://github.com/KaueSantosOFC/OlympusPort) — ferramentas de shaders e otimizações do jogo.
- [nxnative](https://github.com/seedds/nxnative) e [ps4-native-mac](https://github.com/manjarqo/ps4-native-mac) — gravação de comandos Metal e tradução de GCN.
- [Daedalus](https://github.com/erickmendes22/gow3_android_daedalus_fork) — otimização de cópias de buffers.

[Créditos e origem do código](docs/CREDITS.md) · [GPL-2.0-ou-posterior](LICENSE).
As dependências preservam suas licenças. Projeto sem vínculo com Sony Interactive
Entertainment ou Santa Monica Studio. Não distribui arquivos ou código preparado
do jogo.
