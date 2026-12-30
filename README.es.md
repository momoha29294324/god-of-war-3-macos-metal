# God of War III Remastered en Apple Silicon

[English](README.md) · [Português brasileiro](README.pt-BR.md)

**Este proyecto es un fork de [xPXavierx/gow3-macos-arm64](https://github.com/xPXavierx/gow3-macos-arm64).**
Aquí desarrollamos **Play**, una adaptación nativa para iPhone, iPad y Mac.
Play compila de antemano el código del juego para ARM64 y traduce los comandos
gráficos de PS4 directamente a Metal 4. La aplicación de prueba para Mac
comparte el motor gráfico con iOS para reproducir escenas y comparar resultados.

El proyecto es experimental. Necesitas tu propia copia compatible del juego.
Aún no se ha verificado la campaña completa.

## Elige una versión

| Plataforma | Juego y gráficos | Guía |
| --- | --- | --- |
| iPhone y iPad · Play | CUSA01740 v01.00 · Metal 4 | [Instalación y controles](packaging/ios/PLAY.md#run-on-a-registered-device) |
| Mac con Apple Silicon · Play | CUSA01740 v01.00 · Metal 4 | [Pruebas en Mac y primera batalla](docs/ios-metal4-migration.md#mac-本地测试包与复测) (en chino) |
| Mac con Apple Silicon · lanzador de escritorio | CUSA01623 v1.02 o una copia compatible de CUSA01740 · Vulkan con MoltenVK | [Configuración del lanzador](packaging/macos/launcher/COMMUNITY.md) |

Las [descargas del proyecto original](https://github.com/xPXavierx/gow3-macos-arm64/releases)
corresponden a la aplicación de escritorio para Mac. Para probar los cambios
de Metal 4 de este fork, compila la rama `main`.

## Usar Play en iPhone o iPad

1. Usa iOS o iPadOS 26 o posterior en un dispositivo compatible con Metal 4 y
   texturas BC. [Firma el IPA de Play](packaging/ios/PLAY.md#sign-locally)
   para tu dispositivo e instálalo.
2. Guarda en el dispositivo la imagen del juego y el paquete gráfico generado
   junto con ese IPA. Ambos van fuera del IPA. Play admite imágenes DMROMFS1
   completas, compactas o del inicio del juego.
3. Selecciona ambos archivos en Play. Si falla la verificación, comprueba que
   el archivo `shaders-<huella>.img` proceda de la misma compilación. Play
   verifica los hashes completos aunque coincida el sufijo de seis caracteres.

En CUSA01740, pulsa **○** para confirmar el brillo, la partida nueva y la
dificultad. Pulsa **×** para saltar la introducción.

## Compilar y colaborar

Clona este repositorio desde **Code** en GitHub. En la raíz del proyecto, ejecuta

```sh
git switch main
git submodule update --init --recursive
```

**Play** requiere un Mac con Apple Silicon, macOS 26 o posterior, Xcode completo
con las herramientas de Metal, Python 3.12 para ARM64, CMake, Ninja y SPIRV-Cross.
La [guía de compilación](packaging/ios/PLAY.md#build-locally) detalla la revisión
de TouchNX, las herramientas del proyecto original, los [recursos del lanzador](docs/ios-launcher-preview/README.md)
y los archivos locales del juego y de los shaders. Usa `--play` para generar
la versión jugable. Añade `--host` a ambos comandos de compilación para incluir
la aplicación de prueba para Mac.

Para el **lanzador de escritorio**, consulta las guías de
[compilación ARM64](packaging/macos/aot/README.md),
[motor gráfico y entorno de ejecución](packaging/macos/native/README.md#dependencies-and-builds)
y [empaquetado](packaging/macos/launcher/COMMUNITY.md#packaging-from-source-maintainers-only).

Para investigar problemas gráficos, consulta la [cobertura de shaders](packaging/ios/SHADER_COVERAGE.md)
y las [mediciones de rendimiento](docs/main-fps-ledger.md) (en chino).
Al informar de un error, indica la plataforma, el commit, el dispositivo, el
sistema, la versión del juego y los pasos para reproducirlo. Elimina las rutas
personales y los identificadores del dispositivo de los registros. No publiques
archivos del juego, partidas, código generado ni capturas de memoria.

## Créditos y licencia

- [GOW3rehooked](https://github.com/cuesta4/GOW3rehooked) y [OlympusPort](https://github.com/KaueSantosOFC/OlympusPort) — herramientas de shaders y optimizaciones del juego.
- [nxnative](https://github.com/seedds/nxnative) y [ps4-native-mac](https://github.com/manjarqo/ps4-native-mac) — grabación de comandos Metal y traducción de GCN.
- [Daedalus](https://github.com/erickmendes22/gow3_android_daedalus_fork) — optimización de copias de búferes.

[Créditos completos](docs/CREDITS.md) · [GPL-2.0-o-posterior](LICENSE). Las dependencias
conservan sus licencias. Sin afiliación con Sony Interactive Entertainment ni
Santa Monica Studio. No distribuye archivos ni código preparado del juego.
